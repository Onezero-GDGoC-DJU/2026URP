"""관리자 지정 (users.role). 로그인 전에도 지정할 수 있도록 GitHub 공개 API로 숫자 ID를 찾아 넣는다.

  sgd admin add <github-login> [--professor]   ADMIN(또는 PROFESSOR)으로 지정
  sgd admin remove <github-login>              학생(학번 있음) 또는 일반으로 되돌림 (GitHub 계정만)
  sgd admin list                               관리자/교수 목록
  sgd admin bootstrap <id>                     첫 최고관리자 ID 계정 (임시 비밀번호를 한 번만 보여 줌)
  sgd admin reset <id>                         운영자 ID 계정 비상 복구 (새 임시 비밀번호, OTP·잠금 초기화)

aws 대상은 EC2를 거쳐 RDS에 실행한다 (check.Db). SQL에 넣는 값은 검증한 로그인과 숫자 ID뿐이다.
"""

import json
import re
import sys

from . import config
from .check import Db
from .util import Abort, http, info, ok, title, warn

LOGIN_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")


def _login(value):
    if not LOGIN_RE.fullmatch(value or ""):
        raise Abort(f"GitHub 로그인 형식이 아님: {value!r}")
    return value


def github_account(login):
    status, _, body = http("GET", f"https://api.github.com/users/{_login(login)}",
                           headers={"Accept": "application/vnd.github+json", "User-Agent": "sgd"})
    if status == 404:
        raise Abort(f"GitHub 계정 없음: {login}")
    if status != 200:
        raise Abort(f"GitHub 조회 실패 (HTTP {status})")
    data = json.loads(body)
    if type(data.get("id")) is not int or data.get("type") != "User":
        raise Abort(f"사용자 계정이 아님: {login}")
    return data["id"], _login(data["login"])


def _rows(target, sql):
    try:
        return Db(target).rows(sql)
    except Abort:
        raise
    except Exception as e:  # 로컬 psycopg 오류 (aws는 Abort로 온다)
        if "users" in str(e) and "does not exist" in str(e):
            raise Abort("users 테이블 없음 → worker를 V2 마이그레이션이 든 버전으로 올린다 (local: 'sgd up')")
        raise


def _show(rows):
    for row in rows:
        info(" | ".join(row))


def add(target, login, role="ADMIN"):
    title(f"{role} 지정 ({target.name})")
    github_id, login = github_account(login)
    rows = _rows(target,
        f"INSERT INTO users(github_id, login, role) VALUES ({int(github_id)}, '{login}', '{role}') "
        f"ON CONFLICT (github_id) DO UPDATE SET role = EXCLUDED.role, login = EXCLUDED.login "
        f"RETURNING id, login, role")
    _show(rows)
    ok(f"{login} → {role}. 이 계정으로 GitHub 로그인하면 관리자 화면이 열린다")


def remove(target, login):
    title(f"관리자 해제 ({target.name})")
    rows = _rows(target,
        f"UPDATE users SET role = CASE WHEN student_id IS NOT NULL THEN 'STUDENT' ELSE 'GUEST' END "
        f"WHERE lower(login) = lower('{_login(login)}') AND github_id IS NOT NULL "
        f"AND role <> 'SUPER_ADMIN' RETURNING id, login, role")
    if not rows:
        raise Abort(f"users에 없음: {login}")
    _show(rows)
    ok("해제됨")


def _operators():
    """비밀번호 해시·임시 비밀번호는 api와 같은 코드(backend/api/operators.py)로 만든다."""
    if str(config.REPO) not in sys.path:
        sys.path.insert(0, str(config.REPO))
    from backend.api import operators

    return operators


def _sql_text(value):
    # 해시는 base64와 '$'뿐이고 ID는 정규식으로 검증했지만, 그래도 따옴표는 막는다
    if "'" in value or "\\" in value:
        raise Abort("SQL에 넣을 수 없는 문자")
    return "'" + value + "'"


def bootstrap(target, username):
    """첫 최고관리자. 이미 최고관리자 ID 계정이 있으면 하지 않는다 ('sgd admin reset'을 쓴다)."""
    operators = _operators()
    title(f"최고관리자 ID 계정 만들기 ({target.name})")
    username = (username or "").strip().lower()
    if not operators.username_ok(username):
        raise Abort("ID는 영문 소문자로 시작하고 영문 소문자·숫자·. _ - 로 4~32자입니다.")
    existing = _rows(target, "SELECT c.username FROM operator_credentials c JOIN users u ON u.id = c.user_id "
                             "WHERE u.role = 'SUPER_ADMIN'")
    if existing:
        raise Abort(f"최고관리자가 이미 있습니다: {', '.join(r[0] for r in existing)} → 비밀번호를 잊었으면 'sgd admin reset <id>'")
    password = operators.temp_password()
    digest = operators.hash_password(password)
    rows = _rows(target, f"""
        WITH u AS (INSERT INTO users (github_id, login, role, name)
                   VALUES (NULL, {_sql_text(username)}, 'SUPER_ADMIN', {_sql_text(username)}) RETURNING id)
        INSERT INTO operator_credentials (user_id, username, password_hash, must_change_password, temp_password_expires_at)
        SELECT id, {_sql_text(username)}, {_sql_text(digest)}, true, now() + interval '72 hours' FROM u
        RETURNING user_id""")
    if not rows:
        raise Abort("만들지 못했습니다")
    _print_temp(username, password)


def reset(target, username):
    """비상 복구: 새 임시 비밀번호, OTP·잠금·세션 초기화 (최고관리자가 잠겼거나 OTP 기기를 잃었을 때)."""
    operators = _operators()
    title(f"운영자 ID 계정 초기화 ({target.name})")
    username = (username or "").strip().lower()
    if not operators.username_ok(username):
        raise Abort("ID 형식이 아닙니다")
    password = operators.temp_password()
    digest = operators.hash_password(password)
    rows = _rows(target, f"""
        WITH c AS (UPDATE operator_credentials SET password_hash = {_sql_text(digest)}, must_change_password = true,
                          temp_password_expires_at = now() + interval '72 hours', totp_secret = NULL,
                          totp_enabled_at = NULL, totp_last_step = NULL, failed_attempts = 0,
                          otp_failed_attempts = 0, locked_until = NULL
                   WHERE username = {_sql_text(username)} RETURNING user_id, disabled_at IS NOT NULL AS disabled),
             s AS (DELETE FROM operator_sessions WHERE user_id IN (SELECT user_id FROM c) RETURNING user_id),
             a AS (INSERT INTO audit_logs (actor_user_id, action, target)
                   SELECT NULL, 'OPERATOR_RESET_BY_SGD', 'operator:' || user_id FROM c RETURNING id)
        SELECT user_id, disabled FROM c""")
    if not rows:
        raise Abort(f"운영자 ID 계정 없음: {username}")
    if rows[0][1] in ("t", "True", True):
        warn("이 계정은 비활성 상태입니다. 다시 쓰게 하려면 최고관리자가 '운영자 계정'에서 활성화하세요")
    _print_temp(username, password)


def _print_temp(username, password):
    ok(f"ID: {username}")
    warn(f"임시 비밀번호: {password}")
    info("이 화면에서 한 번만 보입니다. 72시간 안에 운영자 로그인 화면에서 로그인하면")
    info("새 비밀번호로 바꾸고 OTP(Google Authenticator 등)를 등록해야 합니다. 임시 비밀번호는 메신저에 붙이지 마세요.")


def list_admins(target):
    title(f"관리자 목록 ({target.name})")
    rows = _rows(target, "SELECT id, login, role FROM users WHERE role IN ('ADMIN', 'PROFESSOR') ORDER BY id")
    if not rows:
        info("없음 → 'sgd admin add <github-login>'")
    _show(rows)
