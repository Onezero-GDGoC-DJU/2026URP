"""과거 활동 가져오기 (backfill. 명세 P1을 11/4에 앞당김).

repo가 LINKED가 되면 backfill_jobs에 작업이 생긴다 (sweep). 이 기능 전부터 있던 repo도 같다.
worker는 큐가 한가할 때 작업을 하나씩 잡아 GitHub API로 커밋(모든 브랜치), PR, 이슈, 리뷰를 읽고
webhook과 같은 규칙(activities.upsert)으로 저장한다. 큐와 S3 원본은 쓰지 않는다 (공통 명세 C-2).

- 저장하는 것은 webhook과 같다: SHA/번호/리뷰 ID, 로그인·ID, 제목(커밋은 첫 줄), 상태, 시각, URL,
  PR 병합 시각, 리뷰가 속한 PR 번호.
- 리뷰는 가져온 PR마다 /pulls/{번호}/reviews를 읽는다 (최근 PR부터 MAX_REVIEW_PULLS개).
  이메일, 작성자 이름, 커밋 메시지 본문, PR/이슈 본문, diff는 저장하지 않는다 (명세 9장).
- 기간: BACKFILL_DAYS (0 = 전체 기록, 기본). 목록 하나당 최대 MAX_PAGES쪽(100건씩)만 읽는다.
- '전체 저장소(all)'로 설치된 경우는 과거 기록을 가져오지 않는다. 설치 가이드는 팀 저장소만 고르게 하고,
  all 설치는 대개 실수라서 관계없는 저장소의 기록까지 한꺼번에 들어오는 것을 막는다 (설치 이후 활동은 수집).
- 멱등: UNIQUE(repo_id, kind, ref) upsert. 실패하면 늦춰서 다시 하고, MAX_ATTEMPTS번째면 FAILED.
  FAILED도 하루 뒤 다시 대상이 된다. 저장소 자체가 없을 때(404)만 바로 FAILED이고,
  지워진 브랜치·PR을 끈 저장소·이슈를 끈 저장소는 그 부분만 건너뛴다.
- 포크한 저장소는 포크한 시점 이후 커밋만 가져온다 (원본 프로젝트의 기록이 팀 활동으로 들어오지 않게).
- 목록 상한(MAX_PAGES)에 걸리면 DONE이되 last_error='truncated'로 남긴다 (오래된 쪽이 빠짐).
- 워커는 이 작업을 별도 스레드에서 돌린다 (__main__.py). 큰 저장소를 읽는 동안에도 webhook 처리는 계속된다.
"""

import time
from datetime import timedelta, timezone
from urllib.parse import quote, urlencode

from . import activities
from .github import GitHubError
from .log import emit
from .message import timestamp

PER_PAGE = 100
MAX_PAGES = 30          # 목록 하나당 최대 3,000건
MAX_BRANCHES = 30       # 기본 브랜치 말고 더 읽는 브랜치 수
MAX_REVIEW_PULLS = 300  # 리뷰를 읽는 PR 수 (PR마다 API 호출 1번 이상)
MAX_ATTEMPTS = 5
RETRY_DELAY = timedelta(minutes=10)
LEASE = timedelta(minutes=15)   # 처리 중 워커가 멈추면 이 시간 뒤 다시 잡는다
PERMANENT = (404, 410, 451)     # 저장소·설치가 없음: 다시 해도 같다


def sweep(conn, days):
    """가져올 수 있는 repo(LINKED, 설치 ACTIVE, selected)에 작업을 만든다.
    SKIPPED였던 작업(그때는 대상이 아니었음)은 다시 대상이 되면 처음부터 한다. DONE/FAILED는 그대로."""
    conn.execute('''
        INSERT INTO backfill_jobs (repo_id, since)
        SELECT r.repo_id, CASE WHEN %(days)s > 0 THEN now() - make_interval(days => %(days)s) END
        FROM repos r JOIN installations i ON i.installation_id = r.installation_id
        WHERE r.status = 'LINKED' AND i.status = 'ACTIVE' AND i.repo_selection = 'selected'
        ON CONFLICT (repo_id) DO UPDATE SET
            status = 'PENDING', since = EXCLUDED.since, attempts = 0, next_attempt_at = now(),
            items = NULL, last_error = NULL, requested_at = now(), finished_at = NULL
        WHERE backfill_jobs.status = 'SKIPPED'
           OR (backfill_jobs.status = 'FAILED' AND backfill_jobs.finished_at < now() - interval '1 day')
        ''', {'days': days})


def claim(conn):
    """기한이 된 작업 하나를 잡는다. 잡는 순간 LEASE만큼 미뤄 두어 중간에 멈춰도 나중에 다시 한다."""
    with conn.transaction():
        job = conn.execute('''
            SELECT j.repo_id, j.since, j.attempts, r.full_name, r.status, r.installation_id,
                   i.repo_selection, i.status
            FROM backfill_jobs j
            JOIN repos r ON r.repo_id = j.repo_id
            JOIN installations i ON i.installation_id = r.installation_id
            WHERE j.status = 'PENDING' AND j.next_attempt_at <= now()
            ORDER BY j.requested_at, j.repo_id
            LIMIT 1
            FOR UPDATE OF j SKIP LOCKED''').fetchone()
        if job:
            conn.execute('UPDATE backfill_jobs SET attempts = attempts + 1, next_attempt_at = now() + %s '
                         'WHERE repo_id = %s', (LEASE, job[0]))
    return job


def run_once(connection_factory, github, days, budget_seconds=15):
    """기한이 된 작업을 budget_seconds 동안 처리한다 (작업 하나는 끝까지). 처리한 작업 수를 돌려준다."""
    if github is None:  # App 키가 없으면 GitHub API를 부를 수 없다
        return 0
    deadline = time.monotonic() + budget_seconds
    count = 0
    with connection_factory() as conn:
        sweep(conn, days)
        while time.monotonic() < deadline:
            job = claim(conn)
            if job is None:
                break
            run_job(conn, github, job)
            count += 1
    return count


def run_job(conn, github, job):
    repo_id, since, attempts, full_name, repo_status, installation_id, selection, installation_status = job
    attempt = attempts + 1
    if repo_status != 'LINKED' or installation_status != 'ACTIVE' or selection != 'selected':
        reason = 'all_repositories' if selection == 'all' else 'not_linked'
        _finish(conn, repo_id, 'SKIPPED', error=reason)
        emit('backfill_skipped', repo_id=repo_id, reason=reason)
        return 'SKIPPED'

    started = time.monotonic()
    notes = {}
    try:
        rows = fetch(github, installation_id, full_name, since, notes)
    except GitHubError as error:
        reason = f'http_{error.status}' if error.status else 'network'
        if error.status in PERMANENT:
            _finish(conn, repo_id, 'FAILED', error=reason)
            result = 'FAILED'
        else:
            result = _retry(conn, repo_id, attempt, reason)
        emit('backfill_failed', repo_id=repo_id, reason=reason, attempt=attempt, result=result)
        return result

    with conn.transaction():
        # 읽는 동안 repo가 빠졌으면 저장하지 않는다 (webhook 경로와 같은 규칙)
        linked = conn.execute("SELECT 1 FROM repos WHERE repo_id = %s AND status = 'LINKED' FOR SHARE",
                              (repo_id,)).fetchone()
        if not linked:
            _finish(conn, repo_id, 'SKIPPED', error='not_linked')
            return 'SKIPPED'
        activities.upsert(conn, repo_id, rows)
        _finish(conn, repo_id, 'DONE', items=len(rows), error='truncated' if notes.get('truncated') else None)
    emit('backfill_finished', repo_id=repo_id, truncated=bool(notes.get('truncated')), fork=bool(notes.get('fork')),
         commits=sum(row[0] == 'COMMIT' for row in rows), prs=sum(row[0] == 'PR' for row in rows),
         issues=sum(row[0] == 'ISSUE' for row in rows), reviews=sum(row[0] == 'REVIEW' for row in rows),
         seconds=round(time.monotonic() - started, 1))
    return 'DONE'


def fetch(github, installation_id, full_name, since, notes=None, recent=False):
    """저장소 하나의 커밋, PR, 리뷰, 이슈 행. recent=True(reconcile)면 since 이후에 바뀐 PR·이슈를 읽는다
    (오래전에 만든 PR이 최근에 병합되거나 리뷰를 받은 것도 잡는다). backfill은 since 이후에 만든 것."""
    notes = {} if notes is None else notes
    by = 'updated' if recent else 'created'
    token = github.installation_token(installation_id)
    repo = '/repos/' + quote(full_name, safe='/')
    info = github.get(repo, token)  # 저장소가 없으면 404 → 바로 FAILED
    commit_since = since
    if isinstance(info, dict):
        if isinstance(info.get('full_name'), str) and info['full_name']:
            repo = '/repos/' + quote(info['full_name'], safe='/')  # 이름이 바뀐 저장소
        if info.get('fork') is True:
            notes['fork'] = True
            try:
                forked = timestamp(info.get('created_at'))
                commit_since = max(since, forked) if since else forked
            except ValueError:
                pass
    pulls = _item_rows(github, token, repo, since, 'PR', notes, by)
    return (_commit_rows(github, token, repo, commit_since, notes)
            + pulls
            + _review_rows(github, token, repo, [row[1] for row in pulls], notes)
            + _item_rows(github, token, repo, since, 'ISSUE', notes, by))


def _pages(github, token, path, params, notes=None):
    """목록 API를 한 쪽(100건)씩 읽는다. 한 쪽이 100건보다 적으면 끝 (Link 헤더는 쓰지 않음).
    MAX_PAGES쪽을 다 채우면 notes['truncated'] = True (오래된 쪽이 빠짐)."""
    for page in range(1, MAX_PAGES + 1):
        batch = github.get(f'{path}?{urlencode({**params, "per_page": PER_PAGE, "page": page})}', token)
        if not isinstance(batch, list):
            raise GitHubError('Invalid list')
        yield batch
        if len(batch) < PER_PAGE:
            return
    if notes is not None:
        notes['truncated'] = True


def _commit_rows(github, token, repo, since, notes=None):
    params = {'since': _utc(since)} if since else {}
    seen, rows = set(), []

    def take(batch):
        new = 0
        for item in batch:
            row = activities.rest_commit_row(item)
            if row and row[1] not in seen:
                seen.add(row[1])
                rows.append(row)
                new += 1
        return new

    try:
        for batch in _pages(github, token, f'{repo}/commits', params, notes):  # 기본 브랜치
            take(batch)
    except GitHubError as error:
        if error.status == 409:  # 빈 저장소
            return []
        raise
    # 다른 브랜치: 처음 보는 커밋이 하나도 없는 쪽이 나오면 그 브랜치는 그만 읽는다 (공통 기록)
    try:
        branches = github.get(f'{repo}/branches?{urlencode({"per_page": PER_PAGE})}', token)
    except GitHubError as error:
        if error.status != 404:
            raise
        branches = []
    names = [b.get('name') for b in branches if isinstance(b, dict)] if isinstance(branches, list) else []
    for name in [n for n in names if isinstance(n, str) and n][:MAX_BRANCHES]:
        try:
            for batch in _pages(github, token, f'{repo}/commits', {**params, 'sha': name}):
                if take(batch) == 0:
                    break
        except GitHubError as error:
            if error.status not in (404, 409, 422):  # 읽는 사이 지워진 브랜치 등은 건너뛴다
                raise
    return rows


def _utc(when):
    return when.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _time(item, key):
    try:
        return timestamp(item.get(key))
    except ValueError:
        return None


def _item_rows(github, token, repo, since, kind, notes=None, by='created'):
    """by: 'created'(만든 시각 역순, backfill) 또는 'updated'(바뀐 시각 역순, reconcile)."""
    path = f'{repo}/pulls' if kind == 'PR' else f'{repo}/issues'
    params = {'state': 'all', 'sort': by, 'direction': 'desc'}
    if by == 'updated' and kind == 'ISSUE' and since:
        params['since'] = _utc(since)  # issues 목록은 바뀐 시각으로 거를 수 있다 (pulls는 없음)
    rows = []
    try:
        for batch in _pages(github, token, path, params, notes):
            for item in batch:
                if not isinstance(item, dict):
                    continue
                when = _time(item, f'{by}_at')
                if since and when and when < since:
                    return rows  # 시각 역순이라 이 뒤는 모두 기간 밖
                if kind == 'ISSUE' and 'pull_request' in item:
                    continue  # issues 목록에는 PR도 섞여 나온다
                try:
                    rows.append(activities.item_row(kind, item))
                except (KeyError, TypeError, ValueError):
                    continue
    except GitHubError as error:
        if error.status in (404, 410):  # PR이나 이슈를 끈 저장소 (저장소 자체는 위에서 확인함)
            return rows
        raise
    return rows


def _review_rows(github, token, repo, numbers, notes=None):
    """PR 번호들(최근 것부터)의 리뷰. PENDING은 activities.review_row가 걸러낸다."""
    if len(numbers) > MAX_REVIEW_PULLS and notes is not None:
        notes['truncated'] = True
    rows = []
    for number in numbers[:MAX_REVIEW_PULLS]:
        try:
            for batch in _pages(github, token, f'{repo}/pulls/{number}/reviews', {}, notes):
                rows.extend(row for row in (activities.review_row(item, number) for item in batch) if row)
        except GitHubError as error:
            if error.status not in (404, 410):  # 읽는 사이 지워진 PR
                raise
    return rows


def _finish(conn, repo_id, status, items=None, error=None):
    conn.execute('''UPDATE backfill_jobs SET status = %s, items = %s, last_error = %s, finished_at = now()
                    WHERE repo_id = %s''', (status, items, error, repo_id))


def _retry(conn, repo_id, attempt, reason):
    if attempt >= MAX_ATTEMPTS:
        _finish(conn, repo_id, 'FAILED', error=reason)
        return 'FAILED'
    conn.execute('UPDATE backfill_jobs SET next_attempt_at = now() + %s, last_error = %s WHERE repo_id = %s',
                 (RETRY_DELAY * attempt, reason, repo_id))
    return 'RETRY'
