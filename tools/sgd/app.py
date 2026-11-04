"""sgd app list|uninstall: GitHub App 설치 관리 (App 소유자 권한).

App 소유자는 다른 계정에 깔린 설치도 지울 수 있다 (GitHub API DELETE /app/installations/{id}, App JWT).
App 키는 SSM github-app-key에서 읽어 메모리에서만 쓰고, 화면·파일·로그에 남기지 않는다.
지우면 GitHub이 installation.deleted를 보내고, worker가 설치를 REMOVED, 저장소를 UNLINKED로 바꾼다.
"""

import json
import re
import time
import urllib.error
import urllib.request

from . import aws, config
from .util import Abort, ask, info, ok, title, warn

API = "https://api.github.com"


def _app_id():
    path = config.TF_DIR / "terraform.tfvars"
    text = path.read_text() if path.exists() else ""
    match = re.search(r'^\s*github_app_id\s*=\s*"?(\d+)"?', text, re.M)
    if not match:
        raise Abort("infra/envs/prod/terraform.tfvars에 github_app_id가 없습니다")
    return match.group(1)


def _app_jwt():
    import jwt

    key = aws.read_param("github-app-key")
    if not key or key == config.PLACEHOLDER or "PRIVATE KEY" not in key:
        raise Abort("SSM github-app-key가 비어 있습니다 → 'sgd aws secret github-app-key .sgd/secrets/<파일>.pem'")
    now = int(time.time())
    return jwt.encode({"iat": now - 60, "exp": now + 540, "iss": _app_id()}, key, algorithm="RS256")


RETRY_STATUSES = (502, 503, 504)  # GitHub 쪽 일시 오류 (GET·DELETE는 다시 보내도 결과가 같다)


def _call(method, path, token, attempts=3):
    for attempt in range(1, attempts + 1):
        request = urllib.request.Request(API + path, method=method, headers={
            "Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "student-github-dashboard-sgd"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                body = response.read()
                return response.status, (json.loads(body) if body else None)
        except urllib.error.HTTPError as error:
            status = error.code  # 응답 본문은 쓰지 않는다
        except (urllib.error.URLError, OSError) as error:
            if attempt == attempts:
                raise Abort(f"GitHub에 연결할 수 없습니다 ({type(error).__name__})")
            status = None
        if status not in RETRY_STATUSES and status is not None:
            return status, None
        if attempt < attempts:
            info(f"GitHub 일시 오류 ({status or '연결'}), {2 * attempt}초 뒤 다시 시도")
            time.sleep(2 * attempt)
    return status, None


def _describe(item):
    account = item.get("account") or {}
    return (f"{item.get('id')}  {account.get('login')} ({account.get('type')})  "
            f"{item.get('repository_selection')}  설치 {str(item.get('created_at', ''))[:10]}"
            + ("  [정지됨]" if item.get("suspended_at") else ""))


def list_installations():
    title("GitHub App 설치 목록")
    token = _app_jwt()
    items, page = [], 1
    while True:
        status, batch = _call("GET", f"/app/installations?per_page=100&page={page}", token)
        if status != 200 or not isinstance(batch, list):
            raise Abort(f"GitHub 조회 실패 (HTTP {status})")
        items += batch
        if len(batch) < 100:
            break
        page += 1
    for item in items:
        info(_describe(item))
    ok(f"{len(items)}개. 지우려면 'sgd app uninstall <첫 열의 번호>'")


def uninstall(installation_id, auto_yes=False):
    token = _app_jwt()
    status, item = _call("GET", f"/app/installations/{int(installation_id)}", token)
    if status == 404:
        raise Abort(f"설치 {installation_id}가 없습니다 ('sgd app list'로 확인)")
    if status != 200 or not isinstance(item, dict):
        raise Abort(f"GitHub 조회 실패 (HTTP {status})")
    account = (item.get("account") or {}).get("login") or "?"
    title(f"App 설치 삭제: {_describe(item)}")
    warn(f"{account} 계정에서 GitHub App이 제거됩니다. 다시 쓰려면 그 계정이 다시 설치해야 합니다.")
    info("우리 DB에서는 잠시 뒤 이 설치의 저장소가 '제외됨(UNLINKED)'이 되어 관리자 통계에서 빠집니다.")
    if not auto_yes and ask(f"삭제하려면 계정 이름 '{account}'을(를) 그대로 입력") != account:
        raise Abort("취소 (계정 이름이 다름)")
    status, _ = _call("DELETE", f"/app/installations/{int(installation_id)}", token)
    if status not in (204, 404):
        # 502 등은 GitHub가 실제로는 지웠을 수도 있다. 남아 있는지 다시 확인한다
        check, _ = _call("GET", f"/app/installations/{int(installation_id)}", token)
        if check != 404:
            raise Abort(f"삭제 실패 (HTTP {status}). 아직 설치가 남아 있습니다. 잠시 뒤 같은 명령을 다시 실행하세요")
    ok(f"{account}의 설치를 삭제했습니다")
