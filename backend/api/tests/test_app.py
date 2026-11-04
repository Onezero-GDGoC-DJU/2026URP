"""api 단위 테스트 (DB 없이). 실제 DB 흐름은 tests/e2e/test_api_contract.py."""

from datetime import datetime, timezone

import psycopg
import pytest
from fastapi.testclient import TestClient

from backend.api import app as api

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
        return type("Cursor", (), {"fetchall": lambda _self: rows})()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-admin-token")
    monkeypatch.setenv("APP_VERSION", "v9.9.9")
    return TestClient(api.app)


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
