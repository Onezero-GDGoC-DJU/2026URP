"""운영자 ID 로그인 전체 흐름 (실제 PostgreSQL). WORKER_TEST_DB_DSN이 없으면 건너뛴다."""

import os
import time
import uuid
from datetime import datetime, timedelta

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
    promoted = client.patch(f"/api/admin/users/{github}", json={"role": "PROFESSOR"}, headers=csrf).json()["item"]
    assert promoted["role"] == "PROFESSOR" and promoted["role_options"] and promoted["profile_editable"]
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


# ---------------------------------------------------------------------------- 참여자 정보 수정

def github_user(db, github_id, login, role="STUDENT", name=None, student_id=None, department=None):
    with db() as conn:
        return conn.execute("""INSERT INTO users (github_id, login, role, name, student_id, department,
                                                  registered_at, consented_at)
                               VALUES (%s, %s, %s, %s, %s, %s, now(), now()) RETURNING id""",
                            (github_id, login, role, name, student_id, department)).fetchone()["id"]


def github_login(client, uid):
    """GitHub 세션 (OAuth 대신 서명한 쿠키). CSRF 헤더를 돌려준다."""
    client.cookies.clear()
    client.cookies.set(auth.SESSION_COOKIE, auth.new_session(uid))
    return {"X-CSRF-Token": client.get("/api/me").json()["csrf_token"]}


def audit_rows(db):
    with db() as conn:
        return [(r["actor_user_id"], r["action"], r["target"])
                for r in conn.execute("SELECT actor_user_id, action, target FROM audit_logs ORDER BY id")]


def test_admin_edits_participant_info(client, db):
    admin = github_user(db, 30001, "office-admin", "ADMIN", "사업단", None, "SW중심대학사업단")
    kim = github_user(db, 30002, "kim-student", "STUDENT", "김학생", "20260001", "컴퓨터공학과")
    lee = github_user(db, 30003, "lee-student", "STUDENT", "이학생", "20260002", "컴퓨터공학과")
    prof = github_user(db, 30004, "park-prof", "PROFESSOR", "박교수", None, "컴퓨터공학과")
    root = github_user(db, 30005, "root-github", "SUPER_ADMIN")  # DB를 직접 고쳐야만 생기는 경우
    operator = make_operator(db, "sw-office", role="ADMIN")
    csrf = github_login(client, admin)

    listed = {item["id"]: item for item in client.get("/api/admin/users").json()["items"]}
    assert operator not in listed  # 운영자 ID 계정은 참여자 목록에 없다
    assert listed[kim]["profile_editable"] is True and listed[kim]["role_options"] == list(api.GITHUB_ROLES)
    assert listed[admin]["profile_editable"] is True and listed[admin]["role_options"] == []  # 자기 정보만
    assert listed[root]["profile_editable"] is False and listed[root]["role_options"] == []

    edited = client.patch(f"/api/admin/users/{kim}", json={"name": " 김철수 ", "department": "소프트웨어학과",
                                                          "student_id": "20260009"}, headers=csrf)
    assert edited.status_code == 200
    item = edited.json()["item"]
    assert (item["name"], item["department"], item["student_id"], item["role"]) == (
        "김철수", "소프트웨어학과", "20260009", "STUDENT")  # 앞뒤 공백 제거
    assert item == {i["id"]: i for i in client.get("/api/admin/users").json()["items"]}[kim]  # 목록 항목과 같은 모양
    assert audit_rows(db)[-1] == (admin, "PROFILE_EDITED", f"user:{kim} name,department,student_id")

    duplicate = client.patch(f"/api/admin/users/{kim}", json={"student_id": "20260002"}, headers=csrf)
    assert duplicate.status_code == 409 and duplicate.json() == {"error": "duplicate_student_id",
                                                                 "message": api.DUPLICATE_STUDENT_ID_ADMIN}
    cleared = client.patch(f"/api/admin/users/{kim}", json={"student_id": None}, headers=csrf).json()["item"]
    assert cleared["student_id"] is None and cleared["name"] == "김철수"  # null은 지우고, 안 보낸 키는 그대로
    assert audit_rows(db)[-1] == (admin, "PROFILE_EDITED", f"user:{kim} student_id")
    logged = len(audit_rows(db))
    same = client.patch(f"/api/admin/users/{kim}", json={"name": "김철수", "role": "STUDENT"}, headers=csrf)
    assert same.status_code == 200 and len(audit_rows(db)) == logged  # 지금 값과 같으면 바꾸지 않음

    both = client.patch(f"/api/admin/users/{lee}", json={"role": "GUEST", "department": "경영학과", "student_id": None},
                        headers=csrf).json()["item"]
    assert (both["role"], both["department"], both["student_id"]) == ("GUEST", "경영학과", None)
    assert audit_rows(db)[-2:] == [(admin, "ROLE_CHANGED", f"user:{lee} STUDENT->GUEST"),
                                   (admin, "PROFILE_EDITED", f"user:{lee} department,student_id")]
    targets = " ".join(target for _, _, target in audit_rows(db))
    assert not any(value in targets for value in ("김철수", "소프트웨어학과", "20260009", "경영학과"))  # 값은 남기지 않음

    for body in ({}, {"name": None}, {"role": None}, {"department": "  "}, {"student_id": "2026-0001"}):
        response = client.patch(f"/api/admin/users/{kim}", json=body, headers=csrf)
        assert response.status_code == 400 and response.json()["error"] == "invalid_request", body
    assert client.patch(f"/api/admin/users/{kim}", json={}, headers=csrf).json()["message"] == "바꿀 내용이 없습니다."
    assert client.patch(f"/api/admin/users/{kim}", json={"name": "x"}).json()["error"] == "csrf"

    assert client.patch(f"/api/admin/users/{root}", json={"name": "x"}, headers=csrf).status_code == 403
    assert client.patch(f"/api/admin/users/{root}", json={"role": "GUEST"}, headers=csrf).status_code == 403
    assert client.patch(f"/api/admin/users/{operator}", json={"name": "x"}, headers=csrf).status_code == 404
    assert client.patch(f"/api/admin/users/{kim}", json={"role": "SUPER_ADMIN"}, headers=csrf).status_code == 403
    mine = client.patch(f"/api/admin/users/{admin}", json={"name": "사업단 담당자", "role": "ADMIN"}, headers=csrf)
    assert mine.status_code == 200 and mine.json()["item"]["name"] == "사업단 담당자"  # 자기 정보는 고칠 수 있다
    assert client.patch(f"/api/admin/users/{admin}", json={"role": "PROFESSOR"}, headers=csrf).status_code == 403

    csrf = github_login(client, prof)  # 교수는 보기만
    assert not any(i["profile_editable"] or i["role_options"] for i in client.get("/api/admin/users").json()["items"])
    assert client.patch(f"/api/admin/users/{kim}", json={"name": "x"}, headers=csrf).status_code == 403
    with db() as conn:
        assert conn.execute("SELECT name, student_id, role FROM users WHERE id = %s", (kim,)).fetchone() == {
            "name": "김철수", "student_id": None, "role": "STUDENT"}


# ---------------------------------------------------------------------------- 운영자 ID 계정 사용 기한

def kst_midnight_after(day):
    after = day + timedelta(days=1)
    return datetime(after.year, after.month, after.day, tzinfo=operators.KST)


def test_operator_account_expiry(client, db):
    super_id = make_operator(db, "superadmin")
    _, csrf = full_login(client, db, "superadmin", "Temp-Password-1!")
    today = datetime.now(operators.KST).date()
    last_day = today + timedelta(days=10)
    created = client.post("/api/admin/operators", json={"username": "prof-lee", "name": "이교수", "role": "PROFESSOR",
                                                          "expires_on": last_day.isoformat()}, headers=csrf)
    assert created.status_code == 201
    item = created.json()["item"]
    uid = item["id"]
    assert datetime.fromisoformat(item["expires_at"]) == kst_midnight_after(last_day) and item["expired"] is False
    assert audit_rows(db)[-1] == (super_id, "OPERATOR_CREATED",
                                  f"operator:{uid} role:PROFESSOR expires:{last_day.isoformat()}")
    forever = client.post("/api/admin/operators", json={"username": "sw-office", "name": "사업단", "role": "ADMIN"},
                          headers=csrf).json()["item"]
    assert forever["expires_at"] is None and forever["expired"] is False
    assert audit_rows(db)[-1][2] == f"operator:{forever['id']} role:ADMIN expires:none"

    new = {"username": "x-temp", "name": "x", "role": "ADMIN"}
    for bad in (today - timedelta(days=1), today + timedelta(days=3 * 366 + 1)):
        response = client.post("/api/admin/operators", json={**new, "expires_on": bad.isoformat()}, headers=csrf)
        assert response.status_code == 400 and response.json() == {"error": "invalid_expiry",
                                                                   "message": "만료일은 오늘부터 3년 안으로 정하세요."}
    for bad in ("2026/12/01", "2026-02-30", 1793836800, f"{last_day.isoformat()}T00:00:00"):
        response = client.post("/api/admin/operators", json={**new, "expires_on": bad}, headers=csrf)
        assert response.status_code == 400 and response.json()["error"] == "invalid_request", bad
    assert "x-temp" not in [i["username"] for i in client.get("/api/admin/operators").json()["items"]]

    other = TestClient(api.app, follow_redirects=False)
    full_login(other, db, "prof-lee", created.json()["temp_password"])
    assert other.get("/api/me").status_code == 200
    with db() as conn:
        conn.execute("UPDATE operator_credentials SET expires_at = now() - interval '1 second' WHERE user_id = %s",
                     (uid,))
    assert other.get("/api/me").status_code == 401  # 기한이 지나면 쓰던 세션도 끝
    assert other.get("/auth/admin/state").json()["stage"] is None
    assert {i["id"]: i for i in client.get("/api/admin/operators").json()["items"]}[uid]["expired"] is True

    other.cookies.clear()
    generic = {"error": "invalid_credentials", "message": api.INVALID_LOGIN}
    right, wrong = login(other, "prof-lee", STRONG), login(other, "prof-lee", "Wrong-Password-1!")
    assert right.status_code == wrong.status_code == 401 and right.json() == wrong.json() == generic
    with db() as conn:
        counts = conn.execute("""SELECT failed_attempts, otp_failed_attempts, locked_until FROM operator_credentials
                                 WHERE user_id = %s""", (uid,)).fetchone()
    assert counts == {"failed_attempts": 0, "otp_failed_attempts": 0, "locked_until": None}  # 시도도 세지 않음

    later = today + timedelta(days=30)
    extended = client.patch(f"/api/admin/operators/{uid}", json={"expires_on": later.isoformat()}, headers=csrf)
    assert extended.status_code == 200
    assert datetime.fromisoformat(extended.json()["item"]["expires_at"]) == kst_midnight_after(later)
    assert extended.json()["item"]["expired"] is False
    assert audit_rows(db)[-1][2] == f"operator:{uid} role:- disabled:None expires:{later.isoformat()}"
    assert login(other, "prof-lee", STRONG).json()["stage"] == "OTP"  # 기한을 늘리면 다시 로그인할 수 있다

    past = client.patch(f"/api/admin/operators/{uid}", json={"expires_on": (today - timedelta(days=1)).isoformat()},
                        headers=csrf)
    assert past.status_code == 400 and past.json()["error"] == "invalid_expiry"
    renamed = client.patch(f"/api/admin/operators/{uid}", json={"name": "이교수님"}, headers=csrf).json()["item"]
    assert renamed["expires_at"] == extended.json()["item"]["expires_at"]  # 보내지 않으면 그대로
    assert "expires:" not in audit_rows(db)[-1][2]
    last = client.patch(f"/api/admin/operators/{uid}", json={"expires_on": today.isoformat()}, headers=csrf)
    assert last.json()["item"]["expired"] is False  # 오늘까지 쓸 수 있다
    cleared = client.patch(f"/api/admin/operators/{uid}", json={"expires_on": None}, headers=csrf).json()["item"]
    assert cleared["expires_at"] is None and cleared["expired"] is False
    assert audit_rows(db)[-1][2] == f"operator:{uid} role:- disabled:None expires:none"
    # 최고관리자 계정에는 기한을 둘 수 없다
    assert client.patch(f"/api/admin/operators/{super_id}", json={"expires_on": later.isoformat()},
                        headers=csrf).status_code == 403


# ---------------------------------------------------------------------------- 운영자 ID 계정 삭제

def test_super_admin_deletes_operator_account(client, db):
    super_id = make_operator(db, "superadmin")
    _, csrf = full_login(client, db, "superadmin", "Temp-Password-1!")
    created = client.post("/api/admin/operators", json={"username": "prof-lee", "name": "이교수", "role": "PROFESSOR"},
                          headers=csrf).json()
    uid = created["item"]["id"]
    other = TestClient(api.app, follow_redirects=False)
    full_login(other, db, "prof-lee", created["temp_password"])
    with db() as conn:
        own = conn.execute("SELECT count(*) AS n FROM audit_logs WHERE actor_user_id = %s", (uid,)).fetchone()["n"]
    assert own > 0  # 이 계정이 남긴 감사 기록 (로그인, 비밀번호 변경, OTP 등록)

    assert client.delete(f"/api/admin/operators/{uid}").json()["error"] == "csrf"
    deleted = client.delete(f"/api/admin/operators/{uid}", headers=csrf)
    assert deleted.status_code == 204 and deleted.content == b""
    assert other.get("/api/me").status_code == 401  # 쓰던 세션도 끝
    other.cookies.clear()
    assert login(other, "prof-lee", STRONG).json() == {"error": "invalid_credentials", "message": api.INVALID_LOGIN}
    with db() as conn:
        user = conn.execute("SELECT github_id, login, role, name FROM users WHERE id = %s", (uid,)).fetchone()
        left = conn.execute("""SELECT (SELECT count(*) FROM operator_credentials WHERE user_id = %(id)s) AS creds,
                                      (SELECT count(*) FROM operator_sessions WHERE user_id = %(id)s) AS sessions,
                                      (SELECT count(*) FROM audit_logs WHERE actor_user_id = %(id)s) AS logs""",
                            {"id": uid}).fetchone()
    assert user == {"github_id": None, "login": f"deleted:{uid}", "role": "GUEST", "name": None}
    assert left == {"creds": 0, "sessions": 0, "logs": own}  # 감사 기록은 그대로 이 행을 가리킨다
    assert [row for row in audit_rows(db) if row[1] == "OPERATOR_DELETED"] == [
        (super_id, "OPERATOR_DELETED", f"operator:{uid} username:prof-lee")]
    assert f"deleted:{uid}" in [row["actor_login"] for row in client.get("/api/admin/audit").json()["items"]]
    assert uid not in [i["id"] for i in client.get("/api/admin/operators").json()["items"]]
    assert uid not in [i["id"] for i in client.get("/api/admin/users").json()["items"]]

    # 지운 계정은 다시 고치거나 지울 수 없고, 자기 자신·최고관리자·GitHub 계정도 안 된다
    assert client.delete(f"/api/admin/operators/{uid}", headers=csrf).status_code == 404
    assert client.patch(f"/api/admin/operators/{uid}", json={"disabled": False}, headers=csrf).status_code == 404
    assert client.post(f"/api/admin/operators/{uid}/reset-password", headers=csrf).status_code == 404
    assert client.patch(f"/api/admin/users/{uid}", json={"name": "x"}, headers=csrf).status_code == 404
    other_super = make_operator(db, "rootadmin")
    github = github_user(db, 30010, "kim-student", "STUDENT", "김학생", "20260001", "컴퓨터공학과")
    assert client.delete(f"/api/admin/operators/{super_id}", headers=csrf).status_code == 403
    assert client.delete(f"/api/admin/operators/{other_super}", headers=csrf).status_code == 403
    assert client.delete(f"/api/admin/operators/{github}", headers=csrf).status_code == 404

    # 같은 ID로 새 계정을 만들 수 있다
    again = client.post("/api/admin/operators", json={"username": "prof-lee", "name": "이교수", "role": "PROFESSOR"},
                        headers=csrf)
    assert again.status_code == 201 and again.json()["item"]["id"] != uid

    # 관리자(최고관리자 아님)는 지울 수 없다
    office = client.post("/api/admin/operators", json={"username": "sw-office", "name": "사업단", "role": "ADMIN"},
                         headers=csrf).json()
    _, office_csrf = full_login(other, db, "sw-office", office["temp_password"])
    assert other.delete(f"/api/admin/operators/{again.json()['item']['id']}", headers=office_csrf).status_code == 403


def test_unregistered_accounts_are_not_editable(client, db):
    admin = github_user(db, 30101, "office-admin2", "ADMIN", "사업단", None, "SW중심대학사업단")
    with db() as conn:  # GitHub로 로그인만 하고 가입은 안 한 계정
        newcomer = conn.execute("INSERT INTO users (github_id, login) VALUES (30102, 'new-comer') RETURNING id"
                                ).fetchone()["id"]
    csrf = github_login(client, admin)
    listed = {item["id"]: item for item in client.get("/api/admin/users").json()["items"]}
    assert listed[newcomer]["profile_editable"] is False and listed[newcomer]["role_options"] == list(api.GITHUB_ROLES)
    response = client.patch(f"/api/admin/users/{newcomer}", json={"name": "새사람", "department": "컴퓨터공학과"},
                            headers=csrf)
    assert response.status_code == 403  # 본인이 가입할 때 학생/일반을 고르고 동의해야 한다
    with db() as conn:
        row = conn.execute("SELECT name, department FROM users WHERE id = %s", (newcomer,)).fetchone()
    assert row == {"name": None, "department": None}


def test_expired_sessions_stay_dead_after_the_expiry_is_extended(client, db):
    make_operator(db, "superadmin")
    _, csrf = full_login(client, db, "superadmin", "Temp-Password-1!")
    sessions = {}
    for username in ("prof-kim", "prof-park"):
        created = client.post("/api/admin/operators", json={"username": username, "name": username,
                                                             "role": "PROFESSOR"}, headers=csrf).json()
        other = TestClient(api.app, follow_redirects=False)
        full_login(other, db, username, created["temp_password"])
        sessions[username] = (created["item"]["id"], other)

    def count(uid):
        with db() as conn:
            return conn.execute("SELECT count(*) AS n FROM operator_sessions WHERE user_id = %s", (uid,)).fetchone()["n"]

    kim, kim_client = sessions["prof-kim"]
    with db() as conn:
        conn.execute("""UPDATE operator_credentials SET expires_at = now() - interval '1 second' WHERE user_id = %s""",
                     (kim,))
        conn.execute("UPDATE operator_sessions SET last_seen_at = now() - interval '10 minutes' WHERE user_id = %s",
                     (kim,))
    assert kim_client.get("/api/me").status_code == 401
    with db() as conn:
        stale = conn.execute("""SELECT last_seen_at < now() - interval '5 minutes' AS stale FROM operator_sessions
                                WHERE user_id = %s""", (kim,)).fetchone()["stale"]
    assert stale  # 만료된 동안의 요청은 무활동 시각을 늘리지 않는다
    later = (datetime.now(operators.KST).date() + timedelta(days=30)).isoformat()
    assert client.patch(f"/api/admin/operators/{kim}", json={"expires_on": later}, headers=csrf).status_code == 200
    assert kim_client.get("/api/me").status_code == 401 and count(kim) == 0  # 기한을 늘려도 옛 세션은 그대로 끝

    park, park_client = sessions["prof-park"]
    with db() as conn:
        conn.execute("UPDATE operator_credentials SET expires_at = now() - interval '1 second' WHERE user_id = %s",
                     (park,))
    assert park_client.post("/auth/logout").status_code == 204
    assert count(park) == 0  # 만료된 계정의 세션도 로그아웃하면 서버에서 지운다


def test_admin_stats_count_reviews_and_show_their_pull_request(client, db):
    admin = github_user(db, 30201, "stats-admin", "ADMIN", "사업단", None, "SW중심대학사업단")
    with db() as conn:
        conn.execute("""INSERT INTO installations (installation_id, account_login, account_id, account_type,
                                                   repo_selection, status, installed_at)
                        VALUES (91, 'team', 92, 'Organization', 'selected', 'ACTIVE', now())""")
        conn.execute("""INSERT INTO repos (repo_id, installation_id, full_name, is_private, status)
                        VALUES (93, 91, 'team/app', false, 'LINKED')""")
        conn.execute("""INSERT INTO activities (repo_id, kind, ref, actor_login, title, state, occurred_at, merged_at,
                                                parent_ref)
                        VALUES (93, 'PR', '7', 'kim', '로그인', 'merged', now() - interval '2 hours',
                                now() - interval '1 hour', NULL),
                               (93, 'REVIEW', '501', 'lee', NULL, 'approved', now(), NULL, '7')""")
    github_login(client, admin)
    detail = client.get("/api/admin/repos/93").json()
    assert (detail["prs"], detail["prs_merged"], detail["reviews"]) == (1, 1, 1)
    assert {a["login"]: a["reviews"] for a in detail["by_actor"]} == {"lee": 1, "kim": 0}
    review = detail["recent"][0]
    assert (review["kind"], review["ref"], review["parent_ref"], review["title"], review["state"]) == (
        "REVIEW", "501", "7", None, "approved")
    assert detail["recent"][1]["merged_at"] is not None and detail["weekly"][-1]["reviews"] == 1
    assert client.get("/api/admin/overview").json()["totals"]["reviews"] == 1



def test_admin_requests_reconcile_once_and_sees_the_last_run(client, db):
    admin = github_user(db, 30301, "sync-admin", "ADMIN", "사업단", None, "SW중심대학사업단")
    prof = github_user(db, 30302, "sync-prof", "PROFESSOR", "교수", None, "컴퓨터공학과")
    headers = github_login(client, prof)
    assert client.post("/api/admin/reconcile", headers=headers).status_code == 403
    headers = github_login(client, admin)
    assert client.get("/api/admin/reconcile").json() == {"run": None}
    assert client.post("/api/admin/reconcile").status_code == 403          # CSRF 없음
    first = client.post("/api/admin/reconcile", headers=headers)
    assert first.status_code == 202 and first.json()["run"]["status"] == "PENDING"
    again = client.post("/api/admin/reconcile", headers=headers).json()["run"]
    assert again["id"] == first.json()["run"]["id"]                       # 열린 실행은 하나
    with db() as conn:
        assert conn.execute("SELECT count(*) AS n FROM reconcile_runs").fetchone()["n"] == 1
        conn.execute("""UPDATE reconcile_runs SET status = 'DONE', started_at = now(), finished_at = now(),
                        repos = 2, items = 6, added = 3, failed_repos = 0""")
    run = client.get("/api/admin/reconcile").json()["run"]
    assert (run["trigger"], run["status"], run["added"], run["failed_repos"]) == ("MANUAL", "DONE", 3, 0)
    assert [a for a in audit_rows(db) if a[1] == "RECONCILE_REQUESTED"] == [
        (admin, "RECONCILE_REQUESTED", f"reconcile:{run['id']}")]
    assert client.post("/api/admin/reconcile", headers=headers).json()["run"]["id"] != run["id"]
