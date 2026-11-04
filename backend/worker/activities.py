"""push / pull_request / issues → activities (명세 6-1 P0, 7-2).

저장하는 것: 커밋 SHA, PR/이슈 번호, GitHub 로그인/ID, 제목(커밋은 첫 줄), 상태, 시각, URL.
저장하지 않는 것: 이메일, 커밋 메시지 본문, PR/이슈 본문, diff (명세 9장).
LINKED가 아닌 repo의 이벤트는 저장하지 않는다.
"""

from .message import timestamp

TITLE_MAX = 300


def _id(value):
    return value if type(value) is int and value > 0 else None


def _first_line(message):
    if not isinstance(message, str):
        return None
    return message.strip().splitlines()[0][:TITLE_MAX] if message.strip() else None


def _title(value):
    return value[:TITLE_MAX] if isinstance(value, str) else None


def repo_id(payload):
    repo = payload.get('repository')
    return _id(repo.get('id')) if isinstance(repo, dict) else None


def commit_rows(payload):
    """push의 각 커밋. 태그 push, 브랜치 삭제는 활동이 아니다."""
    if not str(payload.get('ref', '')).startswith('refs/heads/') or payload.get('deleted'):
        return []
    sender = payload.get('sender') or {}
    rows = []
    for commit in payload.get('commits') or []:
        sha = commit.get('id')
        if not isinstance(sha, str) or not sha:
            continue
        author = commit.get('author') or {}
        login = author.get('username') if isinstance(author.get('username'), str) else None
        # push payload의 커밋 작성자에는 GitHub ID가 없다. push한 사람과 같을 때만 sender ID를 쓴다.
        github_id = _id(sender.get('id')) if login and login == sender.get('login') else None
        rows.append(('COMMIT', sha, github_id, login, _first_line(commit.get('message')), None,
                     timestamp(commit['timestamp']), commit.get('url')))
    return rows


def item_row(kind, item):
    """PR/이슈 하나. occurred_at은 생성 시각 (주간 통계 기준)."""
    user = item.get('user') or {}
    if kind == 'PR':
        state = 'merged' if item.get('merged') or item.get('merged_at') else item.get('state')
    else:
        state = item.get('state')
    return (kind, str(item['number']), _id(user.get('id')),
            user.get('login') if isinstance(user.get('login'), str) else None,
            _title(item.get('title')), state, timestamp(item['created_at']), item.get('html_url'))


def apply(conn, event, payload):
    rid = repo_id(payload)
    if rid is None:
        return 'IGNORED'
    linked = conn.execute("SELECT 1 FROM repos WHERE repo_id = %s AND status = 'LINKED'", (rid,)).fetchone()
    if not linked:
        return 'IGNORED'

    action = payload.get('action')
    if event == 'push':
        rows = commit_rows(payload)
        reopened = False
    elif event == 'pull_request' and isinstance(payload.get('pull_request'), dict):
        rows, reopened = [item_row('PR', payload['pull_request'])], action == 'reopened'
    elif event == 'issues' and isinstance(payload.get('issue'), dict):
        if action in ('deleted', 'transferred'):
            conn.execute("DELETE FROM activities WHERE repo_id = %s AND kind = 'ISSUE' AND ref = %s",
                         (rid, str(payload['issue']['number'])))
            return 'PROCESSED'
        rows, reopened = [item_row('ISSUE', payload['issue'])], action == 'reopened'
    else:
        return 'IGNORED'

    for kind, ref, github_id, login, title, state, occurred_at, url in rows:
        conn.execute('''
            INSERT INTO activities(repo_id, kind, ref, actor_github_id, actor_login, title, state, occurred_at, url)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (repo_id, kind, ref) DO UPDATE SET
                title = COALESCE(EXCLUDED.title, activities.title),
                url = COALESCE(EXCLUDED.url, activities.url),
                -- 늦게 도착한 opened가 closed/merged를 되돌리지 않는다. merged는 최종 상태.
                state = CASE
                    WHEN activities.state = 'merged' THEN activities.state
                    WHEN activities.state IN ('closed', 'merged') AND EXCLUDED.state = 'open' AND NOT %s
                        THEN activities.state
                    ELSE COALESCE(EXCLUDED.state, activities.state) END
            WHERE activities.kind <> 'COMMIT' ''',
            (rid, kind, ref, github_id, login, title, state, occurred_at, url, reopened))
    return 'PROCESSED'
