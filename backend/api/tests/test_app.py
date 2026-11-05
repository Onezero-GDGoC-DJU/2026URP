"""api 단위 테스트 (DB 없이). 실제 DB 흐름은 tests/e2e/test_api_contract.py."""

import contextlib
import http.client
import json
import logging
import urllib.error
import urllib.parse
from datetime import datetime, timezone

import psycopg
import pytest
from fastapi.testclient import TestClient

from backend.api import app as api
from backend.api import auth

T = datetime(2026, 11, 4, 9, 0, tzinfo=timezone.utc)


class FakeConn:
    def __init__(self, installations, repos, fail=None):
        self.results = [installations, repos]
        self.fail = fail
        self.params = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        if self.fail:
            raise self.fail
        self.params.append(params)
        rows = self.results.pop(0)
        if isinstance(rows, Exception):  # 이 순서의 쿼리에서 DB 오류
            raise rows
        return type("Cursor", (), {"fetchall": lambda _self: rows,
                                   "fetchone": lambda _self: rows[0] if rows else None})()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-admin-token")
    monkeypatch.setenv("APP_VERSION", "v9.9.9")
    monkeypatch.setenv("SESSION_SECRET", "test-session-secret-0123456789")
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://localhost:8000")
    monkeypatch.delenv("GITHUB_CLIENT_ID", raising=False)
    monkeypatch.delenv("GITHUB_CLIENT_SECRET", raising=False)
    return TestClient(api.app, follow_redirects=False)


def use_db(monkeypatch, conn):
    monkeypatch.setattr(api, "connect", lambda: conn)
    return conn


ADMIN = {"Authorization": "Bearer test-admin-token"}


def test_health_without_db(client, monkeypatch):
    monkeypatch.setattr(api, "connect", lambda: (_ for _ in ()).throw(AssertionError("DB 사용 금지")))
    response = client.get("/api/health")
    assert response.status_code == 200 and response.json() == {"status": "ok"}


def test_version(client):
    assert client.get("/api/version").json() == {"version": "v9.9.9"}


@pytest.mark.parametrize("headers, status", [
    ({}, 401),
    ({"Authorization": "Bearer "}, 401),
    ({"Authorization": "Basic test-admin-token"}, 401),
    ({"Authorization": "Bearer wrong-token"}, 403),
])
def test_installations_rejects_missing_or_wrong_token(client, monkeypatch, headers, status):
    use_db(monkeypatch, FakeConn([], [], fail=AssertionError("토큰 검사 전에 DB 조회 금지")))
    response = client.get("/api/installations", headers=headers)
    assert response.status_code == status
    assert response.json()["error"] in ("unauthorized", "forbidden")


def test_installations_rejects_everything_when_admin_token_unset(client, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "")
    assert client.get("/api/installations", headers={"Authorization": "Bearer x"}).status_code == 403


def test_installations_lists_installations_with_repos(client, monkeypatch):
    installation = {"installation_id": 7, "account_login": "team-a", "account_type": "Organization",
                    "repo_selection": "selected", "status": "ACTIVE", "installed_at": T, "removed_at": None}
    repo = {"repo_id": 70, "installation_id": 7, "full_name": "team-a/app", "is_private": True,
            "status": "LINKED", "project_id": None, "last_synced_at": None}
    conn = use_db(monkeypatch, FakeConn([installation], [repo]))

    response = client.get("/api/installations", headers=ADMIN)

    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["installation_id"] == 7 and item["status"] == "ACTIVE"
    assert item["installed_at"] == "2026-11-04T09:00:00+00:00" and item["removed_at"] is None
    assert item["repos"] == [{**repo, "last_synced_at": None}]
    assert conn.params == [{"status": None}, ([7],)]


def test_installations_status_filter(client, monkeypatch):
    conn = use_db(monkeypatch, FakeConn([], []))
    assert client.get("/api/installations?status=REMOVED", headers=ADMIN).json() == {"items": []}
    assert conn.params[0] == {"status": "REMOVED"}
    assert client.get("/api/installations?status=bogus", headers=ADMIN).status_code == 400


@pytest.mark.parametrize("fail, code", [
    (psycopg.errors.UndefinedTable("installations"), "db_not_ready"),
    (psycopg.OperationalError("down"), "db_unavailable"),
])
def test_installations_db_errors_are_503(client, monkeypatch, fail, code):
    use_db(monkeypatch, FakeConn([], [], fail=fail))
    response = client.get("/api/installations", headers=ADMIN)
    assert response.status_code == 503 and response.json()["error"] == code


def test_unknown_path_uses_error_shape(client):
    response = client.get("/api/nope")
    assert response.status_code == 404 and response.json() == {"error": "not_found"}


# ---------------------------------------------------------------------------- 로그인/세션

def user_row(role="ADMIN", uid=1, profile=True):
    info = {"name": "홍길동", "student_id": "20261234", "department": "컴퓨터공학과"} if profile else         {"name": None, "student_id": None, "department": None}
    return {"id": uid, "github_id": 20000001, "login": "example-admin", "role": role, "consented_at": None, **info}


def login_as(client, monkeypatch, role="ADMIN"):
    client.cookies.set(auth.SESSION_COOKIE, auth.new_session(1))
    return use_db(monkeypatch, FakeConn([user_row(role)], []))


def test_login_disabled_without_github_client(client):
    response = client.get("/auth/github/login?next=/my/repos")  # JSON 대신 시작한 화면으로 (?login=failed)
    assert response.status_code == 302 and response.headers["location"] == "/my/repos?login=failed"


def test_login_redirects_to_github_and_callback_sets_session(client, monkeypatch):
    monkeypatch.setenv("GITHUB_CLIENT_ID", "Iv-test")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "test-client-secret")
    response = client.get("/auth/github/login?next=/admin")
    assert response.status_code == 302
    location = urllib.parse.urlparse(response.headers["location"])
    params = urllib.parse.parse_qs(location.query)
    assert location.netloc == "github.com" and params["client_id"] == ["Iv-test"]
    assert params["redirect_uri"] == ["http://localhost:8000/auth/github/callback"]

    wrong = client.get("/auth/github/callback?code=c&state=wrong")
    assert wrong.status_code == 302 and wrong.headers["location"] == "/admin?login=failed"
    monkeypatch.setattr(auth, "github_user", lambda code: {"github_id": 20000001, "login": "example-admin"})
    conn = use_db(monkeypatch, FakeConn([{"id": 1, "role": "ADMIN"}], []))
    response = client.get(f"/auth/github/callback?code=c&state={params['state'][0]}")
    assert response.status_code == 302 and response.headers["location"] == "/admin"
    assert conn.params == [(20000001, "example-admin")]
    session = auth.unsign("session", client.cookies.get(auth.SESSION_COOKIE))
    assert session["uid"] == 1


def test_login_rejects_offsite_next(client, monkeypatch):
    monkeypatch.setenv("GITHUB_CLIENT_ID", "Iv-test")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "test-client-secret")
    client.get("/auth/github/login?next=//evil.example")
    state = auth.unsign("state", client.cookies.get(auth.STATE_COOKIE))
    assert state["next"] == "/"


def test_tampered_or_expired_session_is_rejected(client, monkeypatch):
    use_db(monkeypatch, FakeConn([], [], fail=AssertionError("서명이 틀린 세션으로 DB 조회 금지")))
    value = auth.new_session(1)
    client.cookies.set(auth.SESSION_COOKIE, value[:-2] + "xx")
    assert client.get("/api/me").status_code == 401
    client.cookies.set(auth.SESSION_COOKIE, auth.sign("session", {"uid": 1, "n": "x"}, -10))
    assert client.get("/api/me").status_code == 401
    client.cookies.set(auth.SESSION_COOKIE, auth.sign("state", {"uid": 1, "n": "x"}, 60))
    assert client.get("/api/me").status_code == 401


def test_me_and_logout_with_csrf(client, monkeypatch):
    login_as(client, monkeypatch, "STUDENT")
    body = client.get("/api/me").json()
    assert body["user"] == {"id": 1, "github_id": 20000001, "login": "example-admin", "role": "STUDENT",
                            "name": "홍길동"}
    assert body["auth"] == "github"
    assert body["teams"] == [] and body["consent_required"] is True and body["csrf_token"]
    assert client.post("/auth/logout", headers={"X-CSRF-Token": "wrong"}).status_code == 403
    response = client.post("/auth/logout", headers={"X-CSRF-Token": body["csrf_token"]})
    assert response.status_code == 204 and auth.SESSION_COOKIE in response.headers["set-cookie"]


@pytest.mark.parametrize("role, status", [("STUDENT", 403), ("PROFESSOR", 200), ("ADMIN", 200)])
def test_admin_repos_requires_admin_or_professor(client, monkeypatch, role, status):
    conn = login_as(client, monkeypatch, role)
    conn.results[1] = [{"repo_id": 70, "full_name": "team-a/app", "last_activity_at": T, "commits": 3,
                        "program_id": None, "program_name": None}]
    response = client.get("/api/admin/repos")
    assert response.status_code == status
    if status == 200:
        item = response.json()["items"][0]
        assert item["last_activity_at"] == "2026-11-04T09:00:00+00:00" and item["program_name"] is None


def test_admin_endpoints_need_login(client):
    for path in ("/api/admin/overview", "/api/admin/repos", "/api/admin/repos/1"):
        assert client.get(path).status_code == 401


def test_admin_overview_with_admin_token(client, monkeypatch):
    use_db(monkeypatch, FakeConn([{"commits": 2, "prs": 1, "issues": 1, "last_activity_at": T}],
                                 [{"week_start": T.date(), "commits": 2, "prs": 1, "issues": 1}]))
    body = client.get("/api/admin/overview", headers=ADMIN).json()
    assert body["totals"]["commits"] == 2 and body["weekly"][0]["week_start"] == "2026-11-04"


def test_admin_repo_detail_not_found(client, monkeypatch):
    use_db(monkeypatch, FakeConn([], []))
    assert client.get("/api/admin/repos/999", headers=ADMIN).status_code == 404


def test_install_redirect_without_state_goes_to_install_complete(client, monkeypatch):
    """App 설정 'Request user authorization (OAuth) during installation'이 켜져 있으면 GitHub이 설치 직후
    state 없이 callback으로 보낸다. 참가자는 로그인 없이 설치 완료 화면으로 가야 한다."""
    monkeypatch.setenv("GITHUB_CLIENT_ID", "Iv-test")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setattr(auth, "github_user", lambda code: pytest.fail("설치 리다이렉트에서 토큰 교환 금지"))
    response = client.get("/auth/github/callback?code=c&installation_id=987&setup_action=install")
    assert response.status_code == 302 and response.headers["location"] == "/install/complete"
    assert auth.SESSION_COOKIE not in client.cookies


@pytest.mark.parametrize("code, result", [("access_denied", "cancelled"),
                                          ("redirect_uri_mismatch", "failed"),
                                          ("<script>", "failed")])
def test_callback_error_from_github(client, code, result):
    response = client.get("/auth/github/callback", params={"error": code})
    assert response.status_code == 302 and response.headers["location"] == f"/?login={result}"


class Records(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)


@pytest.fixture
def api_log():
    handler = Records()
    logging.getLogger("api").addHandler(handler)
    yield handler.records
    logging.getLogger("api").removeHandler(handler)


@pytest.mark.parametrize("answer, reason", [
    ({"error": "incorrect_client_credentials", "error_description": "The client_id and/or client_secret"},
     "incorrect_client_credentials"),
    ({"error": "Bad Code!"}, "other"),
    (["not", "a", "dict"], "other"),
])
def test_github_user_logs_only_the_error_code(client, monkeypatch, api_log, answer, reason):
    monkeypatch.setenv("GITHUB_CLIENT_ID", "Iv-test")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setattr(auth, "_request", lambda url, data=None, headers=None: answer)
    assert auth.github_user("the-oauth-code") is None
    assert [r.fields for r in api_log] == [{"stage": "access_token", "reason": reason}]
    logged = json.dumps([r.getMessage() for r in api_log] + [r.fields for r in api_log])
    assert "test-client-secret" not in logged and "the-oauth-code" not in logged


def test_github_user_logs_http_status(client, monkeypatch, api_log):
    monkeypatch.setenv("GITHUB_CLIENT_ID", "Iv-test")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "test-client-secret")

    def fake(url, data=None, headers=None):
        if "access_token" in url:
            return {"access_token": "gho_secret_token"}
        raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)

    monkeypatch.setattr(auth, "_request", fake)
    assert auth.github_user("c") is None
    assert [r.fields for r in api_log] == [{"stage": "http", "reason": 401}]
    assert "gho_secret_token" not in json.dumps([r.fields for r in api_log])


@pytest.mark.parametrize("fault", [http.client.RemoteDisconnected("closed"),
                                   http.client.IncompleteRead(b"x", 10), ConnectionResetError()])
def test_callback_network_fault_mid_response_is_login_failed(client, monkeypatch, api_log, fault):
    """GitHub 응답을 읽다 연결이 끊겨도 500이 아니라 /?login=failed, 원인은 예외 이름만 로그."""
    monkeypatch.setenv("GITHUB_CLIENT_ID", "Iv-test")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "test-client-secret")

    def broken(url, data=None, headers=None):
        raise fault

    monkeypatch.setattr(auth, "_request", broken)
    location = client.get("/auth/github/login").headers["location"]
    state = urllib.parse.parse_qs(urllib.parse.urlparse(location).query)["state"][0]
    response = client.get(f"/auth/github/callback?code=c&state={state}")
    assert response.status_code == 302 and response.headers["location"] == "/?login=failed"
    failed = [r.fields for r in api_log if r.getMessage() == "github login failed"]
    assert failed == [{"stage": "network", "reason": type(fault).__name__}]


def _start_login(client, monkeypatch, next_path):
    monkeypatch.setenv("GITHUB_CLIENT_ID", "Iv-test")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "test-client-secret")
    location = client.get("/auth/github/login", params={"next": next_path}).headers["location"]
    return urllib.parse.parse_qs(urllib.parse.urlparse(location).query)


def test_login_shows_github_account_picker(client, monkeypatch):
    """계정 선택 화면을 띄워 브라우저의 GitHub 계정이 아닌 다른 계정으로도 로그인할 수 있게 한다."""
    assert _start_login(client, monkeypatch, "/")["prompt"] == ["select_account"]


def test_login_failure_returns_to_the_page_that_started_it(client, monkeypatch):
    params = _start_login(client, monkeypatch, "/entry-page")
    monkeypatch.setattr(auth, "github_user", lambda code: None)
    response = client.get(f"/auth/github/callback?code=c&state={params['state'][0]}")
    assert response.status_code == 302 and response.headers["location"] == "/entry-page?login=failed"
    assert auth.SESSION_COOKIE not in client.cookies


def test_login_cancel_returns_to_the_page_that_started_it(client, monkeypatch):
    params = _start_login(client, monkeypatch, "/entry-page")
    response = client.get("/auth/github/callback", params={"error": "access_denied", "state": params["state"][0]})
    assert response.status_code == 302 and response.headers["location"] == "/entry-page?login=cancelled"


def test_with_login_result_keeps_existing_query():
    assert auth.with_login_result("/a", "failed") == "/a?login=failed"
    assert auth.with_login_result("/a?x=1", "cancelled") == "/a?x=1&login=cancelled"


def test_login_disabled_while_client_secret_is_placeholder(client, monkeypatch):
    monkeypatch.setenv("GITHUB_CLIENT_ID", "Iv-test")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "CHANGE_ME")
    response = client.get("/auth/github/login")
    assert response.status_code == 302 and response.headers["location"] == "/?login=failed"


# ---------------------------------------------------------------------------- 사업·프로그램

PROGRAM = {"id": 3, "year": 2026, "business": "SW중심대학", "name": "오픈소스 프로젝트", "is_open": True,
           "created_at": T, "repos": 0}


def as_admin(client, monkeypatch, results, role="ADMIN"):
    """세션 + 이후 쿼리 결과들. 결과 목록의 예외는 그 순서의 쿼리에서 발생한다."""
    conn = login_as(client, monkeypatch, role)
    conn.results = [[user_row(role)]] + results
    session = auth.unsign("session", client.cookies.get(auth.SESSION_COOKIE))
    return conn, {"X-CSRF-Token": auth.csrf_token(session)}


def test_program_list_is_for_stats_readers(client, monkeypatch):
    as_admin(client, monkeypatch, [[PROGRAM]], role="PROFESSOR")
    item = client.get("/api/admin/programs").json()["items"][0]
    assert item["name"] == "오픈소스 프로젝트" and item["created_at"] == "2026-11-04T09:00:00+00:00"


def test_program_create_needs_admin_and_csrf(client, monkeypatch):
    body = {"year": 2026, "business": " SW중심대학 ", "name": "오픈소스 프로젝트", "is_open": True}
    _, csrf = as_admin(client, monkeypatch, [], role="STUDENT")  # 교수는 프로그램 관리 가능, 학생은 불가
    assert client.post("/api/admin/programs", json=body, headers=csrf).status_code == 403
    _, csrf = as_admin(client, monkeypatch, [])
    response = client.post("/api/admin/programs", json=body)
    assert response.status_code == 403 and response.json()["error"] == "csrf"
    as_admin(client, monkeypatch, [])
    assert client.post("/api/admin/programs", json=body, headers=ADMIN).json()["error"] == "csrf"

    conn, csrf = as_admin(client, monkeypatch, [[{"id": 3}], [{"id": 1}], [PROGRAM]])
    response = client.post("/api/admin/programs", json=body, headers=csrf)
    assert response.status_code == 201 and response.json()["item"]["id"] == 3
    assert conn.params[1] == (2026, "SW중심대학", "오픈소스 프로젝트", True)  # 앞뒤 공백 제거
    assert conn.params[2] == (1, "PROGRAM_CREATE", "program:3")            # 감사 기록


@pytest.mark.parametrize("body", [
    {"year": 1999, "business": "a", "name": "b"},
    {"year": 2026, "business": "   ", "name": "b"},
    {"year": 2026, "business": "a", "name": "x" * 101},
    {"business": "a", "name": "b"},
])
def test_program_create_validates(client, monkeypatch, body):
    _, csrf = as_admin(client, monkeypatch, [])
    response = client.post("/api/admin/programs", json=body, headers=csrf)
    assert response.status_code == 400 and response.json()["error"] == "invalid_request"


def test_program_duplicate_and_update(client, monkeypatch):
    body = {"year": 2026, "business": "SW중심대학", "name": "오픈소스 프로젝트"}
    _, csrf = as_admin(client, monkeypatch, [psycopg.errors.UniqueViolation()])
    assert client.post("/api/admin/programs", json=body, headers=csrf).status_code == 409

    conn, csrf = as_admin(client, monkeypatch, [[{"id": 3}], [{"id": 2}], [{**PROGRAM, "is_open": False}]])
    response = client.patch("/api/admin/programs/3", json={"is_open": False}, headers=csrf)
    assert response.status_code == 200 and response.json()["item"]["is_open"] is False
    assert conn.params[1] == {"is_open": False, "id": 3}

    _, csrf = as_admin(client, monkeypatch, [[]])
    assert client.patch("/api/admin/programs/99", json={"name": "x"}, headers=csrf).status_code == 404
    _, csrf = as_admin(client, monkeypatch, [])
    assert client.patch("/api/admin/programs/3", json={}, headers=csrf).status_code == 400
    assert client.patch(f"/api/admin/programs/{2**63}", json={"name": "x"}, headers=csrf).status_code == 400


def test_repo_program_assignment(client, monkeypatch):
    conn, csrf = as_admin(client, monkeypatch, [[{"repo_id": 70, "program_id": 3}], [{"id": 5}]])
    response = client.patch("/api/admin/repos/70", json={"program_id": 3}, headers=csrf)
    assert response.status_code == 200 and response.json() == {"repo_id": 70, "program_id": 3}
    assert conn.params[1] == (3, 70) and conn.params[2] == (1, "REPO_PROGRAM_SET", "repo:70 program:3")

    conn, csrf = as_admin(client, monkeypatch, [[{"repo_id": 70, "program_id": None}], [{"id": 6}]])
    assert client.patch("/api/admin/repos/70", json={"program_id": None}, headers=csrf).status_code == 200
    assert conn.params[1] == (None, 70)

    _, csrf = as_admin(client, monkeypatch, [psycopg.errors.ForeignKeyViolation()])
    response = client.patch("/api/admin/repos/70", json={"program_id": 404}, headers=csrf)
    assert response.status_code == 400 and response.json()["error"] == "unknown_program"
    _, csrf = as_admin(client, monkeypatch, [[]])
    assert client.patch("/api/admin/repos/71", json={"program_id": 3}, headers=csrf).status_code == 404
    _, csrf = as_admin(client, monkeypatch, [])
    assert client.patch("/api/admin/repos/70", json={}, headers=csrf).status_code == 400


def test_admin_repos_filters_by_program(client, monkeypatch):
    conn, _ = as_admin(client, monkeypatch, [[{"repo_id": 70, "full_name": "team-a/app", "program_id": 3,
                                              "program_name": "2026 · SW중심대학 / 오픈소스 프로젝트"}]])
    item = client.get("/api/admin/repos?program_id=3").json()["items"][0]
    assert item["program_name"] == "2026 · SW중심대학 / 오픈소스 프로젝트"
    assert conn.params[1]["program_id"] == 3
    assert client.get("/api/admin/repos?program_id=abc").status_code == 400


def test_public_program_list_needs_login_and_audit_is_admin_only(client, monkeypatch):
    use_db(monkeypatch, FakeConn([], []))
    assert client.get("/api/programs").status_code == 401
    as_admin(client, monkeypatch, [[{"id": 3, "year": 2026, "business": "a", "name": "b", "is_open": True}]],
             role="STUDENT")
    assert client.get("/api/programs").json()["items"][0]["id"] == 3
    as_admin(client, monkeypatch, [], role="PROFESSOR")
    assert client.get("/api/admin/audit").status_code == 403
    as_admin(client, monkeypatch, [[{"id": 1, "created_at": T, "actor_login": "example-admin",
                                     "action": "PROGRAM_CREATE", "target": "program:3"}]])
    assert client.get("/api/admin/audit").json()["items"][0]["created_at"] == "2026-11-04T09:00:00+00:00"


# ---------------------------------------------------------------------------- 참여자: 동의, 내 저장소

def test_accessible_repo_ids_reads_user_installations(monkeypatch):
    pages = {
        "https://api.github.com/user/installations?per_page=100": {"installations": [{"id": 7}, {"id": "x"}, {"id": 8}]},
        "https://api.github.com/user/installations/7/repositories?per_page=100&page=1":
            {"repositories": [{"id": i} for i in range(1, 101)]},
        "https://api.github.com/user/installations/7/repositories?per_page=100&page=2": {"repositories": [{"id": 500}]},
        "https://api.github.com/user/installations/8/repositories?per_page=100&page=1": {"repositories": [{"id": 3}]},
    }
    seen = []

    def fake(url, data=None, headers=None):
        seen.append(headers["Authorization"])
        return pages[url]

    monkeypatch.setattr(auth, "_request", fake)
    ids = auth.accessible_repo_ids("user-token")
    assert ids == list(range(1, 101)) + [500] and set(seen) == {"Bearer user-token"}


def test_login_stores_accessible_repos_and_keeps_old_list_when_github_fails(client, monkeypatch):
    params = _start_login(client, monkeypatch, "/my/repos")
    monkeypatch.setattr(auth, "github_user", lambda code: {"github_id": 20000001, "login": "example-student",
                                                           "repo_ids": [70, 71]})
    conn = use_db(monkeypatch, FakeConn([{"id": 4, "role": "STUDENT"}], []))
    conn.results = [[{"id": 4, "role": "STUDENT"}], [], []]  # upsert, DELETE, INSERT
    conn.transaction = lambda: contextlib.nullcontext()
    response = client.get(f"/auth/github/callback?code=c&state={params['state'][0]}")
    assert response.status_code == 302 and response.headers["location"] == "/my/repos"
    assert conn.params[1:] == [(4,), (4, [70, 71])]  # 지우고 다시 넣는다

    params = _start_login(client, monkeypatch, "/my/repos")
    monkeypatch.setattr(auth, "github_user", lambda code: {"github_id": 20000001, "login": "example-student",
                                                           "repo_ids": None})
    conn = use_db(monkeypatch, FakeConn([{"id": 4, "role": "STUDENT"}], []))
    client.get(f"/auth/github/callback?code=c&state={params['state'][0]}")
    assert len(conn.params) == 1  # 저장소 목록을 못 받으면 예전 목록을 그대로 둔다


def test_consent_needs_login_and_csrf(client, monkeypatch):
    use_db(monkeypatch, FakeConn([], []))
    assert client.post("/api/me/consent").status_code == 401
    as_admin(client, monkeypatch, [], role="STUDENT")
    assert client.post("/api/me/consent").json()["error"] == "csrf"
    conn, csrf = as_admin(client, monkeypatch, [[{"id": 1}]], role="STUDENT")
    assert client.post("/api/me/consent", headers=csrf).status_code == 204
    assert conn.params[1] == (1,)


def test_my_repos_lists_only_accessible_linked_repos(client, monkeypatch):
    conn, _ = as_admin(client, monkeypatch, [[{"repo_id": 70, "checked_at": T}],
                                             [{"repo_id": 70, "full_name": "team-a/app", "program_id": None,
                                               "program_name": None, "last_activity_at": None}]], role="STUDENT")
    conn.results[0] = student()
    body = client.get("/api/my/repos").json()
    assert [item["repo_id"] for item in body["items"]] == [70] and body["checked_at"] == "2026-11-04T09:00:00+00:00"
    assert conn.params[2]["repo_ids"] == [70] and conn.params[2]["status"] == "LINKED"

    conn, _ = as_admin(client, monkeypatch, [[]], role="STUDENT")
    conn.results[0] = student()
    assert client.get("/api/my/repos").json() == {"items": [], "checked_at": None}


def student(consented=True, profile=True):
    return [{**user_row("STUDENT", profile=profile), "consented_at": T if consented else None}]


def test_owner_maps_own_repo_to_an_open_program(client, monkeypatch):
    conn, csrf = as_admin(client, monkeypatch, [[{"ok": 1}], [{"is_open": True}],
                                                [{"repo_id": 70, "program_id": 3}], [{"id": 9}]], role="STUDENT")
    conn.results[0] = student()
    response = client.patch("/api/my/repos/70", json={"program_id": 3}, headers=csrf)
    assert response.status_code == 200 and response.json() == {"repo_id": 70, "program_id": 3}
    assert conn.params[4] == (1, "REPO_PROGRAM_SET", "repo:70 program:3 by:owner")


@pytest.mark.parametrize("results, consented, status, code", [
    ([[]], True, 404, "not_found"),                                   # 내 저장소가 아님
    ([[{"ok": 1}], [{"is_open": False}]], True, 400, "unknown_program"),  # 모집 종료
    ([[{"ok": 1}], []], True, 400, "unknown_program"),                # 없는 프로그램
    ([], False, 403, "consent_required"),                             # 동의 전
])
def test_owner_mapping_is_limited(client, monkeypatch, results, consented, status, code):
    conn, csrf = as_admin(client, monkeypatch, results, role="STUDENT")
    conn.results[0] = student(consented)
    response = client.patch("/api/my/repos/70", json={"program_id": 3}, headers=csrf)
    assert response.status_code == status and response.json()["error"] == code


def test_owner_mapping_needs_csrf(client, monkeypatch):
    conn, _ = as_admin(client, monkeypatch, [], role="STUDENT")
    conn.results[0] = student()
    assert client.patch("/api/my/repos/70", json={"program_id": 3}).json()["error"] == "csrf"


# ---------------------------------------------------------------------------- 회원가입 정보 (이름·학번·학과)

SIGNUP = {"name": " 홍길동 ", "student_id": "20261234", "department": "컴퓨터공학과", "consent": True}


def test_me_says_whether_signup_is_needed(client, monkeypatch):
    conn, _ = as_admin(client, monkeypatch, [[]], role="STUDENT")
    conn.results[0] = student(consented=False, profile=False)
    body = client.get("/api/me").json()
    assert body["profile_required"] is True and body["consent_required"] is True
    assert body["profile"] == {"name": None, "student_id": None, "department": None}

    conn, _ = as_admin(client, monkeypatch, [[]], role="STUDENT")
    conn.results[0] = student()
    body = client.get("/api/me").json()
    assert body["profile_required"] is False and body["profile"]["student_id"] == "20261234"

    conn, _ = as_admin(client, monkeypatch, [[]])
    conn.results[0] = [user_row("ADMIN", profile=False)]
    assert client.get("/api/me").json()["profile_required"] is False  # 운영자는 가입 정보가 없어도 된다


def test_signup_saves_profile_and_consent_without_logging_it(client, monkeypatch, api_log):
    conn, csrf = as_admin(client, monkeypatch, [[{"id": 1}], [{"id": 7}]], role="STUDENT")
    conn.results[0] = student(consented=False, profile=False)
    assert client.post("/api/me/profile", json=SIGNUP, headers=csrf).status_code == 204
    saved = conn.params[1]
    assert (saved["name"], saved["sid"], saved["dept"], saved["role"], saved["consent"], saved["id"]) == (
        "홍길동", "20261234", "컴퓨터공학과", "STUDENT", True, 1)  # 앞뒤 공백 제거
    assert saved["first"] is True and saved["old"] == "STUDENT" and saved["changed"] == "user:1 %"
    assert conn.params[2] == (1, "PROFILE_SET", "user:1")
    logged = json.dumps([r.getMessage() for r in api_log] + [getattr(r, "fields", {}) for r in api_log],
                        ensure_ascii=False)
    assert "홍길동" not in logged and "20261234" not in logged


@pytest.mark.parametrize("change, status, code", [
    ({"student_id": "2026-1234"}, 400, "invalid_request"),
    ({"student_id": "123"}, 400, "invalid_request"),
    ({"name": "  "}, 400, "invalid_request"),
    ({"department": "x" * 51}, 400, "invalid_request"),
    ({"consent": False}, 400, "consent_required"),
])
def test_signup_validates(client, monkeypatch, change, status, code):
    conn, csrf = as_admin(client, monkeypatch, [], role="STUDENT")
    conn.results[0] = student(consented=False, profile=False)
    response = client.post("/api/me/profile", json={**SIGNUP, **change}, headers=csrf)
    assert response.status_code == status and response.json()["error"] == code


def test_signup_rejects_duplicate_student_id_and_needs_csrf(client, monkeypatch):
    conn, csrf = as_admin(client, monkeypatch, [psycopg.errors.UniqueViolation()], role="STUDENT")
    conn.results[0] = student(consented=False, profile=False)
    response = client.post("/api/me/profile", json=SIGNUP, headers=csrf)
    assert response.status_code == 409 and response.json()["error"] == "duplicate_student_id"

    conn, _ = as_admin(client, monkeypatch, [], role="STUDENT")
    assert client.post("/api/me/profile", json=SIGNUP).json()["error"] == "csrf"


def test_my_repos_wait_for_signup(client, monkeypatch):
    conn, csrf = as_admin(client, monkeypatch, [], role="STUDENT")
    conn.results[0] = student(consented=True, profile=False)
    assert client.get("/api/my/repos").json()["error"] == "profile_required"
    conn, csrf = as_admin(client, monkeypatch, [], role="STUDENT")
    conn.results[0] = student(consented=True, profile=False)
    assert client.patch("/api/my/repos/70", json={"program_id": 3}, headers=csrf).json()["error"] == "profile_required"


def test_admin_user_list_is_for_operators_only(client, monkeypatch):
    use_db(monkeypatch, FakeConn([], []))
    assert client.get("/api/admin/users", headers=ADMIN).status_code == 401  # 관리자 토큰으로는 못 봄
    as_admin(client, monkeypatch, [], role="STUDENT")
    assert client.get("/api/admin/users").status_code == 403
    as_admin(client, monkeypatch, [[{"id": 4, "login": "example-student", "name": "홍길동", "student_id": "20261234",
                                     "department": "컴퓨터공학과", "role": "STUDENT", "registered_at": T, "repos": 2}]],
             role="PROFESSOR")
    item = client.get("/api/admin/users").json()["items"][0]
    assert item["name"] == "홍길동" and item["registered_at"] == "2026-11-04T09:00:00+00:00"
    assert item["role_options"] == [] and item["profile_editable"] is False  # 교수는 보기만

    as_admin(client, monkeypatch, [[{"id": 4, "login": "example-student", "name": "홍길동", "student_id": "20261234",
                                     "department": "컴퓨터공학과", "role": "STUDENT", "registered_at": T, "repos": 2},
                                    {"id": 1, "login": "example-admin", "name": None, "student_id": None,
                                     "department": None, "role": "ADMIN", "registered_at": None, "repos": 0}]])
    student, me = client.get("/api/admin/users").json()["items"]
    assert student["role_options"] == list(api.GITHUB_ROLES) and student["profile_editable"] is True
    assert me["role_options"] == [] and me["profile_editable"] is True  # 자기 직위는 못 바꾸고 정보는 고칠 수 있다


def test_repo_detail_shows_signed_up_names(client, monkeypatch):
    stats = [{"repo_id": 70, "full_name": "team-a/app", "program_id": None, "program_name": None,
              "last_activity_at": T}]
    as_admin(client, monkeypatch, [stats, [], [{"login": "example-student", "name": "홍길동", "commits": 3, "prs": 0,
                                                "issues": 0, "last_activity_at": T}], []])
    body = client.get("/api/admin/repos/70").json()
    assert body["by_actor"][0]["name"] == "홍길동"
