"""관리자 지정 (users.role). 로그인 전에도 지정할 수 있도록 GitHub 공개 API로 숫자 ID를 찾아 넣는다.

  sgd admin add <github-login> [--professor]   ADMIN(또는 PROFESSOR)으로 지정
  sgd admin remove <github-login>              학생(학번 있음) 또는 일반으로 되돌림 (GitHub 계정만)
  sgd admin delete <github-login> [--yes]      GitHub 계정의 가입 정보 삭제 (직위·이름·학번·학과·내 저장소 지정)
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
from .util import Abort, ask, http, info, ok, title, warn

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


def delete(target, login, auto_yes=False):
    """GitHub 계정의 users 행을 지운다 (직위, 회원가입 정보, 내 저장소 지정).
    저장소·활동·프로그램 지정과 App 설치는 그대로다. 감사 기록은 지우지 않고 작업자만 비운다 (화면에는 '-')."""
    title(f"GitHub 계정 삭제 ({target.name})")
    login = _login(login)
    found = _rows(target, f"""
        SELECT u.id, u.login, u.role,
               (SELECT count(*) FROM user_repos r WHERE r.user_id = u.id),
               (SELECT count(*) FROM audit_logs l WHERE l.actor_user_id = u.id),
               (SELECT count(*) FROM users o WHERE o.role IN ('SUPER_ADMIN', 'ADMIN') AND o.id <> u.id)
        FROM users u WHERE lower(u.login) = lower('{login}') AND u.github_id IS NOT NULL""")
    if not found:
        raise Abort(f"가입한 GitHub 계정 중에 없음: {login} (운영자 ID 계정은 최고관리자가 '운영자 계정'에서 비활성화·삭제)")
    if len(found) > 1:
        raise Abort(f"같은 로그인의 계정이 여러 개입니다 (id {', '.join(r[0] for r in found)})")
    user_id, name, role, repos, logs, admins = found[0]
    if role == "SUPER_ADMIN":
        raise Abort("최고관리자 계정은 지울 수 없습니다")
    if role == "ADMIN" and int(admins) == 0:
        raise Abort("이 계정을 지우면 관리자가 한 명도 남지 않습니다. 먼저 'sgd admin bootstrap <id>'로 "
                    "최고관리자 ID 계정을 만들고 로그인되는지 확인한 뒤 지우세요")
    info(f"id {user_id} | {name} | {role} | 내 저장소 지정 {repos}개 | 이 계정이 남긴 감사 기록 {logs}건")
    warn("직위, 회원가입 정보(이름·학번·학과), 내 저장소 지정을 지웁니다. 되돌릴 수 없습니다.")
    info("저장소·활동 기록·프로그램 지정과 GitHub App 설치는 그대로입니다. 감사 기록은 남기고 작업자만 비웁니다.")
    info("이 GitHub 계정으로 다시 로그인하면 새 계정으로 처음부터 가입합니다.")
    if not auto_yes and ask(f"삭제하려면 로그인 '{name}'을(를) 그대로 입력").lower() != name.lower():
        raise Abort("취소 (로그인이 다름)")
    uid = int(user_id)
    rows = _rows(target, f"""
        WITH t AS (SELECT id FROM users
                   WHERE id = {uid} AND github_id IS NOT NULL AND role <> 'SUPER_ADMIN'
                     AND (role <> 'ADMIN' OR EXISTS (SELECT 1 FROM users o
                                                     WHERE o.role IN ('SUPER_ADMIN', 'ADMIN') AND o.id <> {uid}))),
             a AS (UPDATE audit_logs SET actor_user_id = NULL WHERE actor_user_id IN (SELECT id FROM t) RETURNING id),
             d AS (DELETE FROM users WHERE id IN (SELECT id FROM t) RETURNING id, login),
             l AS (INSERT INTO audit_logs (actor_user_id, action, target)
                   SELECT NULL, 'USER_DELETED_BY_SGD', 'user:' || id FROM d RETURNING id)
        SELECT d.id, d.login, (SELECT count(*) FROM a) FROM d""")
    if not rows:
        raise Abort("지우지 못했습니다 (그 사이 직위나 관리자 수가 바뀜). 'sgd admin list'로 확인하고 다시 실행하세요")
    ok(f"{name} 삭제됨 (감사 기록 {rows[0][2]}건은 작업자 '-'로 남김)")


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
                   WHERE username = {_sql_text(username)}
                   RETURNING user_id, disabled_at IS NOT NULL AS disabled,
                             (expires_at IS NOT NULL AND expires_at <= now()) AS expired),
             s AS (DELETE FROM operator_sessions WHERE user_id IN (SELECT user_id FROM c) RETURNING user_id),
             a AS (INSERT INTO audit_logs (actor_user_id, action, target)
                   SELECT NULL, 'OPERATOR_RESET_BY_SGD', 'operator:' || user_id FROM c RETURNING id)
        SELECT user_id, disabled, expired FROM c""")
    if not rows:
        raise Abort(f"운영자 ID 계정 없음: {username}")
    if rows[0][1] in ("t", "True", True):
        warn("이 계정은 비활성 상태입니다. 다시 쓰게 하려면 최고관리자가 '운영자 계정'에서 활성화하세요")
    if rows[0][2] in ("t", "True", True):
        warn("이 계정은 사용 기한이 지났습니다. 다시 쓰게 하려면 최고관리자가 '운영자 계정'에서 만료일을 늘리거나 없애세요")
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
