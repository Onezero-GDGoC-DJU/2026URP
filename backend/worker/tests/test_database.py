"""Real PostgreSQL tests; each test gets a fresh, isolated schema."""
import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import psycopg
import pytest
from psycopg import sql

from backend.worker.db import MIGRATIONS, migrate
from backend.worker.events import EventProcessor
from backend.worker.message import Message

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def database():
    dsn = os.environ.get('WORKER_TEST_DB_DSN')
    if not dsn:
        pytest.skip('Set WORKER_TEST_DB_DSN to run real PostgreSQL worker tests')
    schema = 'worker_test_' + uuid.uuid4().hex
    admin = psycopg.connect(dsn, autocommit=True)
    admin.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))

    def factory():
        conn = psycopg.connect(dsn, autocommit=True)
        conn.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
        return conn

    try:
        with factory() as conn:
            migrate(conn)
        yield factory
    finally:
        admin.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
        admin.close()


def fixture(name):
    return json.loads((ROOT / 'fixtures' / 'github' / (name + '.json')).read_text(encoding='utf-8'))


def send(processor, name, delivery=None, payload=None, event=None):
    message = Message.parse({'schema_version': 1, 'source': 'webhook',
                             'delivery_id': delivery or str(uuid.uuid4()),
                             'event': event or name.split('.')[0],
                             's3_key': '2026-11-03/test.json', 'received_at': '2026-11-03T12:00:00Z'})
    return processor.process(message, payload if payload is not None else fixture(name))


def test_migrations_can_restart_and_match_m1_contract(database):
    with database() as conn:
        migrate(conn)
        assert conn.execute('SELECT count(*) FROM worker_schema_migrations').fetchone() == (1,)
        actual = conn.execute('''SELECT table_name, column_name, data_type, is_nullable
            FROM information_schema.columns WHERE table_schema = current_schema()
            AND table_name IN ('installations', 'repos', 'processed_deliveries')
            ORDER BY table_name, ordinal_position''').fetchall()
        with conn.transaction():
            conn.execute('CREATE SCHEMA contract_reference')
            conn.execute('SET LOCAL search_path TO contract_reference')
            contract = (ROOT / 'docs' / 'contracts' / 'db-schema.sql').read_text(encoding='utf-8')
            conn.execute(contract.split('-- ============================================================================ P0')[0], prepare=False)
            expected = conn.execute('''SELECT table_name, column_name, data_type, is_nullable
                FROM information_schema.columns WHERE table_schema = current_schema()
                ORDER BY table_name, ordinal_position''').fetchall()
            conn.execute('DROP SCHEMA contract_reference CASCADE')
        assert actual == expected


def test_created_and_concurrent_duplicate_deliveries(database):
    processor = EventProcessor(database)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: send(processor, 'installation.created', 'same-delivery'), range(2)))
    assert sorted(results) == ['DUPLICATE', 'PROCESSED']
    with database() as conn:
        assert conn.execute('SELECT status, team_id FROM installations').fetchall() == [('ACTIVE', None)]
        assert conn.execute('SELECT status, project_id FROM repos').fetchall() == [('LINKED', None)] * 2
        assert conn.execute('SELECT status FROM processed_deliveries').fetchall() == [('PROCESSED',)]


def test_applied_migration_is_immutable_but_line_endings_are_portable(database, tmp_path):
    migration = tmp_path / 'V1__m1_init.sql'
    content = (MIGRATIONS / migration.name).read_text(encoding='utf-8')
    migration.write_bytes(content.replace('\n', '\r\n').encode('utf-8'))
    with database() as conn:
        migrate(conn, tmp_path)
        migration.write_text(content + '\nDROP TABLE repos;\n', encoding='utf-8')
        with pytest.raises(RuntimeError, match='checksum mismatch'):
            migrate(conn, tmp_path)
        assert conn.execute('SELECT count(*) FROM repos').fetchone() == (0,)


def test_repo_changes_before_created_and_late_created_preserves_unlink(database):
    processor = EventProcessor(database)
    send(processor, 'installation_repositories.removed')
    send(processor, 'installation.created')
    send(processor, 'installation_repositories.added')
    with database() as conn:
        assert conn.execute('SELECT repo_id, status FROM repos ORDER BY repo_id').fetchall() == [
            (30000001, 'LINKED'), (30000002, 'UNLINKED'), (30000003, 'LINKED')]


def test_suspend_unsuspend_deleted_and_late_created(database):
    processor = EventProcessor(database)
    send(processor, 'installation.created')
    for name, state in [('suspend', 'SUSPENDED'), ('unsuspend', 'ACTIVE'), ('deleted', 'REMOVED')]:
        send(processor, 'installation.' + name)
        with database() as conn:
            assert conn.execute('SELECT status FROM installations').fetchone() == (state,)
    send(processor, 'installation.created')
    send(processor, 'installation_repositories.added')
    with database() as conn:
        assert conn.execute('SELECT status, removed_at IS NOT NULL FROM installations').fetchone() == ('REMOVED', True)
        assert conn.execute("SELECT count(*) FROM repos WHERE status = 'LINKED'").fetchone() == (0,)


def test_database_failure_rolls_back_claim_and_partial_rows_then_retries(database):
    processor = EventProcessor(database)
    bad = fixture('installation.created')
    bad['repositories'][1]['private'] = 'not-a-boolean'
    with pytest.raises(ValueError):
        send(processor, 'installation.created', 'retry-me', bad)
    with database() as conn:
        for table in ('processed_deliveries', 'installations', 'repos'):
            assert conn.execute(sql.SQL('SELECT count(*) FROM {}').format(sql.Identifier(table))).fetchone() == (0,)
    assert send(processor, 'installation.created', 'retry-me') == 'PROCESSED'


@pytest.mark.parametrize('event', ['push', 'pull_request', 'issues'])
def test_m1_activity_events_are_ignored_without_storing_payload(database, event):
    assert send(EventProcessor(database), event, event=event,
                payload={'commits': [{'email': 'user@example.com', 'message': 'private contents'}]}) == 'IGNORED'
    with database() as conn:
        assert conn.execute('SELECT status FROM processed_deliveries').fetchone() == ('IGNORED',)
        assert conn.execute('SELECT count(*) FROM repos').fetchone() == (0,)


def test_all_selection_fetches_full_repository_list(database):
    payload = fixture('installation.created')
    payload['installation']['repository_selection'] = 'all'
    github = Mock()
    github.repositories.return_value = payload['repositories'] + fixture('installation_repositories.added')['repositories_added']
    assert send(EventProcessor(database, github), 'installation.created', payload=payload) == 'PROCESSED'
    github.repositories.assert_called_once_with(10000001)
    with database() as conn:
        assert conn.execute('SELECT count(*) FROM repos').fetchone() == (3,)


def test_missing_app_key_keeps_payload_repos_and_github_failure_is_retryable(database):
    payload = fixture('installation.created')
    payload['installation']['repository_selection'] = 'all'
    github = Mock()
    github.repositories.side_effect = RuntimeError('API unavailable')
    with pytest.raises(RuntimeError):
        send(EventProcessor(database, github), 'installation.created', 'retry-all', payload)
    with database() as conn:
        assert conn.execute('SELECT count(*) FROM processed_deliveries').fetchone() == (0,)
    assert send(EventProcessor(database), 'installation.created', 'retry-all', payload) == 'PROCESSED'


def test_upsert_preserves_team_and_project_associations(database):
    processor = EventProcessor(database)
    send(processor, 'installation.created')
    with database() as conn:
        conn.execute('UPDATE installations SET team_id = 77')
        conn.execute('UPDATE repos SET project_id = 88')
    renamed = fixture('installation.created')
    renamed['repositories'][0]['full_name'] = 'example-student/renamed'
    send(processor, 'installation.created', payload=renamed)
    with database() as conn:
        assert conn.execute('SELECT team_id FROM installations').fetchone() == (77,)
        assert conn.execute('SELECT DISTINCT project_id FROM repos').fetchall() == [(88,)]
        assert conn.execute('SELECT full_name FROM repos WHERE repo_id = 30000001').fetchone() == ('example-student/renamed',)
