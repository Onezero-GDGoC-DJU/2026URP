"""웹 API (명세 8장, docs/contracts/openapi.yaml). M1: health, version, installations.

설정은 환경변수로만 받는다 (docs/contracts/runtime.md). AWS 자격증명과 App 키는 쓰지 않는다.
"""

import hmac
import json
import logging
import os
import sys
import time

import psycopg
from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row
from starlette.exceptions import HTTPException as StarletteHTTPException

INSTALLATION_STATUSES = ("ACTIVE", "SUSPENDED", "REMOVED")


class JsonFormatter(logging.Formatter):
    def format(self, record):
        entry = {"level": record.levelname.lower(), "msg": record.getMessage()}
        entry.update(getattr(record, "fields", {}))
        return json.dumps(entry, ensure_ascii=False)


log = logging.getLogger("api")
_handler = logging.StreamHandler(sys.stdout)
_handler.setFormatter(JsonFormatter())
log.addHandler(_handler)
log.setLevel(logging.INFO)
log.propagate = False


def db_params():
    return {
        "host": os.environ.get("DB_HOST", ""),
        "port": os.environ.get("DB_PORT", "5432"),
        "dbname": os.environ.get("DB_NAME", ""),
        "user": os.environ.get("DB_USER", ""),
        "password": os.environ.get("DB_PASSWORD", ""),
        "sslmode": os.environ.get("DB_SSLMODE", "prefer"),
    }


def connect():
    return psycopg.connect(**db_params(), autocommit=True, connect_timeout=5, row_factory=dict_row,
                           options="-c statement_timeout=10000")


def error(status, code, message=""):
    body = {"error": code}
    if message:
        body["message"] = message
    return JSONResponse(body, status_code=status)


def admin_token_error(request):
    """M1 임시 관리자 토큰 (openapi adminToken). 토큰이 없으면 401, 틀리면 403."""
    expected = os.environ.get("ADMIN_TOKEN", "")
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return error(401, "unauthorized", "관리자 토큰이 필요합니다.")
    if not expected or not hmac.compare_digest(token.strip().encode(), expected.encode()):
        return error(403, "forbidden", "관리자 토큰이 올바르지 않습니다.")
    return None


def iso(value):
    return value.isoformat() if value is not None else None


app = FastAPI(title="student-github-dashboard api", docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def access_log(request: Request, call_next):
    started = time.monotonic()
    response = await call_next(request)
    # 쿼리스트링과 헤더(토큰)는 남기지 않는다.
    log.info("request", extra={"fields": {
        "method": request.method, "path": request.url.path, "status": response.status_code,
        "ms": round((time.monotonic() - started) * 1000)}})
    return response


@app.exception_handler(StarletteHTTPException)
async def http_error(request, exc):
    codes = {404: "not_found", 405: "method_not_allowed"}
    return error(exc.status_code, codes.get(exc.status_code, "error"))


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    return error(400, "invalid_request")


@app.get("/api/health")
def health():
    # DB가 끊겨도 프로세스가 살아 있으면 200 (runtime.md)
    return {"status": "ok"}


@app.get("/api/version")
def version():
    return {"version": os.environ.get("APP_VERSION", "unknown")}


@app.get("/api/installations")
def installations(request: Request, status: str | None = Query(default=None)):
    denied = admin_token_error(request)
    if denied:
        return denied
    if status is not None and status not in INSTALLATION_STATUSES:
        return error(400, "invalid_status")
    try:
        with connect() as conn:
            rows = conn.execute(
                """SELECT installation_id, account_login, account_type, repo_selection, status,
                          installed_at, removed_at
                   FROM installations
                   WHERE %(status)s::text IS NULL OR status = %(status)s
                   ORDER BY installation_id""", {"status": status}).fetchall()
            repos = conn.execute(
                """SELECT repo_id, installation_id, full_name, is_private, status, project_id, last_synced_at
                   FROM repos WHERE installation_id = ANY(%s) ORDER BY repo_id""",
                ([r["installation_id"] for r in rows],)).fetchall()
    except psycopg.errors.UndefinedTable:
        return error(503, "db_not_ready", "DB 테이블이 아직 없습니다 (worker 마이그레이션 전).")
    except psycopg.OperationalError as exc:
        log.warning("db unavailable", extra={"fields": {"error": type(exc).__name__}})
        return error(503, "db_unavailable", "DB에 연결할 수 없습니다.")

    by_installation = {}
    for repo in repos:
        by_installation.setdefault(repo["installation_id"], []).append({
            **repo, "last_synced_at": iso(repo["last_synced_at"])})
    items = [{**row, "installed_at": iso(row["installed_at"]), "removed_at": iso(row["removed_at"]),
              "repos": by_installation.get(row["installation_id"], [])} for row in rows]
    return {"items": items}
