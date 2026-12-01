"""Integration checks against a disposable PostgreSQL database."""
import os
from datetime import timedelta
from unittest.mock import patch

import psycopg
import pytest

from backend.worker.db import migrate
from tools.actions_collect import START, collect


@pytest.fixture
def conn():
    dsn = os.environ.get('ACTIONS_TEST_DB_DSN')
    if not dsn:
        pytest.skip('ACTIONS_TEST_DB_DSN required')
    with psycopg.connect(dsn, autocommit=True, connect_timeout=10) as db:
        db.execute('CREATE SCHEMA urp')
        db.execute('SET search_path TO urp')
        migrate(db)
        try:
            yield db
        finally:
            db.execute('DROP SCHEMA urp CASCADE')


class GitHub:
    def installations(self):
        return [{'id': 1, 'account': {'id': 2, 'login': 'team', 'type': 'Organization'},
                 'repository_selection': 'selected', 'created_at': START.isoformat()}]

    def repositories(self, installation_id):
        return [{'id': 3, 'full_name': 'team/project', 'private': True}]


def test_retry_is_idempotent_and_failed_fetch_keeps_previous_snapshot(conn):
    row = ('COMMIT', 'a', 4, 'dev', 'title', None, START, None, None, None)
    old = ('COMMIT', 'old', 4, 'dev', 'title', None, START - timedelta(seconds=1), None, None, None)
    with patch('tools.actions_collect.backfill.fetch', return_value=[row, old]):
        first = collect(conn, GitHub())
        second = collect(conn, GitHub())
    assert first['repositories'] == second['repositories']
    assert conn.execute('SELECT count(*) FROM urp.activities').fetchone()[0] == 1
    assert first['repositories'][0]['months'][0]['month'] == '2026-10'
    with patch('tools.actions_collect.backfill.fetch', side_effect=RuntimeError('failed')):
        with pytest.raises(RuntimeError):
            collect(conn, GitHub())
    assert conn.execute('SELECT status FROM urp.repos').fetchone()[0] == 'LINKED'
    assert conn.execute('SELECT count(*) FROM urp.activities').fetchone()[0] == 1
    github = GitHub()
    github.installations = lambda: []
    assert collect(conn, github)['repositories'] == []
    assert conn.execute('SELECT status FROM urp.installations').fetchone()[0] == 'REMOVED'
    assert conn.execute('SELECT count(*) FROM urp.activities').fetchone()[0] == 1
