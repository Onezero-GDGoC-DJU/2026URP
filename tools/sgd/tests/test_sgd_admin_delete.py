"""sgd admin delete: 실제 PostgreSQL에서 확인한다 (WORKER_TEST_DB_DSN, 테스트마다 새 schema)."""

import os
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))
from sgd import admin  # noqa: E402
from sgd.util import Abort  # noqa: E402

TARGET = SimpleNamespace(name="local")


@pytest.fixture
def db(monkeypatch):
    dsn = os.environ.get("WORKER_TEST_DB_DSN")
    if not dsn:
        pytest.skip("Set WORKER_TEST_DB_DSN to run real PostgreSQL tests")
    psycopg = pytest.importorskip("psycopg")  # 모듈 맨 위에서 하면 unittest discover(ci.yml)가 import 오류로 본다
    from psycopg import sql

    from backend.worker.db import migrate

    schema = "sgd_test_" + uuid.uuid4().hex
    root = psycopg.connect(dsn, autocommit=True)
    root.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

    def connect():
        conn = psycopg.connect(dsn, autocommit=True)
        conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        return conn

    def rows(_target, text):  # check.Db.rows와 같은 모양 (NULL은 '')
        with connect() as conn:
            return [tuple("" if v is None else str(v) for v in r) for r in conn.execute(text).fetchall()]

    monkeypatch.setattr(admin, "_rows", rows)
    try:
        with connect() as conn:
            migrate(conn)
        yield connect
    finally:
        root.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
        root.close()


def add_user(connect, login, role, github_id):
    with connect() as conn:
        return conn.execute("INSERT INTO users (github_id, login, role, name) VALUES (%s, %s, %s, %s) RETURNING id",
                            (github_id, login, role, login)).fetchone()[0]


def one(connect, text, params=()):
    with connect() as conn:
        return conn.execute(text, params).fetchone()[0]


def test_delete_removes_the_account_and_keeps_audit_logs_without_actor(db):
    me = add_user(db, "LiU-SKY", "ADMIN", 1001)
    other = add_user(db, "other-admin", "ADMIN", 1002)
    student = add_user(db, "student", "STUDENT", 1003)
    with db() as conn:
        conn.execute("INSERT INTO user_repos (user_id, repo_id) VALUES (%s, 100), (%s, 101), (%s, 100)", (me, me, student))
        conn.execute("""INSERT INTO audit_logs (actor_user_id, action, target)
                        VALUES (%s, 'PROGRAM_CREATED', 'program:1'), (%s, 'REPO_PROGRAM_SET', 'repo:100'),
                               (%s, 'PROGRAM_CREATED', 'program:2')""", (me, me, other))

    admin.delete(TARGET, "liu-sky", auto_yes=True)  # GitHub 로그인은 대소문자를 가리지 않는다

    with db() as conn:
        assert sorted(r[0] for r in conn.execute("SELECT login FROM users")) == ["other-admin", "student"]
        assert conn.execute("SELECT user_id, repo_id FROM user_repos").fetchall() == [(student, 100)]
        logs = conn.execute("SELECT actor_user_id, action, target FROM audit_logs ORDER BY id").fetchall()
    assert logs == [(None, "PROGRAM_CREATED", "program:1"), (None, "REPO_PROGRAM_SET", "repo:100"),
                    (other, "PROGRAM_CREATED", "program:2"), (None, "USER_DELETED_BY_SGD", f"user:{me}")]


def test_the_last_admin_is_not_deleted_until_a_super_admin_exists(db):
    me = add_user(db, "LiU-SKY", "ADMIN", 1001)
    add_user(db, "prof", "PROFESSOR", 1002)  # 교수는 직위를 바꿀 수 없으니 관리자로 치지 않는다
    with pytest.raises(Abort):
        admin.delete(TARGET, "LiU-SKY", auto_yes=True)
    assert one(db, "SELECT count(*) FROM users WHERE id = %s", (me,)) == 1

    add_user(db, "root", "SUPER_ADMIN", None)  # sgd admin bootstrap으로 만든 운영자 ID 계정
    admin.delete(TARGET, "LiU-SKY", auto_yes=True)
    assert one(db, "SELECT count(*) FROM users WHERE id = %s", (me,)) == 0


def test_operator_id_accounts_and_unknown_logins_are_refused(db):
    add_user(db, "root", "SUPER_ADMIN", None)
    with pytest.raises(Abort):
        admin.delete(TARGET, "root", auto_yes=True)  # 운영자 ID 계정은 GitHub 계정이 아니다
    with pytest.raises(Abort):
        admin.delete(TARGET, "nobody", auto_yes=True)
    with pytest.raises(Abort):
        admin.delete(TARGET, "x' OR '1'='1", auto_yes=True)  # 로그인 형식이 아니면 SQL 전에 막힌다
    assert one(db, "SELECT count(*) FROM users") == 1


def test_a_wrong_confirmation_cancels(db, monkeypatch):
    add_user(db, "root", "SUPER_ADMIN", None)
    me = add_user(db, "LiU-SKY", "ADMIN", 1001)
    monkeypatch.setattr(admin, "ask", lambda prompt, default=None: "someone-else")
    with pytest.raises(Abort):
        admin.delete(TARGET, "LiU-SKY")
    monkeypatch.setattr(admin, "ask", lambda prompt, default=None: "LiU-SKY")
    admin.delete(TARGET, "LiU-SKY")
    assert one(db, "SELECT count(*) FROM users WHERE id = %s", (me,)) == 0
