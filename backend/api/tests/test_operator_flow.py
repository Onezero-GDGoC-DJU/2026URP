"""운영자 ID 로그인 전체 흐름 (실제 PostgreSQL). WORKER_TEST_DB_DSN이 없으면 건너뛴다."""

import os
import time
import uuid

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.rows import dict_row

from backend.api import app as api
from backend.api import auth, operators
from backend.worker.db import migrate

STRONG = "Strong-Password-2026!"


@pytest.fixture
def db(monkeypatch):
    dsn = os.environ.get("WORKER_TEST_DB_DSN")
    if not dsn:
        pytest.skip("Set WORKER_TEST_DB_DSN to run real PostgreSQL api tests")
    schema = "api_test_" + uuid.uuid4().hex
    admin = psycopg.connect(dsn, autocommit=True)
    admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

    def connect():
        conn = psycopg.connect(dsn, autocommit=True, row_factory=dict_row, options=f"-c search_path={schema}")
        return conn

    try:
        with psycopg.connect(dsn, autocommit=True, options=f"-c search_path={schema}") as conn:
            migrate(conn)
        monkeypatch.setattr(api, "connect", connect)
        yield connect
    finally:
        admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
        admin.close()


@pytest.fixture
def client(monkeypatch, db):
    monkeypatch.setenv("SESSION_SECRET", "test-session-secret-0123456789")
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://localhost:8000")
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    return TestClient(api.app, follow_redirects=False)


def make_operator(db, username, role="SUPER_ADMIN", password="Temp-Password-1!", must_change=True):
    with db() as conn:
        uid = conn.execute("INSERT INTO users (github_id, login, role, name) VALUES (NULL, %s, %s, %s) RETURNING id",
                           (username, role, username)).fetchone()["id"]
        conn.execute("""INSERT INTO operator_credentials (user_id, username, password_hash, must_change_password,
                                                          temp_password_expires_at)
                        VALUES (%s, %s, %s, %s, now() + interval '72 hours')""",
                     (uid, username, operators.hash_password(password), must_change))
    return uid


def login(client, username, password):
    return client.post("/auth/admin/login", json={"username": username, "password": password})


def otp_now(secret, offset=0):
    return operators.totp_code(secret, int(time.time() // 30) + offset)


def full_login(client, db, username, temp, new=STRONG):
    """임시 비밀번호 → 변경 → OTP 등록 → ACTIVE. OTP 비밀키를 돌려준다."""
    first = login(client, username, temp)
    assert first.status_code == 200 and first.json()["stage"] == "PASSWORD_CHANGE", first.json()
    csrf = {"X-CSRF-Token": first.json()["csrf_token"]}
    changed = client.post("/auth/admin/password", json={"current_password": temp, "new_password": new}, headers=csrf)
    assert changed.json() == {"stage": "OTP_SETUP"}, changed.json()
    secret = client.get("/auth/admin/otp/setup").json()["secret"]
    old_cookie = client.cookies.get(api.OPERATOR_COOKIE)
    done = client.post("/auth/admin/otp/setup", json={"code": otp_now(secret)}, headers=csrf)
    assert done.status_code == 200 and done.json()["stage"] == "ACTIVE", done.json()
    assert client.cookies.get(api.OPERATOR_COOKIE) != old_cookie  # ACTIVE가 되면 토큰을 새로 발급
    return secret, {"X-CSRF-Token": done.json()["csrf_token"]}


def test_super_admin_first_login_forces_password_change_and_otp(client, db):
    make_operator(db, "superadmin")
    pending = login(client, "superadmin", "Temp-Password-1!")
    assert pending.json()["stage"] == "PASSWORD_CHANGE"
    assert client.get("/api/admin/repos").status_code == 401  # 단계가 남은 세션으로는 아무것도 못 함
    csrf = {"X-CSRF-Token": pending.json()["csrf_token"]}
    weak = client.post("/auth/admin/password", json={"current_password": "Temp-Password-1!", "new_password": "short"},
                       headers=csrf)
    assert weak.status_code == 400 and weak.json()["error"] == "weak_password"
    client.cookies.clear()
    secret, csrf = full_login(client, db, "superadmin", "Temp-Password-1!")
    me = client.get("/api/me").json()
    assert me["user"]["role"] == "SUPER_ADMIN" and me["auth"] == "operator"
    assert client.get("/api/admin/repos").status_code == 200

    # 로그아웃하면 서버에서 바로 무효
    cookie = client.cookies.get(api.OPERATOR_COOKIE)
    assert client.post("/auth/logout", headers=csrf).status_code == 204
    client.cookies.set(api.OPERATOR_COOKIE, cookie)
    assert client.get("/api/me").status_code == 401
    client.cookies.clear()

    # 다음 로그인은 ID/PW → OTP. 같은 단계의 코드는 다시 못 쓴다
    again = login(client, "superadmin", STRONG)
    assert again.json()["stage"] == "OTP"
    csrf = {"X-CSRF-Token": again.json()["csrf_token"]}
    with db() as conn:
        last = conn.execute("SELECT totp_last_step FROM operator_credentials").fetchone()["totp_last_step"]
    replay = client.post("/auth/admin/otp", json={"code": operators.totp_code(secret, last)}, headers=csrf)
    assert replay.status_code == 401 and replay.json()["error"] == "invalid_otp"
    ok = client.post("/auth/admin/otp", json={"code": operators.totp_code(secret, last + 1)}, headers=csrf)
    assert ok.json()["stage"] == "ACTIVE"


def locked(db, username="superadmin"):
    with db() as conn:
        return conn.execute("SELECT locked_until > now() AS locked FROM operator_credentials WHERE username = %s",
                            (username,)).fetchone()["locked"]


def test_lockout_is_silent_and_not_a_password_oracle(client, db):
    make_operator(db, "superadmin", password=STRONG, must_change=False)
    unknown = login(client, "nobody", STRONG)
    wrong = login(client, "superadmin", "Wrong-Password-1!")
    generic = {"error": "invalid_credentials", "message": api.INVALID_LOGIN}
    assert unknown.json() == wrong.json() == generic
    for _ in range(operators.LOCK_AFTER - 1):
        assert login(client, "superadmin", "Wrong-Password-1!").json() == generic  # 5번째도 같은 응답 (ID 존재 안 드러냄)
    assert locked(db)
    assert login(client, "superadmin", STRONG).json() == generic  # 잠긴 동안 맞는 비밀번호도 같은 응답
    with db() as conn:
        audit = [r["target"] for r in conn.execute("SELECT target FROM audit_logs")]
    assert "unknown_id" in audit and not any("nobody" in t for t in audit)  # 입력한 ID 원문은 남기지 않음


def test_ip_limit_uses_cloudfront_viewer_address(client, db):
    make_operator(db, "superadmin", password=STRONG, must_change=False)
    viewer = {"CloudFront-Viewer-Address": "203.0.113.5:44321"}
    with db() as conn:
        conn.execute("INSERT INTO login_attempts (ip) SELECT '203.0.113.5' FROM generate_series(1, 20)")
    assert client.post("/auth/admin/login", json={"username": "superadmin", "password": STRONG},
                       headers=viewer).status_code == 429
    other = {"CloudFront-Viewer-Address": "198.51.100.7:1234"}
    assert client.post("/auth/admin/login", json={"username": "superadmin", "password": STRONG},
                       headers=other).json()["stage"] == "OTP_SETUP"


def test_otp_guessing_locks_even_with_the_right_password(client, db):
    make_operator(db, "superadmin")
    secret, _ = full_login(client, db, "superadmin", "Temp-Password-1!")
    client.cookies.clear()
    first = login(client, "superadmin", STRONG)
    csrf = {"X-CSRF-Token": first.json()["csrf_token"]}
    for _ in range(3):
        assert client.post("/auth/admin/otp", json={"code": "000000"}, headers=csrf).status_code == 401
    client.cookies.clear()
    again = login(client, "superadmin", STRONG)  # 비밀번호가 맞아도 OTP 실패 횟수는 그대로
    csrf = {"X-CSRF-Token": again.json()["csrf_token"]}
    assert client.post("/auth/admin/otp", json={"code": "000000"}, headers=csrf).status_code == 401
    assert client.post("/auth/admin/otp", json={"code": "000000"}, headers=csrf).status_code == 423  # 합쳐서 5번
    assert locked(db)
    client.cookies.clear()
    assert login(client, "superadmin", STRONG).json()["error"] == "invalid_credentials"


def test_attacker_lockout_does_not_end_active_sessions(client, db):
    make_operator(db, "superadmin")
    full_login(client, db, "superadmin", "Temp-Password-1!")
    attacker = TestClient(api.app, follow_redirects=False)
    for _ in range(operators.LOCK_AFTER):
        login(attacker, "superadmin", "Wrong-Password-1!")
    assert locked(db)
    assert client.get("/api/me").status_code == 200  # 이미 로그인한 최고관리자는 쫓겨나지 않는다


def test_typos_then_right_password_keep_the_full_otp_budget(client, db):
    make_operator(db, "superadmin")
    secret, _ = full_login(client, db, "superadmin", "Temp-Password-1!")
    client.cookies.clear()
    for _ in range(operators.LOCK_AFTER - 1):  # 비밀번호 4번 틀림
        assert login(client, "superadmin", "Wrong-Password-1!").status_code == 401
    right = login(client, "superadmin", STRONG)
    assert right.json()["stage"] == "OTP"  # 5번째에 맞히면 비밀번호 횟수는 0
    csrf = {"X-CSRF-Token": right.json()["csrf_token"]}
    for _ in range(operators.LOCK_AFTER - 1):  # OTP 4번 틀려도 아직 안 잠김
        assert client.post("/auth/admin/otp", json={"code": "000000"}, headers=csrf).status_code == 401
    with db() as conn:
        last = conn.execute("SELECT totp_last_step FROM operator_credentials").fetchone()["totp_last_step"]
    done = client.post("/auth/admin/otp", json={"code": operators.totp_code(secret, last + 1)}, headers=csrf)
    assert done.json()["stage"] == "ACTIVE"
    with db() as conn:
        counts = conn.execute("SELECT failed_attempts, otp_failed_attempts FROM operator_credentials").fetchone()
    assert counts == {"failed_attempts": 0, "otp_failed_attempts": 0}  # 모두 맞히면 둘 다 0


def test_enrolled_otp_secret_is_never_shown_again_and_pending_logout_ends_the_stage(client, db):
    make_operator(db, "superadmin", password=STRONG, must_change=False)
    other = TestClient(api.app, follow_redirects=False)
    mine = login(client, "superadmin", STRONG)
    login(other, "superadmin", STRONG)  # 같은 비밀번호로 다른 곳에서도 등록 단계
    csrf = {"X-CSRF-Token": mine.json()["csrf_token"]}
    secret = client.get("/auth/admin/otp/setup").json()["secret"]
    assert client.post("/auth/admin/otp/setup", json={"code": otp_now(secret)}, headers=csrf).json()["stage"] == "ACTIVE"
    leaked = other.get("/auth/admin/otp/setup")
    assert leaked.status_code == 409 and "secret" not in leaked.json()  # 등록된 키는 다른 단계 세션에 안 보임

    # 처음부터 다시: 단계 세션의 CSRF로 로그아웃하면 서버에서도 끝난다
    third = TestClient(api.app, follow_redirects=False)
    pending = login(third, "superadmin", STRONG)
    assert third.post("/auth/logout", headers={"X-CSRF-Token": pending.json()["csrf_token"]}).status_code == 204
    assert third.get("/auth/admin/state").json()["stage"] is None
    with db() as conn:
        stages = [r["stage"] for r in conn.execute("SELECT stage FROM operator_sessions")]
    assert sorted(stages) == ["ACTIVE", "OTP_SETUP"]  # 내 ACTIVE와 other의 단계 세션만 남음 (third는 끝남)


def test_idle_timeout_and_disabled_account(client, db):
    make_operator(db, "superadmin")
    full_login(client, db, "superadmin", "Temp-Password-1!")
    with db() as conn:
        conn.execute("UPDATE operator_sessions SET last_seen_at = now() - interval '31 minutes'")
    assert client.get("/api/me").status_code == 401
    with db() as conn:
        conn.execute("UPDATE operator_credentials SET disabled_at = now()")
    assert login(client, "superadmin", STRONG).json()["error"] == "invalid_credentials"


def test_super_admin_creates_admin_with_temp_password_and_roles_are_bounded(client, db):
    make_operator(db, "superadmin")
    _, csrf = full_login(client, db, "superadmin", "Temp-Password-1!")
    created = client.post("/api/admin/operators", json={"username": "sw-office", "name": "사업단", "role": "ADMIN"},
                          headers=csrf)
    assert created.status_code == 201
    temp = created.json()["temp_password"]
    assert operators.password_problems(temp, "sw-office") == []
    assert client.post("/api/admin/operators", json={"username": "sw-office", "name": "x", "role": "ADMIN"},
                       headers=csrf).status_code == 409
    assert client.post("/api/admin/operators", json={"username": "x", "name": "x", "role": "ADMIN"},
                       headers=csrf).status_code == 400
    with db() as conn:
        stored = conn.execute("SELECT password_hash FROM operator_credentials WHERE username = 'sw-office'").fetchone()
        github = conn.execute("""INSERT INTO users (github_id, login, role, name, department, registered_at, consented_at)
                                 VALUES (20000001, 'prof-kim', 'GUEST', '김교수', '컴퓨터공학과', now(), now())
                                 RETURNING id""").fetchone()["id"]
        super_id = conn.execute("SELECT id FROM users WHERE login = 'superadmin'").fetchone()["id"]
    assert temp not in stored["password_hash"]  # 임시 비밀번호도 해시만 저장

    # 서브 관리자로 로그인 → 비밀번호 바꾸고 OTP 등록
    client.cookies.clear()
    full_login(client, db, "sw-office", temp)
    me = client.get("/api/me").json()
    csrf = {"X-CSRF-Token": me["csrf_token"]}
    assert me["user"]["role"] == "ADMIN"
    assert client.get("/api/admin/operators").status_code == 403  # 운영자 계정 관리는 최고관리자만
    assert client.patch(f"/api/admin/users/{github}", json={"role": "PROFESSOR"}, headers=csrf).json()["role"] == "PROFESSOR"
    assert client.patch(f"/api/admin/users/{github}", json={"role": "SUPER_ADMIN"}, headers=csrf).status_code == 403
    assert client.patch(f"/api/admin/users/{super_id}", json={"role": "GUEST"}, headers=csrf).status_code == 404
    assert client.patch(f"/api/admin/users/{github}", json={"role": "ADMIN"}).status_code == 403  # CSRF 없음
    assert client.get("/api/admin/audit").status_code == 200

    # 교수(GitHub 계정)는 직위 변경·감사 기록 불가, 프로그램 관리는 가능
    client.cookies.clear()
    client.cookies.set(auth.SESSION_COOKIE, auth.new_session(github))
    me = client.get("/api/me").json()
    csrf = {"X-CSRF-Token": me["csrf_token"]}
    assert me["user"]["role"] == "PROFESSOR" and me["profile_required"] is False
    assert client.get("/api/admin/audit").status_code == 403
    assert client.patch(f"/api/admin/users/{github}", json={"role": "ADMIN"}, headers=csrf).status_code == 403
    program = client.post("/api/admin/programs", json={"year": 2026, "business": "SW중심대학", "name": "캡스톤"},
                          headers=csrf)
    assert program.status_code == 201


def test_temp_password_expiry_and_reset(client, db):
    make_operator(db, "superadmin")
    _, csrf = full_login(client, db, "superadmin", "Temp-Password-1!")
    created = client.post("/api/admin/operators", json={"username": "prof-lee", "name": "이교수", "role": "PROFESSOR"},
                          headers=csrf).json()
    uid = created["item"]["id"]
    with db() as conn:
        conn.execute("UPDATE operator_credentials SET temp_password_expires_at = now() - interval '1 minute' "
                     "WHERE user_id = %s", (uid,))
    other = TestClient(api.app, follow_redirects=False)
    assert login(other, "prof-lee", created["temp_password"]).json()["error"] == "temp_password_expired"
    reset = client.post(f"/api/admin/operators/{uid}/reset-password", headers=csrf).json()["temp_password"]
    assert login(other, "prof-lee", reset).json()["stage"] == "PASSWORD_CHANGE"
    otp_reset = client.post(f"/api/admin/operators/{uid}/reset-otp", headers=csrf)
    assert otp_reset.status_code == 200 and otp_reset.json()["temp_password"]  # OTP 초기화는 비밀번호도 새로
    assert client.patch(f"/api/admin/operators/{uid}", json={"disabled": True}, headers=csrf).json()["item"]["disabled"]
    assert other.get("/auth/admin/state").json()["stage"] is None  # 비활성화하면 세션도 끝


def test_github_signup_chooses_student_or_guest(client, db):
    with db() as conn:
        uid = conn.execute("INSERT INTO users (github_id, login) VALUES (20000009, 'new-person') RETURNING id, role"
                           ).fetchone()
    assert uid["role"] == "GUEST"  # 새 GitHub 계정의 기본 직위
    client.cookies.set(auth.SESSION_COOKIE, auth.new_session(uid["id"]))
    me = client.get("/api/me").json()
    csrf = {"X-CSRF-Token": me["csrf_token"]}
    assert me["profile_required"] is True
    no_id = client.post("/api/me/profile", json={"name": "박학생", "department": "컴퓨터공학과", "consent": True,
                                                 "role": "STUDENT"}, headers=csrf)
    assert no_id.status_code == 400  # 학생은 학번 필요
    ok = client.post("/api/me/profile", json={"name": "박학생", "student_id": "20261111", "department": "컴퓨터공학과",
                                              "consent": True, "role": "STUDENT"}, headers=csrf)
    assert ok.status_code == 204 and client.get("/api/me").json()["user"]["role"] == "STUDENT"
    # 가입 뒤에는 스스로 직위를 못 바꾼다
    client.post("/api/me/profile", json={"name": "박학생", "student_id": "20261111", "department": "컴퓨터공학과",
                                         "consent": True, "role": "GUEST"}, headers=csrf)
    assert client.get("/api/me").json()["user"]["role"] == "STUDENT"
