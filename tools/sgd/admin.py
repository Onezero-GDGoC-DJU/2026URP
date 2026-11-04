"""관리자 지정 (users.role). 로그인 전에도 지정할 수 있도록 GitHub 공개 API로 숫자 ID를 찾아 넣는다.

  sgd admin add <github-login> [--professor]   ADMIN(또는 PROFESSOR)으로 지정
  sgd admin remove <github-login>              STUDENT로 되돌림
  sgd admin list                               관리자/교수 목록

aws 대상은 EC2를 거쳐 RDS에 실행한다 (check.Db). SQL에 넣는 값은 검증한 로그인과 숫자 ID뿐이다.
"""

import json
import re

from .check import Db
from .util import Abort, http, info, ok, title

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
        f"UPDATE users SET role = 'STUDENT' WHERE lower(login) = lower('{_login(login)}') RETURNING id, login, role")
    if not rows:
        raise Abort(f"users에 없음: {login}")
    _show(rows)
    ok("해제됨")


def list_admins(target):
    title(f"관리자 목록 ({target.name})")
    rows = _rows(target, "SELECT id, login, role FROM users WHERE role IN ('ADMIN', 'PROFESSOR') ORDER BY id")
    if not rows:
        info("없음 → 'sgd admin add <github-login>'")
    _show(rows)
