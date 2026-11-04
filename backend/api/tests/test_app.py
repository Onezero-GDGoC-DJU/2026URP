"""api 단위 테스트 (DB 없이). 실제 DB 흐름은 tests/e2e/test_api_contract.py."""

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

def user_row(role="ADMIN", uid=1):
    return {"id": uid, "github_id": 20000001, "login": "example-admin", "role": role, "consented_at": None}


def login_as(client, monkeypatch, role="ADMIN"):
    client.cookies.set(auth.SESSION_COOKIE, auth.new_session(1))
    return use_db(monkeypatch, FakeConn([user_row(role)], []))


def test_login_disabled_without_github_client(client):
    assert client.get("/auth/github/login").json()["error"] == "github_disabled"


def test_login_redirects_to_github_and_callback_sets_session(client, monkeypatch):
    monkeypatch.setenv("GITHUB_CLIENT_ID", "Iv-test")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "test-client-secret")
    response = client.get("/auth/github/login?next=/admin")
    assert response.status_code == 302
    location = urllib.parse.urlparse(response.headers["location"])
    params = urllib.parse.parse_qs(location.query)
    assert location.netloc == "github.com" and params["client_id"] == ["Iv-test"]
    assert params["redirect_uri"] == ["http://localhost:8000/auth/github/callback"]

    assert client.get("/auth/github/callback?code=c&state=wrong").status_code == 400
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
    assert body["user"] == {"id": 1, "github_id": 20000001, "login": "example-admin", "role": "STUDENT"}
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
    assert client.get("/auth/github/login").json()["error"] == "github_disabled"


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
    _, csrf = as_admin(client, monkeypatch, [], role="PROFESSOR")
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
