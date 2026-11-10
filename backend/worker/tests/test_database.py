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


def test_migrations_can_restart_and_match_contract(database):
    with database() as conn:
        migrate(conn)
        assert conn.execute('SELECT count(*) FROM worker_schema_migrations').fetchone() == (10,)
        actual = conn.execute('''SELECT table_name, column_name, data_type, is_nullable
            FROM information_schema.columns WHERE table_schema = current_schema()
            AND table_name <> 'worker_schema_migrations'
            ORDER BY table_name, ordinal_position''').fetchall()
        with conn.transaction():
            conn.execute('CREATE SCHEMA contract_reference')
            conn.execute('SET LOCAL search_path TO contract_reference')
            contract = (ROOT / 'docs' / 'contracts' / 'db-schema.sql').read_text(encoding='utf-8')
            conn.execute(contract, prepare=False)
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
    for other in MIGRATIONS.glob('V*.sql'):
        (tmp_path / other.name).write_bytes(other.read_bytes())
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


@pytest.mark.parametrize('name', ['push', 'pull_request.opened', 'pull_request_review.submitted', 'issues.opened'])
def test_activity_events_for_unregistered_repos_are_ignored(database, name):
    processor = EventProcessor(database)
    assert send(processor, name) == 'IGNORED'                       # repo 행 없음
    assert send(processor, name, payload={'commits': [{'email': 'user@example.com'}]}) == 'IGNORED'
    with database() as conn:
        assert conn.execute('SELECT count(*) FROM activities').fetchone() == (0,)
        assert conn.execute('SELECT count(*) FROM repos').fetchone() == (0,)


def activities(database, kind):
    with database() as conn:
        return {r[0]: r[1:] for r in conn.execute(
            'SELECT ref, actor_github_id, actor_login, title, state, occurred_at, url FROM activities '
            'WHERE kind = %s ORDER BY ref', (kind,)).fetchall()}


def test_push_stores_each_commit_title_only(database):
    processor = EventProcessor(database)
    send(processor, 'installation.created')
    assert send(processor, 'push') == 'PROCESSED'
    commits = activities(database, 'COMMIT')
    first = commits['f1e2d3c4b5a6f7e8d9c0b1a2f3e4d5c6b7a8f9e0']
    assert first[1:3] == ('example-student', '로그인 화면 추가') and first[3] is None
    assert first[4].isoformat() == '2026-11-03T01:00:00+00:00'
    assert commits['a2c4e6a8b0d2f4a6c8e0b2d4f6a8c0e2b4d6f8a0'][1] == 'example-teammate'
    with database() as conn:
        dump = ' '.join(r[0] for r in conn.execute('SELECT row_to_json(a)::text FROM activities a'))
    assert '@' not in dump and '폼 검증' not in dump
    assert send(processor, 'push') == 'PROCESSED'                   # 같은 내용의 새 delivery
    assert len(activities(database, 'COMMIT')) == 2


def test_tag_push_and_branch_delete_store_nothing(database):
    processor = EventProcessor(database)
    send(processor, 'installation.created')
    tag = fixture('push')
    tag['ref'] = 'refs/tags/v1'
    deleted = fixture('push')
    deleted['deleted'] = True
    assert send(processor, 'push', payload=tag) == 'PROCESSED'
    assert send(processor, 'push', payload=deleted) == 'PROCESSED'
    assert activities(database, 'COMMIT') == {}


def test_unlinked_repo_events_are_ignored(database):
    processor = EventProcessor(database)
    send(processor, 'installation.created')
    send(processor, 'installation_repositories.removed')
    removed = fixture('installation_repositories.removed')['repositories_removed'][0]['id']
    payload = fixture('push')
    payload['repository']['id'] = removed
    assert send(processor, 'push', payload=payload) == 'IGNORED'


def test_pull_request_merge_is_final_and_late_open_does_not_regress(database):
    processor = EventProcessor(database)
    send(processor, 'installation.created')
    assert send(processor, 'pull_request.opened') == 'PROCESSED'
    assert activities(database, 'PR')['7'][3] == 'open'
    send(processor, 'pull_request.closed')
    send(processor, 'pull_request.opened')                          # 늦게 도착한 opened
    prs = activities(database, 'PR')
    assert list(prs) == ['7']
    assert prs['7'][:4] == (20000002, 'example-teammate', '로그인 화면 추가', 'merged')


def reviews(database):
    with database() as conn:
        return {r[0]: r[1:] for r in conn.execute(
            """SELECT ref, actor_github_id, actor_login, title, state, occurred_at, url, parent_ref, merged_at
               FROM activities WHERE kind = 'REVIEW' ORDER BY ref""").fetchall()}


def test_pull_request_merged_at_is_kept_when_a_late_event_has_none(database):
    processor = EventProcessor(database)
    send(processor, 'installation.created')
    send(processor, 'pull_request.closed')
    send(processor, 'pull_request.opened')                          # 늦게 도착한 opened (merged_at 없음)
    with database() as conn:
        row = conn.execute("SELECT state, merged_at, parent_ref FROM activities WHERE kind = 'PR'").fetchone()
    assert row == ('merged', datetime(2026, 11, 3, 3, 30, tzinfo=timezone.utc), None)


def test_review_submitted_edited_dismissed_and_late_events(database):
    processor = EventProcessor(database)
    send(processor, 'installation.created')
    assert send(processor, 'pull_request_review.submitted') == 'PROCESSED'
    stored = reviews(database)
    assert list(stored) == ['60000001']
    assert stored['60000001'] == (20000001, 'example-student', None, 'approved',
                                  datetime(2026, 11, 3, 2, 40, tzinfo=timezone.utc),
                                  'https://github.com/example-student/team-project/pull/7#pullrequestreview-60000001',
                                  '7', None)

    edited = fixture('pull_request_review.submitted')
    edited['action'], edited['review']['body'] = 'edited', '고친 본문'
    assert send(processor, 'pull_request_review', payload=edited) == 'PROCESSED'
    dismissed = fixture('pull_request_review.submitted')
    dismissed['action'], dismissed['review']['state'] = 'dismissed', 'dismissed'
    send(processor, 'pull_request_review', payload=dismissed)
    send(processor, 'pull_request_review.submitted')                # 늦게 도착한 submitted
    assert reviews(database)['60000001'][3] == 'dismissed'          # dismissed는 최종 상태
    assert list(reviews(database)) == ['60000001']                  # 같은 리뷰는 한 행

    pending = fixture('pull_request_review.submitted')
    pending['review'].update(id=60000002, state='pending', submitted_at=None)
    assert send(processor, 'pull_request_review', payload=pending) == 'IGNORED'
    other = fixture('pull_request_review.submitted')
    other['action'] = 'requested'
    assert send(processor, 'pull_request_review', payload=other) == 'IGNORED'
    with database() as conn:
        dump = str(conn.execute('SELECT * FROM activities').fetchall())
    assert '@' not in dump and '검증 로직' not in dump and '고친 본문' not in dump  # 리뷰 본문·이메일은 저장 안 함


def test_issue_close_reopen_and_delete(database):
    processor = EventProcessor(database)
    send(processor, 'installation.created')
    send(processor, 'issues.opened')
    send(processor, 'issues.closed')
    send(processor, 'issues.opened')                                # 늦게 도착한 opened
    assert activities(database, 'ISSUE')['12'][3] == 'closed'
    reopened = fixture('issues.opened')
    reopened['action'] = 'reopened'
    send(processor, 'issues', payload=reopened)
    assert activities(database, 'ISSUE')['12'][3] == 'open'
    deleted = fixture('issues.closed')
    deleted['action'] = 'deleted'
    send(processor, 'issues', payload=deleted)
    assert activities(database, 'ISSUE') == {}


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
        conn.execute("INSERT INTO users(id, github_id, login) VALUES (1, 20000001, 'example-student')")
        conn.execute("INSERT INTO teams(id, name, created_by) VALUES (77, 'team', 1)")
        conn.execute("INSERT INTO projects(id, team_id, title, status) VALUES (88, 77, 'project', 'ACTIVE')")
        conn.execute('UPDATE installations SET team_id = 77')
        conn.execute('UPDATE repos SET project_id = 88')
    renamed = fixture('installation.created')
    renamed['repositories'][0]['full_name'] = 'example-student/renamed'
    send(processor, 'installation.created', payload=renamed)
    with database() as conn:
        assert conn.execute('SELECT team_id FROM installations').fetchone() == (77,)
        assert conn.execute('SELECT DISTINCT project_id FROM repos').fetchall() == [(88,)]
        assert conn.execute('SELECT full_name FROM repos WHERE repo_id = 30000001').fetchone() == ('example-student/renamed',)


# ---------------------------------------------------------------- backfill (과거 활동 가져오기)

from datetime import datetime, timedelta, timezone  # noqa: E402
from urllib.parse import parse_qsl  # noqa: E402

from backend.worker import backfill  # noqa: E402
from backend.worker.github import GitHubError  # noqa: E402

EMAIL = 'person@example.com'
REAL_NAME = 'Real Name'


def gh_commit(sha, message, date, login=None, uid=None):
    return {'sha': sha, 'html_url': f'https://github.com/example-student/team-project/commit/{sha}',
            'commit': {'message': message, 'author': {'name': REAL_NAME, 'email': EMAIL, 'date': date},
                       'committer': {'name': REAL_NAME, 'email': EMAIL, 'date': date}},
            'author': {'login': login, 'id': uid} if login else None}


def gh_item(number, created, state='open', merged_at=None, pr=False):
    item = {'number': number, 'title': f'item {number}', 'state': state, 'created_at': created,
            'html_url': f'https://github.com/example-student/team-project/issues/{number}',
            'user': {'login': 'example-student', 'id': 20000001}, 'body': 'secret body ' + EMAIL}
    if merged_at:
        item['merged_at'] = merged_at
    if pr:
        item['pull_request'] = {'url': 'https://api.github.com/x'}
    return item


class FakeGitHub:
    """routes: 경로(쿼리 제외) -> 함수(params) -> list 또는 GitHubError."""
    def __init__(self, routes, token_error=None):
        self.routes, self.token_error, self.calls = routes, token_error, []

    def installation_token(self, installation_id):
        if self.token_error:
            raise self.token_error
        return 'installation-token'

    def get(self, path, token):
        assert token == 'installation-token'
        base, _, query = path.partition('?')
        self.calls.append(path)
        result = self.routes.get(base, lambda params: [])(dict(parse_qsl(query)))
        if isinstance(result, Exception):
            raise result
        return result


def jobs(database):
    with database() as conn:
        return {row[0]: row[1:] for row in conn.execute(
            'SELECT repo_id, status, items, last_error, attempts FROM backfill_jobs ORDER BY repo_id')}


def make_due(database):
    with database() as conn:
        conn.execute('UPDATE backfill_jobs SET next_attempt_at = now()')


def full_history_routes():
    repo = '/repos/example-student/team-project'
    main = [gh_commit('c1', 'first line\n\nbody with ' + EMAIL, '2025-03-01T00:00:00Z', 'example-student', 20000001),
            gh_commit('c2', 'no linked account', '2025-02-01T00:00:00Z')]

    def commits(params):
        if params.get('sha') == 'feature':
            return [gh_commit('c3', 'feature work', '2025-04-01T00:00:00Z', 'example-teammate', 20000002)] + main
        return main

    return {
        f'{repo}/commits': commits,
        f'{repo}/branches': lambda params: [{'name': 'main'}, {'name': 'feature'}],
        f'{repo}/pulls': lambda params: [gh_item(2, '2025-05-01T00:00:00Z', 'closed', merged_at='2025-05-02T00:00:00Z'),
                                         gh_item(1, '2024-01-01T00:00:00Z')],
        f'{repo}/issues': lambda params: [gh_item(5, '2025-06-01T00:00:00Z'),
                                          gh_item(2, '2025-05-01T00:00:00Z', pr=True),
                                          gh_item(3, '2024-02-01T00:00:00Z', 'closed')],
        '/repos/example-student/team-project-private/commits': lambda params: GitHubError(status=409),
        '/repos/example-student/team-project-private/issues': lambda params: GitHubError(status=410),
    }


def test_backfill_imports_full_history_once_without_emails_or_bodies(database):
    send(EventProcessor(database), 'installation.created')
    github = FakeGitHub(full_history_routes())
    assert backfill.run_once(database, github, days=0, budget_seconds=30) == 2
    with database() as conn:
        rows = conn.execute('''SELECT kind, ref, actor_github_id, actor_login, title, state FROM activities
                               WHERE repo_id = 30000001 ORDER BY kind, ref''').fetchall()
        everything = conn.execute('SELECT * FROM activities').fetchall()
    assert rows == [('COMMIT', 'c1', 20000001, 'example-student', 'first line', None),
                    ('COMMIT', 'c2', None, None, 'no linked account', None),
                    ('COMMIT', 'c3', 20000002, 'example-teammate', 'feature work', None),
                    ('ISSUE', '3', 20000001, 'example-student', 'item 3', 'closed'),
                    ('ISSUE', '5', 20000001, 'example-student', 'item 5', 'open'),
                    ('PR', '1', 20000001, 'example-student', 'item 1', 'open'),
                    ('PR', '2', 20000001, 'example-student', 'item 2', 'merged')]
    assert EMAIL not in str(everything) and REAL_NAME not in str(everything) and 'secret body' not in str(everything)
    assert jobs(database) == {30000001: ('DONE', 7, None, 1), 30000002: ('DONE', 0, None, 1)}
    # main 브랜치는 기본 브랜치에서 이미 본 커밋뿐이라 한 쪽만 읽고 멈춘다
    assert sum('sha=main' in call for call in github.calls) == 1

    calls = len(github.calls)
    assert backfill.run_once(database, github, days=0, budget_seconds=30) == 0
    assert len(github.calls) == calls


def test_backfill_reviews_and_merged_at_match_the_webhook(database):
    send(EventProcessor(database), 'installation.created')
    repo = '/repos/example-student/team-project'
    hook = fixture('pull_request_review.submitted')['review']
    rest_review = {**hook, 'state': 'APPROVED'}                     # REST는 대문자, 같은 리뷰
    routes = {
        f'{repo}/pulls': lambda params: [{**fixture('pull_request.closed')['pull_request']}],
        f'{repo}/pulls/7/reviews': lambda params: [
            rest_review,
            {'id': 60000003, 'user': {'login': 'example-teammate', 'id': 20000002}, 'state': 'PENDING',
             'submitted_at': None, 'html_url': 'https://github.com/x', 'body': 'draft'},
            {'id': 60000004, 'user': {'login': 'example-teammate', 'id': 20000002},
             'state': 'CHANGES_REQUESTED', 'submitted_at': '2026-11-03T03:00:00Z',
             'html_url': 'https://github.com/example-student/team-project/pull/7#pullrequestreview-60000004',
             'body': 'please fix ' + EMAIL}],
    }
    assert backfill.run_once(database, FakeGitHub(routes), days=0, budget_seconds=30) == 2
    from_rest = reviews(database)
    assert sorted(from_rest) == ['60000001', '60000004']           # PENDING은 저장하지 않음
    assert from_rest['60000004'][3:5] == ('changes_requested', datetime(2026, 11, 3, 3, 0, tzinfo=timezone.utc))
    with database() as conn:
        assert conn.execute("SELECT merged_at FROM activities WHERE kind = 'PR'").fetchone() == (
            datetime(2026, 11, 3, 3, 30, tzinfo=timezone.utc),)
        conn.execute("DELETE FROM activities WHERE kind = 'REVIEW' AND ref = '60000001'")
    send(EventProcessor(database), 'pull_request_review.submitted')
    assert reviews(database)['60000001'] == from_rest['60000001']   # webhook과 REST의 결과가 같다
    with database() as conn:
        assert EMAIL not in str(conn.execute('SELECT * FROM activities').fetchall())


def test_backfill_window_stops_at_since(database):
    send(EventProcessor(database), 'installation.created')
    now = datetime.now(timezone.utc)
    recent, old = (now - timedelta(days=10)).isoformat(), (now - timedelta(days=200)).isoformat()
    repo = '/repos/example-student/team-project'
    seen = {}

    def commits(params):
        seen.setdefault('since', params.get('since'))
        return [gh_commit('r1', 'recent', recent)]

    github = FakeGitHub({f'{repo}/commits': commits,
                         f'{repo}/pulls': lambda params: [gh_item(9, recent), gh_item(8, old), gh_item(7, old)],
                         f'{repo}/issues': lambda params: [gh_item(4, old)]})
    backfill.run_once(database, github, days=90, budget_seconds=30)
    with database() as conn:
        refs = conn.execute("SELECT kind, ref FROM activities WHERE repo_id = 30000001 ORDER BY kind, ref").fetchall()
    assert refs == [('COMMIT', 'r1'), ('PR', '9')]
    assert seen['since'].endswith('Z')


def test_backfill_skips_all_repository_installs_and_unlinked_repos(database):
    payload = fixture('installation.created')
    payload['installation']['repository_selection'] = 'all'
    github_app = Mock()
    github_app.repositories.return_value = payload['repositories']
    send(EventProcessor(database, github_app), 'installation.created', payload=payload)
    github = FakeGitHub(full_history_routes())
    assert backfill.run_once(database, github, days=0, budget_seconds=30) == 0
    assert jobs(database) == {} and github.calls == []

    # 나중에 팀 저장소만 고르도록 바꾸면 그때 가져온다. 빠진 저장소는 가져오지 않는다
    with database() as conn:
        conn.execute("UPDATE installations SET repo_selection = 'selected'")
        conn.execute("UPDATE repos SET status = 'UNLINKED' WHERE repo_id = 30000002")
    assert backfill.run_once(database, github, days=0, budget_seconds=30) == 1
    assert jobs(database) == {30000001: ('DONE', 7, None, 1)}


def test_backfill_retries_then_fails_and_missing_repo_fails_at_once(database):
    send(EventProcessor(database), 'installation.created')
    flaky = FakeGitHub({}, token_error=GitHubError(status=502))
    backfill.run_once(database, flaky, days=0, budget_seconds=30)
    assert jobs(database)[30000001] == ('PENDING', None, 'http_502', 1)
    assert backfill.run_once(database, flaky, days=0, budget_seconds=30) == 0  # 아직 기한 전
    for _ in range(backfill.MAX_ATTEMPTS - 1):
        make_due(database)
        backfill.run_once(database, flaky, days=0, budget_seconds=30)
    assert jobs(database)[30000001] == ('FAILED', None, 'http_502', backfill.MAX_ATTEMPTS)

    with database() as conn:
        conn.execute('DELETE FROM backfill_jobs')
    gone = FakeGitHub({'/repos/example-student/team-project/commits': lambda params: GitHubError(status=404)})
    backfill.run_once(database, gone, days=0, budget_seconds=30)
    assert jobs(database)[30000001] == ('FAILED', None, 'http_404', 1)


def test_backfill_never_regresses_newer_webhook_data(database):
    processor = EventProcessor(database)
    send(processor, 'installation.created')
    send(processor, 'push')
    send(processor, 'issues.closed')
    repo = '/repos/example-student/team-project'
    with database() as conn:
        sha, title = conn.execute("SELECT ref, title FROM activities WHERE kind = 'COMMIT' ORDER BY ref").fetchall()[0]
    github = FakeGitHub({f'{repo}/commits': lambda params: [gh_commit(sha, 'rewritten title', '2026-11-03T00:00:00Z')],
                         f'{repo}/issues': lambda params: [gh_item(12, '2026-11-03T02:00:00Z', 'open')]})
    backfill.run_once(database, github, days=0, budget_seconds=30)
    with database() as conn:
        assert conn.execute("SELECT title FROM activities WHERE kind = 'COMMIT' AND ref = %s", (sha,)).fetchone() == (title,)
        assert conn.execute("SELECT state FROM activities WHERE kind = 'ISSUE' AND ref = '12'").fetchone() == ('closed',)


def test_backfill_needs_the_app_key(database):
    send(EventProcessor(database), 'installation.created')
    assert backfill.run_once(database, None, days=0, budget_seconds=30) == 0
    assert jobs(database) == {}


def test_backfill_skips_deleted_branches_and_disabled_pull_requests(database):
    send(EventProcessor(database), 'installation.created')
    routes = full_history_routes()
    repo = '/repos/example-student/team-project'
    base_commits = routes[f'{repo}/commits']

    def commits(params):
        if params.get('sha') == 'deleted-meanwhile':
            return GitHubError(status=404)  # /branches 뒤에 지워진 브랜치
        return base_commits(params)

    routes[f'{repo}/commits'] = commits
    routes[f'{repo}/branches'] = lambda params: [{'name': 'main'}, {'name': 'deleted-meanwhile'}, {'name': 'feature'}]
    routes[f'{repo}/pulls'] = lambda params: GitHubError(status=404)  # PR을 끈 저장소
    backfill.run_once(database, FakeGitHub(routes), days=0, budget_seconds=30)
    with database() as conn:
        kinds = conn.execute("SELECT kind, count(*) FROM activities WHERE repo_id = 30000001 GROUP BY kind ORDER BY kind").fetchall()
    assert kinds == [('COMMIT', 3), ('ISSUE', 2)]
    assert jobs(database)[30000001] == ('DONE', 5, None, 1)


def test_backfill_of_a_fork_starts_at_the_fork_and_follows_renames(database):
    send(EventProcessor(database), 'installation.created')
    new = '/repos/example-student/renamed-project'
    seen = {}

    def commits(params):
        seen.setdefault('since', params.get('since'))
        return [gh_commit('ours', 'team work', '2026-10-01T00:00:00Z')]

    github = FakeGitHub({
        '/repos/example-student/team-project': lambda params: {'full_name': 'example-student/renamed-project',
                                                               'fork': True, 'created_at': '2026-09-01T00:00:00Z'},
        f'{new}/commits': commits,
        f'{new}/pulls': lambda params: [gh_item(1, '2026-09-15T00:00:00Z')],
    })
    backfill.run_once(database, github, days=0, budget_seconds=30)
    assert seen['since'] == '2026-09-01T00:00:00Z'  # 포크한 시점부터
    assert all('/team-project/' not in call for call in github.calls)  # 바뀐 이름으로 읽음
    with database() as conn:
        refs = conn.execute("SELECT kind, ref FROM activities WHERE repo_id = 30000001 ORDER BY kind, ref").fetchall()
    assert refs == [('COMMIT', 'ours'), ('PR', '1')]
    with database() as conn:
        assert conn.execute('SELECT status FROM backfill_jobs WHERE repo_id = 30000001').fetchone() == ('DONE',)


def test_backfill_marks_truncated_lists_and_retries_failed_jobs_a_day_later(database, monkeypatch):
    send(EventProcessor(database), 'installation.created')
    monkeypatch.setattr(backfill, 'MAX_PAGES', 1)
    repo = '/repos/example-student/team-project'
    full_page = [gh_commit(f'c{i}', f'commit {i}', '2026-10-01T00:00:00Z') for i in range(backfill.PER_PAGE)]
    backfill.run_once(database, FakeGitHub({f'{repo}/commits': lambda params: full_page}), days=0, budget_seconds=30)
    assert jobs(database)[30000001] == ('DONE', 100, 'truncated', 1)

    gone = FakeGitHub({'/repos/example-student/team-project-private': lambda params: GitHubError(status=404)})
    with database() as conn:
        conn.execute("UPDATE backfill_jobs SET status = 'PENDING', next_attempt_at = now() WHERE repo_id = 30000002")
    backfill.run_once(database, gone, days=0, budget_seconds=30)
    assert jobs(database)[30000002][:3] == ('FAILED', None, 'http_404')
    with database() as conn:
        conn.execute("UPDATE backfill_jobs SET finished_at = now() - interval '2 days' WHERE repo_id = 30000002")
        backfill.sweep(conn, 0)
    assert jobs(database)[30000002] == ('PENDING', None, None, 0)


# ---------------------------------------------------------------- reconcile (D-4, T10)

from backend.worker import reconcile  # noqa: E402

REPO = '/repos/example-student/team-project'


def ago(**delta):
    return (datetime.now(timezone.utc) - timedelta(**delta)).strftime('%Y-%m-%dT%H:%M:%SZ')


def runs(database):
    with database() as conn:
        return conn.execute('''SELECT id, trigger, status, repos, items, added, failed_repos, last_error
                               FROM reconcile_runs ORDER BY id''').fetchall()


def request_run(database):
    with database() as conn:
        return conn.execute("INSERT INTO reconcile_runs (trigger) VALUES ('MANUAL') ON CONFLICT DO NOTHING "
                            "RETURNING id").fetchone()


def counts(database):
    with database() as conn:
        return dict(conn.execute('''SELECT kind || ':' || ref, count(*) FROM activities
                                    WHERE repo_id = 30000001 GROUP BY 1''').fetchall())


def github_now():
    """GitHub의 현재 상태: 중지 중에 생긴 커밋 하나, 병합된 PR #7, 그 리뷰, 새 이슈 #12."""
    push = fixture('push')
    rest_commits = [gh_commit(c['id'], c['message'], c['timestamp']) for c in push['commits']]
    rest_commits.append(gh_commit('d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3', 'fix while worker was down', ago(hours=3),
                                  'example-student', 20000001))
    pull = {**fixture('pull_request.closed')['pull_request'], 'updated_at': ago(hours=2)}
    issue = {**fixture('issues.opened')['issue'], 'updated_at': ago(hours=1)}
    review = {**fixture('pull_request_review.submitted')['review'], 'state': 'APPROVED'}
    return {
        f'{REPO}/commits': lambda params: rest_commits,
        f'{REPO}/pulls': lambda params: [pull],
        f'{REPO}/pulls/7/reviews': lambda params: [review],
        f'{REPO}/issues': lambda params: [issue, {**pull, 'pull_request': {'url': 'x'}}],
    }


def test_t10_reconcile_recovers_events_missed_while_the_worker_was_down(database):
    """T10: 워커 중지 중 수신 + reconcile 실행 → 누락분 복구, 중복 0건."""
    processor = EventProcessor(database)
    send(processor, 'installation.created')
    send(processor, 'push')
    send(processor, 'pull_request.opened')
    before = counts(database)
    assert len(before) == 3
    # 이때 pull_request.closed, pull_request_review.submitted, issues.opened, 새 push가 들어왔지만 처리되지 않았다

    github = FakeGitHub(github_now())
    assert reconcile.run_once(database, github, hours=6, days=7) == 1
    after = counts(database)
    assert set(after) - set(before) == {'COMMIT:d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3', 'REVIEW:60000001', 'ISSUE:12'}
    assert set(after.values()) == {1}
    with database() as conn:
        assert conn.execute("SELECT state, merged_at IS NOT NULL FROM activities WHERE kind = 'PR'").fetchone() == (
            'merged', True)
        assert conn.execute("SELECT state, parent_ref FROM activities WHERE kind = 'REVIEW'").fetchone() == (
            'approved', '7')
        assert EMAIL not in str(conn.execute('SELECT * FROM activities').fetchall())
        assert conn.execute('SELECT count(*) FROM processed_deliveries').fetchone() == (3,)  # webhook 것만
    assert runs(database)[0][1:] == ('SCHEDULE', 'DONE', 2, 6, 3, 0, None)

    # 다시 돌려도, 빠졌던 webhook이 늦게 와도 중복이 없고 병합 상태가 그대로다
    request_run(database)
    assert reconcile.run_once(database, github, hours=6, days=7) == 1
    assert runs(database)[1][1:] == ('MANUAL', 'DONE', 2, 6, 0, 0, None)
    for name in ('pull_request.closed', 'pull_request_review.submitted', 'issues.opened', 'pull_request.opened'):
        assert send(processor, name) == 'PROCESSED'
    assert counts(database) == after
    with database() as conn:
        assert conn.execute("SELECT state FROM activities WHERE kind = 'PR'").fetchone() == ('merged',)


def test_reconcile_runs_on_schedule_and_one_at_a_time(database):
    send(EventProcessor(database), 'installation.created')
    github = FakeGitHub({})
    assert reconcile.run_once(database, github, hours=6, days=7) == 1
    calls = len(github.calls)
    assert reconcile.run_once(database, github, hours=6, days=7) == 0  # 6시간이 안 지났다
    assert len(github.calls) == calls
    assert reconcile.run_once(database, github, hours=0, days=7) == 0  # 정기 실행 끔
    with database() as conn:
        conn.execute("UPDATE reconcile_runs SET requested_at = now() - interval '7 hours'")
    assert reconcile.run_once(database, github, hours=6, days=7) == 1
    # 열린 실행은 하나뿐 (관리자가 여러 번 눌러도)
    assert request_run(database) is not None
    assert request_run(database) is None
    # 정기 실행을 꺼도 관리자 요청은 한다
    assert reconcile.run_once(database, github, hours=0, days=7) == 1
    assert [row[1:3] for row in runs(database)] == [('SCHEDULE', 'DONE'), ('SCHEDULE', 'DONE'), ('MANUAL', 'DONE')]


def test_reconcile_reads_what_changed_since_the_window(database):
    send(EventProcessor(database), 'installation.created')
    merged_today = {**gh_item(3, '2025-01-01T00:00:00Z', 'closed', merged_at=ago(hours=5)), 'updated_at': ago(hours=5)}
    stale = {**gh_item(2, '2025-01-01T00:00:00Z'), 'updated_at': ago(days=20)}
    never = {**gh_item(1, '2024-01-01T00:00:00Z'), 'updated_at': ago(days=40)}
    github = FakeGitHub({f'{REPO}/pulls': lambda params: [merged_today, stale, never]})
    assert reconcile.run_once(database, github, hours=6, days=7) == 1
    assert counts(database) == {'PR:3': 1}            # 오래전에 만든 PR도 최근에 병합됐으면 잡는다
    pulls = [c for c in github.calls if c.startswith(f'{REPO}/pulls?')]
    assert pulls and all('sort=updated' in c for c in pulls)
    issues = [c for c in github.calls if c.startswith(f'{REPO}/issues?')]
    assert issues and all('since=' in c and 'sort=updated' in c for c in issues)

    # 마지막 실행이 오래전이면 그때부터 (1시간 겹침), 최대 30일
    with database() as conn:
        conn.execute("UPDATE reconcile_runs SET started_at = now() - interval '25 days', "
                     "requested_at = now() - interval '25 days'")
    assert reconcile.run_once(database, github, hours=6, days=7) == 1
    assert set(counts(database)) == {'PR:3', 'PR:2'}
    with database() as conn:
        gap = conn.execute('SELECT now() - since FROM reconcile_runs ORDER BY id DESC LIMIT 1').fetchone()[0]
        assert timedelta(days=25, minutes=59) < gap < timedelta(days=25, hours=1, minutes=1)
        conn.execute("UPDATE reconcile_runs SET started_at = now() - interval '90 days', "
                     "requested_at = now() - interval '90 days'")
    assert reconcile.run_once(database, github, hours=6, days=7) == 1
    with database() as conn:
        gap = conn.execute('SELECT now() - since FROM reconcile_runs ORDER BY id DESC LIMIT 1').fetchone()[0]
        assert timedelta(days=29, hours=23) < gap <= timedelta(days=30, minutes=1)
    assert 'PR:1' not in counts(database)


def test_reconcile_keeps_going_when_a_repo_fails_and_skips_unlinked_repos(database):
    processor = EventProcessor(database)
    send(processor, 'installation.created')
    routes = github_now()
    routes['/repos/example-student/team-project-private/commits'] = lambda params: GitHubError(status=502)
    assert reconcile.run_once(database, FakeGitHub(routes), hours=6, days=7) == 1
    assert runs(database)[0][2:] == ('DONE', 2, 6, 6, 1, 'http_502')

    with database() as conn:
        conn.execute("UPDATE repos SET status = 'UNLINKED' WHERE repo_id = 30000001")
        conn.execute('DELETE FROM activities')
    request_run(database)
    github = FakeGitHub(github_now())
    assert reconcile.run_once(database, github, hours=6, days=7) == 1
    assert runs(database)[1][2:5] == ('DONE', 1, 0)
    assert counts(database) == {} and not any(c.startswith(REPO + '/') for c in github.calls)


def test_reconcile_needs_the_app_key_and_resumes_after_a_crash(database):
    send(EventProcessor(database), 'installation.created')
    request_run(database)
    assert reconcile.run_once(database, None, hours=6, days=7) == 0
    assert runs(database)[0][2] == 'PENDING'
    # worker가 실행 중에 멈춤: lease가 지나기 전에는 다시 잡지 않고, 지나면 다시 한다
    with database() as conn:
        conn.execute("UPDATE reconcile_runs SET status = 'RUNNING', lease_until = now() + interval '5 minutes'")
    assert reconcile.run_once(database, FakeGitHub({}), hours=0, days=7) == 0
    with database() as conn:
        conn.execute("UPDATE reconcile_runs SET lease_until = now() - interval '1 minute'")
    assert reconcile.run_once(database, FakeGitHub({}), hours=0, days=7) == 1
    assert runs(database)[0][2] == 'DONE'
