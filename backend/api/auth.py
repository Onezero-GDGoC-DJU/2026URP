"""GitHub 로그인과 세션 (명세 4장, 8장).

세션은 SESSION_SECRET으로 서명한 쿠키(`session`, 8시간)다. GitHub 사용자 토큰은 로그인 때 사용자 확인에만 쓰고
저장하지 않는다. 권한(role)은 매 요청마다 DB의 users에서 읽는다.
"""

import base64
import hashlib
import hmac
import http.client
import json
import logging
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("api")

SESSION_COOKIE = "session"
STATE_COOKIE = "oauth_state"
SESSION_TTL = 8 * 3600
STATE_TTL = 600
GITHUB_TIMEOUT = 10


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def session_secret():
    value = os.environ.get("SESSION_SECRET", "")
    return value.encode() if len(value) >= 16 else None


def github_client():
    client_id = os.environ.get("GITHUB_CLIENT_ID", "")
    client_secret = os.environ.get("GITHUB_CLIENT_SECRET", "")
    # SSM 초기값 CHANGE_ME는 "아직 안 넣음" (runtime.md: 비어 있으면 GitHub 연동 비활성)
    if not client_id or client_secret in ("", "CHANGE_ME"):
        return None
    return client_id, client_secret


def public_base_url():
    return os.environ.get("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")


def secure_cookies():
    return public_base_url().startswith("https://")


def sign(purpose, data, ttl, now=None):
    key = session_secret()
    if key is None:
        raise RuntimeError("SESSION_SECRET not set")
    body = _b64(json.dumps({**data, "p": purpose, "exp": int((now or time.time()) + ttl)},
                           separators=(",", ":")).encode())
    mac = _b64(hmac.new(key, body.encode(), hashlib.sha256).digest())
    return f"{body}.{mac}"


def unsign(purpose, value, now=None):
    key = session_secret()
    if key is None or not value or value.count(".") != 1:
        return None
    body, mac = value.split(".")
    expected = _b64(hmac.new(key, body.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(mac, expected):
        return None
    try:
        data = json.loads(_unb64(body))
    except ValueError:
        return None
    if data.get("p") != purpose or not isinstance(data.get("exp"), int) or data["exp"] < (now or time.time()):
        return None
    return data


def new_session(user_id):
    return sign("session", {"uid": user_id, "n": secrets.token_urlsafe(16)}, SESSION_TTL)


def csrf_token(session):
    key = session_secret()
    return _b64(hmac.new(key, f"csrf:{session['n']}".encode(), hashlib.sha256).digest())


def safe_next(value):
    """로그인 후 돌아갈 경로. 같은 사이트 상대경로만 허용 (openapi /auth/github/login)."""
    if isinstance(value, str) and value.startswith("/") and not value.startswith("//") and "\\" not in value:
        return value
    return "/"


def authorize_url(client_id, state):
    query = urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": f"{public_base_url()}/auth/github/callback",
        "state": state,
        "allow_signup": "false",
        # 브라우저의 GitHub 로그인 계정으로 바로 넘어가지 않고 계정 선택 화면을 띄운다 (다른 계정으로 로그인 가능)
        "prompt": "select_account",
    })
    return f"https://github.com/login/oauth/authorize?{query}"


def with_login_result(path, result):
    """로그인을 시작한 화면(next)으로 돌려보낼 때 결과(failed, cancelled)를 붙인다."""
    return f"{path}{'&' if '?' in path else '?'}login={result}"


def _request(url, data=None, headers=None):
    request = urllib.request.Request(url, data=data, headers={
        "Accept": "application/json", "User-Agent": "student-github-dashboard", **(headers or {})})
    with urllib.request.urlopen(request, timeout=GITHUB_TIMEOUT) as response:
        return json.loads(response.read())


def code_name(value):
    """GitHub 오류 코드(access_denied, incorrect_client_credentials 등)를 로그용으로. 형식이 다르면 'other'."""
    return value if isinstance(value, str) and re.fullmatch(r"[a-z0-9_]{1,64}", value) else "other"


def _failed(stage, reason):
    # 원인 코드만 남긴다. code, 토큰, client secret은 로그에 쓰지 않는다.
    log.warning("github login failed", extra={"fields": {"stage": stage, "reason": reason}})


def github_user(code):
    """code → 사용자 토큰 → GET /user. 토큰은 여기서만 쓰고 버린다. 실패하면 None (원인은 로그)."""
    client_id, client_secret = github_client()
    try:
        answer = _request("https://github.com/login/oauth/access_token", urllib.parse.urlencode({
            "client_id": client_id, "client_secret": client_secret, "code": code,
            "redirect_uri": f"{public_base_url()}/auth/github/callback",
        }).encode())
        token = answer.get("access_token") if isinstance(answer, dict) else None
        if not token:
            # 예: incorrect_client_credentials(SSM client secret 틀림), redirect_uri_mismatch(Callback URL 틀림),
            #     bad_verification_code(code 만료·재사용)
            _failed("access_token", code_name(answer.get("error") if isinstance(answer, dict) else None))
            return None
        user = _request("https://api.github.com/user", headers={
            "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"})
    except urllib.error.HTTPError as e:
        _failed("http", e.code)
        return None
    except (OSError, http.client.HTTPException, ValueError) as e:
        # URLError·TimeoutError·SSL 오류(OSError), 응답을 읽다 끊김(RemoteDisconnected, IncompleteRead)
        _failed("network", type(e).__name__)
        return None
    if not isinstance(user, dict) or type(user.get("id")) is not int or not isinstance(user.get("login"), str):
        _failed("user", "unexpected_response")
        return None
    # 이 사용자가 GitHub에서 실제로 접근할 수 있는 (이 App이 설치된) 저장소. 실패해도 로그인은 된다 (None = 모름)
    try:
        repo_ids = accessible_repo_ids(token)
    except urllib.error.HTTPError as e:
        _failed("repos_http", e.code)
        repo_ids = None
    except (OSError, http.client.HTTPException, ValueError) as e:
        _failed("repos", type(e).__name__)
        repo_ids = None
    return {"github_id": user["id"], "login": user["login"], "repo_ids": repo_ids}


MAX_INSTALLATIONS = 50
MAX_REPO_PAGES = 10


def accessible_repo_ids(token):
    """GET /user/installations → 설치마다 GET /user/installations/{id}/repositories (사용자 토큰).
    GitHub이 '이 사용자가 읽기 이상 권한이 있는 저장소'만 돌려준다. 저장소 id 목록 (정렬)."""
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    answer = _request("https://api.github.com/user/installations?per_page=100", headers=headers)
    installations = answer.get("installations") if isinstance(answer, dict) else None
    if not isinstance(installations, list):
        raise ValueError("unexpected installations")
    ids = set()
    for installation in installations[:MAX_INSTALLATIONS]:
        installation_id = installation.get("id") if isinstance(installation, dict) else None
        if type(installation_id) is not int:
            continue
        for page in range(1, MAX_REPO_PAGES + 1):
            answer = _request(f"https://api.github.com/user/installations/{installation_id}/repositories"
                              f"?per_page=100&page={page}", headers=headers)
            repos = answer.get("repositories") if isinstance(answer, dict) else None
            if not isinstance(repos, list):
                raise ValueError("unexpected repositories")
            ids.update(repo["id"] for repo in repos if isinstance(repo, dict) and type(repo.get("id")) is int)
            if len(repos) < 100:
                break
    return sorted(ids)
