"""로컬 DB(postgres 컨테이너) 도구. RDS에는 쓰지 않는다.

  sgd db contract   docs/contracts/db-schema.sql로 테이블 생성 (B의 마이그레이션 전에 C가 API를 개발할 때)
  sgd db reset      public 스키마를 비운다 (마이그레이션을 처음부터 다시 적용할 때)
  sgd db psql       psql 접속
"""

from . import config, local
from .targets import local_target
from .util import Abort, confirm, ok, title, warn


def _connect():
    import psycopg

    try:
        return psycopg.connect(connect_timeout=3, autocommit=True, **local_target().db)
    except psycopg.OperationalError as e:
        raise Abort(f"로컬 DB 접속 실패 → 'sgd up' ({e})")


def _tables(conn):
    return sorted(t for (t,) in conn.execute(
        "select table_name from information_schema.tables where table_schema = 'public'"))


def contract():
    title("계약 스키마 적용 (docs/contracts/db-schema.sql → 로컬 DB)")
    with _connect() as conn:
        existing = _tables(conn)
        if existing:
            raise Abort(f"이미 테이블이 있음 {existing[:5]} → 비우려면 'sgd db reset'")
        conn.execute((config.CONTRACTS / "db-schema.sql").read_text(encoding="utf-8"))
        ok(f"테이블 {len(_tables(conn))}개 생성")
    warn("마이그레이션 도구(Flyway 등)를 쓰는 worker를 띄우기 전에는 'sgd db reset'으로 비우세요 (이력 테이블 충돌).")


def reset(auto_yes=False):
    title("로컬 DB 비우기 (public 스키마 삭제 후 재생성)")
    if not auto_yes and not confirm("로컬 DB의 모든 테이블과 데이터를 지울까요?"):
        raise Abort("취소")
    with _connect() as conn:
        conn.execute("drop schema public cascade")
        conn.execute("create schema public")
        conn.execute(f"grant all on schema public to {config.LOCAL_DB['user']}")
    ok("비움 → worker를 다시 띄우면 마이그레이션이 처음부터 적용된다 ('sgd up')")


def psql():
    local.compose("exec", "postgres", "psql", "-U", config.LOCAL_DB["user"], config.LOCAL_DB["dbname"], check=False)
