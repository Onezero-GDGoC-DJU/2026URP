"""reconcile: 빠진 활동을 GitHub API로 다시 읽어 채운다 (명세 P1, 공통 명세 C-3·D-4, T10).

webhook이 빠지는 경우(수신 실패, DLQ로 간 메시지, 이벤트 구독을 늦게 켠 기간, 큐 보관 4일을 넘긴 worker 중지)를
메운다. backfill과 같은 읽기 코드(backfill.fetch)와 같은 저장 규칙(activities.upsert)을 쓰므로 중복이 생기지 않고,
늦게 도착한 webhook이 와도 결과가 같다. 큐, S3 원본, processed_deliveries는 쓰지 않는다 (공통 명세 C-2).

- 실행 단위는 reconcile_runs 한 행. worker가 RECONCILE_HOURS(기본 6, 0이면 정기 실행 끔)마다 SCHEDULE 행을 만들고,
  관리자는 POST /api/admin/reconcile로 MANUAL 행을 만든다. 열린 실행은 한 번에 하나 (부분 UNIQUE 인덱스).
- 대상: LINKED 저장소 중 설치가 ACTIVE인 것 (webhook을 저장하는 범위와 같다).
- 기간(since): 최근 RECONCILE_DAYS일(기본 7). 마지막으로 끝난 실행이 그보다 오래됐으면 그때부터 1시간 겹쳐서,
  최대 MAX_GAP_DAYS일. 그 기간에 바뀐 PR·이슈(오래된 PR의 병합·리뷰 포함), 그 PR들의 리뷰, 그 기간의 커밋을 읽는다.
- 상태는 webhook과 같은 규칙이다: merged·dismissed는 최종, closed를 open으로 되돌리지 않는다 (빠진 reopened는
  다음 webhook이 고친다). 이슈 삭제처럼 목록에서 사라진 것은 지우지 않는다.
- 저장소 하나를 읽지 못해도(권한, 일시 오류) 나머지는 계속하고 failed_repos에 센다. 다음 실행이 다시 읽는다.
- worker가 실행 중에 멈추면 lease_until이 지난 뒤 다시 잡는다.
"""

import time
from datetime import timedelta

from . import activities, backfill
from .github import GitHubError
from .log import emit

LEASE = timedelta(minutes=15)
OVERLAP = timedelta(hours=1)
MAX_GAP_DAYS = 30

TARGETS = '''
    SELECT r.repo_id, r.full_name, r.installation_id
    FROM repos r JOIN installations i ON i.installation_id = r.installation_id
    WHERE r.status = 'LINKED' AND i.status = 'ACTIVE'
    ORDER BY r.repo_id'''


def schedule(conn, hours):
    """마지막 요청에서 hours가 지났으면 정기 실행을 하나 만든다 (이미 열린 실행이 있으면 그대로)."""
    if hours <= 0:
        return
    conn.execute('''
        INSERT INTO reconcile_runs (trigger)
        SELECT 'SCHEDULE' WHERE NOT EXISTS (
            SELECT 1 FROM reconcile_runs WHERE requested_at > now() - make_interval(hours => %s))
        ON CONFLICT DO NOTHING''', (hours,))


def claim(conn, days):
    """기다리는 실행(또는 lease가 지난 실행)을 잡고 기간을 정한다. (id, since) 또는 None."""
    return conn.execute('''
        UPDATE reconcile_runs SET
            status = 'RUNNING', started_at = now(), lease_until = now() + %(lease)s,
            since = GREATEST(
                now() - make_interval(days => %(max_days)s),
                LEAST(now() - make_interval(days => %(days)s),
                      COALESCE((SELECT max(started_at) FROM reconcile_runs WHERE status = 'DONE'), now())
                      - %(overlap)s))
        WHERE id = (SELECT id FROM reconcile_runs
                    WHERE status = 'PENDING' OR (status = 'RUNNING' AND lease_until < now())
                    ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
        RETURNING id, since''',
        {'lease': LEASE, 'max_days': MAX_GAP_DAYS, 'days': days, 'overlap': OVERLAP}).fetchone()


def run_once(connection_factory, github, hours, days):
    """정기 실행을 만들고, 기다리는 실행이 있으면 끝까지 한다. 실행했으면 1, 아니면 0.
    RECONCILE_HOURS=0이어도 관리자가 요청한 실행은 한다."""
    if github is None:  # App 키가 없으면 GitHub API를 부를 수 없다
        return 0
    with connection_factory() as conn:
        schedule(conn, hours)
        run = claim(conn, days)
        if run is None:
            return 0
        run_id, since = run
        try:
            result = reconcile(conn, github, run_id, since)
        except Exception as error:
            _finish(conn, run_id, 'FAILED', error=type(error).__name__)
            emit('reconcile_failed', run_id=run_id, error_type=type(error).__name__)
            return 1
        _finish(conn, run_id, 'DONE', **result)
        emit('reconcile_finished', run_id=run_id, since=since.isoformat(), **result)
        return 1


def reconcile(conn, github, run_id, since):
    targets = conn.execute(TARGETS).fetchall()
    started = time.monotonic()
    totals = {'repos': len(targets), 'items': 0, 'added': 0, 'failed_repos': 0, 'error': None}
    truncated = 0
    for repo_id, full_name, installation_id in targets:
        conn.execute('UPDATE reconcile_runs SET lease_until = now() + %s WHERE id = %s', (LEASE, run_id))
        notes = {}
        try:
            rows = backfill.fetch(github, installation_id, full_name, since, notes, recent=True)
        except GitHubError as error:
            reason = f'http_{error.status}' if error.status else 'network'
            totals['failed_repos'] += 1
            totals['error'] = totals['error'] or reason
            emit('reconcile_repo_failed', run_id=run_id, repo_id=repo_id, reason=reason)
            continue
        truncated += bool(notes.get('truncated'))
        with conn.transaction():
            # 읽는 동안 repo가 빠졌으면 저장하지 않는다 (webhook·backfill과 같은 규칙)
            linked = conn.execute("SELECT 1 FROM repos WHERE repo_id = %s AND status = 'LINKED' FOR SHARE",
                                  (repo_id,)).fetchone()
            if not linked:
                continue
            before = _count(conn, repo_id)
            activities.upsert(conn, repo_id, rows)
            added = _count(conn, repo_id) - before
        totals['items'] += len(rows)
        totals['added'] += added
        if added:
            emit('reconcile_recovered', run_id=run_id, repo_id=repo_id, added=added)
    if truncated and totals['error'] is None:
        totals['error'] = 'truncated'
    emit('reconcile_scanned', run_id=run_id, truncated=truncated, seconds=round(time.monotonic() - started, 1))
    return totals


def _count(conn, repo_id):
    return conn.execute('SELECT count(*) FROM activities WHERE repo_id = %s', (repo_id,)).fetchone()[0]


def _finish(conn, run_id, status, repos=None, items=None, added=None, failed_repos=None, error=None):
    conn.execute('''UPDATE reconcile_runs SET status = %s, repos = %s, items = %s, added = %s, failed_repos = %s,
                           last_error = %s, finished_at = now(), lease_until = NULL
                    WHERE id = %s''', (status, repos, items, added, failed_repos, error, run_id))
