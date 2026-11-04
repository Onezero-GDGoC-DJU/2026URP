"""웹 API (명세 8장, docs/contracts/openapi.yaml).

M1: health, version, installations. P0 일부: GitHub 로그인, /api/me, 로그아웃, 관리자 현황/저장소 통계.
설정은 환경변수로만 받는다 (docs/contracts/runtime.md). AWS 자격증명과 App 키는 쓰지 않는다.
"""

import hmac
import json
import logging
import os
import secrets
import sys
import time

from typing import Annotated

import psycopg
from fastapi import FastAPI, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from psycopg.rows import dict_row
from pydantic import BaseModel, Field, StringConstraints
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import auth

INSTALLATION_STATUSES = ("ACTIVE", "SUSPENDED", "REMOVED")
REPO_STATUSES = ("LINKED", "UNLINKED")
STATS_ROLES = ("ADMIN", "PROFESSOR")
MAX_ID = 2**63 - 1  # bigint. 더 큰 값은 DB에 보내지 않고 400 (invalid_request)
Id = Annotated[int, Field(ge=1, le=MAX_ID)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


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


class DbNotReady(Exception):
    pass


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


def query(sql, params=None, one=False):
    try:
        with connect() as conn:
            cur = conn.execute(sql, params)
            return cur.fetchone() if one else cur.fetchall()
    except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn) as exc:
        raise DbNotReady("db_not_ready") from exc
    except psycopg.OperationalError as exc:
        log.warning("db unavailable", extra={"fields": {"error": type(exc).__name__}})
        raise DbNotReady("db_unavailable") from exc


def error(status, code, message=""):
    body = {"error": code}
    if message:
        body["message"] = message
    return JSONResponse(body, status_code=status)


def iso(value):
    return value.isoformat() if value is not None else None


def isoformat_row(row):
    return {k: (iso(v) if hasattr(v, "isoformat") else v) for k, v in row.items()}


# ---------------------------------------------------------------------------- 인증

def bearer_status(request):
    """M1 임시 관리자 토큰 (openapi adminToken). None: 헤더 없음, True: 맞음, False: 틀림."""
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    expected = os.environ.get("ADMIN_TOKEN", "")
    return bool(expected) and hmac.compare_digest(token.strip().encode(), expected.encode())


def current_session(request):
    return auth.unsign("session", request.cookies.get(auth.SESSION_COOKIE, ""))


def current_user(request):
    session = current_session(request)
    if not session:
        return None, None
    user = query("""SELECT id, github_id, login, role, consented_at, name, student_id, department
                    FROM users WHERE id = %s""", (session["uid"],), one=True)
    return (user, session) if user else (None, None)


def require_stats_reader(request):
    """관리자 화면: ADMIN/PROFESSOR 세션 또는 M1 관리자 토큰. 통과하면 None, 아니면 오류 응답."""
    token = bearer_status(request)
    if token is True:
        return None
    if token is False:
        return error(403, "forbidden", "관리자 토큰이 올바르지 않습니다.")
    user, _ = current_user(request)
    if user is None:
        return error(401, "unauthorized", "로그인이 필요합니다.")
    if user["role"] not in STATS_ROLES:
        return error(403, "forbidden", "관리자만 볼 수 있습니다.")
    return None


def require_admin_writer(request):
    """관리 화면 쓰기: ADMIN 세션 + CSRF 헤더 (관리자 토큰으로는 쓰지 않는다). (user, 오류 응답 또는 None)."""
    user, session = current_user(request)
    if user is None:
        return None, error(401, "unauthorized", "로그인이 필요합니다.")
    if user["role"] != "ADMIN":
        return None, error(403, "forbidden", "관리자만 할 수 있습니다.")
    if not hmac.compare_digest(request.headers.get("x-csrf-token", ""), auth.csrf_token(session)):
        return None, error(403, "csrf", "CSRF 토큰이 올바르지 않습니다.")
    return user, None


def profile_missing(user):
    """참여자(STUDENT)는 이름·학번·학과를 넣어야 가입이 끝난다."""
    return user["role"] == "STUDENT" and not (user.get("name") and user.get("student_id") and user.get("department"))


def require_participant(request, need_csrf=False):
    """내 저장소 API: 로그인 + (쓰기면 CSRF) + 학생은 가입 정보와 동의까지. (user, 오류 응답 또는 None)"""
    user, session = current_user(request)
    if user is None:
        return None, error(401, "unauthorized", "로그인이 필요합니다.")
    if need_csrf and not check_csrf(request, session):
        return None, error(403, "csrf", "CSRF 토큰이 올바르지 않습니다.")
    if profile_missing(user):
        return None, error(403, "profile_required", "회원가입 정보(이름·학번·학과)를 먼저 입력해야 합니다.")
    if user["role"] == "STUDENT" and user["consented_at"] is None:
        return None, error(403, "consent_required", "수집·공개 범위 안내에 먼저 동의해야 합니다.")
    return user, None


def check_csrf(request, session):
    return hmac.compare_digest(request.headers.get("x-csrf-token", ""), auth.csrf_token(session))


def replace_user_repos(user_id, repo_ids):
    """로그인할 때 GitHub에서 받은 '이 사용자가 접근할 수 있는 저장소'로 바꾼다 (참여자 프로그램 지정 권한)."""
    try:
        with connect() as conn, conn.transaction():
            conn.execute("DELETE FROM user_repos WHERE user_id = %s", (user_id,))
            conn.execute("INSERT INTO user_repos (user_id, repo_id) SELECT %s, unnest(%s::bigint[])",
                         (user_id, list(repo_ids)))
    except psycopg.errors.UndefinedTable as exc:
        raise DbNotReady("db_not_ready") from exc
    except psycopg.OperationalError as exc:
        log.warning("db unavailable", extra={"fields": {"error": type(exc).__name__}})
        raise DbNotReady("db_unavailable") from exc


def audit(user, action, target):
    """관리 화면에서 바꾼 것을 남긴다 (audit_logs, 감사 기록 화면)."""
    query("INSERT INTO audit_logs (actor_user_id, action, target) VALUES (%s, %s, %s) RETURNING id",
          (user["id"], action, target), one=True)


def set_cookie(response, name, value, max_age, path="/"):
    response.set_cookie(name, value, max_age=max_age, path=path, httponly=True,
                        secure=auth.secure_cookies(), samesite="lax")


# ---------------------------------------------------------------------------- 앱

app = FastAPI(title="student-github-dashboard api", docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def access_log(request: Request, call_next):
    started = time.monotonic()
    response = await call_next(request)
    # 쿼리스트링(code, state)과 헤더(토큰, 쿠키)는 남기지 않는다.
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


@app.exception_handler(DbNotReady)
async def db_not_ready(request, exc):
    if str(exc) == "db_not_ready":
        return error(503, "db_not_ready", "DB 테이블이 아직 없습니다 (worker 마이그레이션 전).")
    return error(503, "db_unavailable", "DB에 연결할 수 없습니다.")


@app.get("/api/health")
def health():
    # DB가 끊겨도 프로세스가 살아 있으면 200 (runtime.md)
    return {"status": "ok"}


@app.get("/api/version")
def version():
    return {"version": os.environ.get("APP_VERSION", "unknown")}


# ---------------------------------------------------------------------------- 로그인

@app.get("/auth/github/login")
def github_login(next: str | None = Query(default=None)):
    client = auth.github_client()
    if client is None or auth.session_secret() is None:
        return error(503, "github_disabled", "GitHub 로그인이 아직 설정되지 않았습니다.")
    state = secrets.token_urlsafe(24)
    response = RedirectResponse(auth.authorize_url(client[0], state), status_code=302)
    set_cookie(response, auth.STATE_COOKIE,
               auth.sign("state", {"s": state, "next": auth.safe_next(next)}, auth.STATE_TTL),
               auth.STATE_TTL, path="/auth/github")
    return response


@app.get("/auth/github/callback")
def github_callback(request: Request, code: str | None = None, state: str | None = None,
                    error_code: str | None = Query(default=None, alias="error"),
                    setup_action: str | None = None, installation_id: str | None = None):
    saved = auth.unsign("state", request.cookies.get(auth.STATE_COOKIE, ""))
    if not state and (setup_action or installation_id):
        # App 설정 "Request user authorization (OAuth) during installation"이 켜져 있으면 GitHub이 설치 직후
        # Setup URL 대신 여기로 보낸다 (state 없음). 참가자는 로그인할 필요가 없으니 설치 완료 화면으로 보낸다.
        log.info("install redirect", extra={"fields": {"setup_action": auth.code_name(setup_action)}})
        response = RedirectResponse("/install/complete", status_code=302)
    elif error_code:  # 사용자가 취소(access_denied)했거나 App 설정이 틀림 (redirect_uri_mismatch 등)
        reason = auth.code_name(error_code)
        log.warning("github login error", extra={"fields": {"error": reason}})
        result = "cancelled" if reason == "access_denied" else "failed"
        # 로그인을 시작한 화면으로 돌려보낸다 (next는 서명된 쿠키에 safe_next로 넣은 같은 사이트 경로)
        response = RedirectResponse(auth.with_login_result(saved["next"] if saved else "/", result),
                                    status_code=302)
    elif not code or not state or not saved or not hmac.compare_digest(state, saved["s"]):
        return error(400, "invalid_state", "로그인 요청이 만료되었거나 올바르지 않습니다. 다시 로그인해 주세요.")
    elif auth.github_client() is None:
        return error(503, "github_disabled", "GitHub 로그인이 아직 설정되지 않았습니다.")
    else:
        profile = auth.github_user(code)  # 실패 원인(GitHub 오류 코드)은 auth가 로그에 남긴다
        if profile is None:
            response = RedirectResponse(auth.with_login_result(saved["next"], "failed"), status_code=302)
        else:
            user = query("""INSERT INTO users(github_id, login) VALUES (%s, %s)
                            ON CONFLICT (github_id) DO UPDATE SET login = EXCLUDED.login
                            RETURNING id, role""", (profile["github_id"], profile["login"]), one=True)
            if profile.get("repo_ids") is not None:
                replace_user_repos(user["id"], profile["repo_ids"])
            log.info("login", extra={"fields": {"user_id": user["id"], "role": user["role"],
                                                "repos": len(profile.get("repo_ids") or [])}})
            response = RedirectResponse(saved["next"], status_code=302)
            set_cookie(response, auth.SESSION_COOKIE, auth.new_session(user["id"]), auth.SESSION_TTL)
    response.delete_cookie(auth.STATE_COOKIE, path="/auth/github")
    return response


@app.post("/auth/logout")
def logout(request: Request):
    session = current_session(request)
    if session and not hmac.compare_digest(request.headers.get("x-csrf-token", ""), auth.csrf_token(session)):
        return error(403, "csrf", "CSRF 토큰이 올바르지 않습니다.")
    response = Response(status_code=204)
    response.delete_cookie(auth.SESSION_COOKIE, path="/")
    return response


@app.get("/api/me")
def me(request: Request):
    user, session = current_user(request)
    if user is None:
        return error(401, "unauthorized", "로그인이 필요합니다.")
    teams = query("""SELECT t.id, t.name, t.status, m.role AS my_role
                     FROM team_members m JOIN teams t ON t.id = m.team_id
                     WHERE m.user_id = %s ORDER BY t.id""", (user["id"],))
    return {
        "user": {"id": user["id"], "github_id": user["github_id"], "login": user["login"], "role": user["role"]},
        "teams": teams,
        "csrf_token": auth.csrf_token(session),
        # 동의 대상은 활동이 수집되는 참여자(STUDENT). 운영자는 막지 않는다.
        "consent_required": user["role"] == "STUDENT" and user["consented_at"] is None,
        # 참여자는 처음 로그인할 때 이름·학번·학과를 넣어야 가입이 끝난다 (본인 정보만 돌려준다)
        "profile": {"name": user["name"], "student_id": user["student_id"], "department": user["department"]},
        "profile_required": profile_missing(user),
    }


# ---------------------------------------------------------------------------- 설치 (M1)

@app.get("/api/installations")
def installations(request: Request, status: str | None = Query(default=None)):
    denied = require_stats_reader(request)
    if denied:
        return denied
    if status is not None and status not in INSTALLATION_STATUSES:
        return error(400, "invalid_status")
    rows = query("""SELECT installation_id, account_login, account_type, repo_selection, status,
                           installed_at, removed_at
                    FROM installations
                    WHERE %(status)s::text IS NULL OR status = %(status)s
                    ORDER BY installation_id""", {"status": status})
    repos = query("""SELECT repo_id, installation_id, full_name, is_private, status, project_id, last_synced_at
                     FROM repos WHERE installation_id = ANY(%s) ORDER BY repo_id""",
                  ([r["installation_id"] for r in rows],))
    by_installation = {}
    for repo in repos:
        by_installation.setdefault(repo["installation_id"], []).append(isoformat_row(repo))
    return {"items": [{**isoformat_row(row), "repos": by_installation.get(row["installation_id"], [])}
                      for row in rows]}


# ---------------------------------------------------------------------------- 관리자 통계

REPO_STATS_SQL = """
SELECT r.repo_id, r.full_name, r.is_private, r.status, r.installation_id, r.project_id,
       i.account_login, i.account_type, i.status AS installation_status, i.installed_at,
       t.id AS team_id, t.name AS team_name,
       r.program_id, CASE WHEN p.id IS NOT NULL THEN p.year || ' · ' || p.business || ' / ' || p.name END
           AS program_name,
       count(*) FILTER (WHERE a.kind = 'COMMIT') AS commits,
       count(*) FILTER (WHERE a.kind = 'COMMIT' AND a.occurred_at >= now() - interval '7 days') AS commits_7d,
       count(*) FILTER (WHERE a.kind = 'PR') AS prs,
       count(*) FILTER (WHERE a.kind = 'PR' AND a.state = 'open') AS prs_open,
       count(*) FILTER (WHERE a.kind = 'PR' AND a.state = 'merged') AS prs_merged,
       count(*) FILTER (WHERE a.kind = 'ISSUE') AS issues,
       count(*) FILTER (WHERE a.kind = 'ISSUE' AND a.state = 'open') AS issues_open,
       count(DISTINCT coalesce(a.actor_login, a.actor_github_id::text)) AS contributors,
       max(a.occurred_at) AS last_activity_at
FROM repos r
JOIN installations i ON i.installation_id = r.installation_id
LEFT JOIN teams t ON t.id = i.team_id
LEFT JOIN programs p ON p.id = r.program_id
LEFT JOIN activities a ON a.repo_id = r.repo_id
WHERE (%(status)s::text IS NULL OR r.status = %(status)s)
  AND (%(repo_id)s::bigint IS NULL OR r.repo_id = %(repo_id)s)
  AND (%(team_id)s::bigint IS NULL OR i.team_id = %(team_id)s)
  AND (%(program_id)s::bigint IS NULL OR r.program_id = %(program_id)s)
  AND (%(repo_ids)s::bigint[] IS NULL OR r.repo_id = ANY(%(repo_ids)s))
GROUP BY r.repo_id, i.installation_id, t.id, p.id
ORDER BY max(a.occurred_at) DESC NULLS LAST, r.full_name
"""


def repo_stats(status=None, repo_id=None, team_id=None, program_id=None, repo_ids=None):
    rows = query(REPO_STATS_SQL, {"status": status, "repo_id": repo_id, "team_id": team_id,
                                  "program_id": program_id, "repo_ids": repo_ids})
    return [isoformat_row(row) for row in rows]


@app.get("/api/admin/overview")
def admin_overview(request: Request):
    denied = require_stats_reader(request)
    if denied:
        return denied
    totals = query("""
        SELECT (SELECT count(*) FROM installations WHERE status = 'ACTIVE') AS installations,
               (SELECT count(*) FROM repos WHERE status = 'LINKED') AS repos,
               count(*) FILTER (WHERE kind = 'COMMIT') AS commits,
               count(*) FILTER (WHERE kind = 'PR') AS prs,
               count(*) FILTER (WHERE kind = 'PR' AND state = 'merged') AS prs_merged,
               count(*) FILTER (WHERE kind = 'ISSUE') AS issues,
               count(*) FILTER (WHERE kind = 'ISSUE' AND state = 'closed') AS issues_closed,
               count(DISTINCT coalesce(actor_login, actor_github_id::text)) AS contributors,
               max(occurred_at) AS last_activity_at
        FROM activities""", one=True)
    weekly = query("""
        SELECT date_trunc('week', occurred_at AT TIME ZONE 'Asia/Seoul')::date AS week_start,
               count(*) FILTER (WHERE kind = 'COMMIT') AS commits,
               count(*) FILTER (WHERE kind = 'PR') AS prs,
               count(*) FILTER (WHERE kind = 'ISSUE') AS issues,
               count(DISTINCT repo_id) AS active_repos
        FROM activities WHERE occurred_at >= now() - interval '12 weeks'
        GROUP BY 1 ORDER BY 1""")
    return {"totals": isoformat_row(totals), "weekly": [isoformat_row(w) for w in weekly]}


@app.get("/api/admin/repos")
def admin_repos(request: Request, status: str | None = Query(default=None),
                team_id: int | None = Query(default=None, ge=1, le=MAX_ID),
                program_id: int | None = Query(default=None, ge=1, le=MAX_ID)):
    denied = require_stats_reader(request)
    if denied:
        return denied
    if status is not None and status not in REPO_STATUSES:
        return error(400, "invalid_status")
    return {"items": repo_stats(status=status, team_id=team_id, program_id=program_id)}


class RepoPatch(BaseModel):
    program_id: Id | None


@app.patch("/api/admin/repos/{repo_id}")
def update_repo(request: Request, body: RepoPatch, repo_id: int = Path(ge=1, le=MAX_ID)):
    """저장소를 사업·프로그램에 지정한다 (program_id: null이면 해제). ADMIN만."""
    user, denied = require_admin_writer(request)
    if denied:
        return denied
    try:
        row = query("UPDATE repos SET program_id = %s WHERE repo_id = %s RETURNING repo_id, program_id",
                    (body.program_id, repo_id), one=True)
    except psycopg.errors.ForeignKeyViolation:
        return error(400, "unknown_program", "없는 프로그램입니다.")
    if row is None:
        return error(404, "not_found")
    audit(user, "REPO_PROGRAM_SET", f"repo:{repo_id} program:{body.program_id or '-'}")
    return row


# ---------------------------------------------------------------------------- 참여자: 동의, 내 저장소

@app.post("/api/me/consent")
def consent(request: Request):
    """수집·공개 범위 안내에 동의 (users.consented_at). 이미 동의했으면 그대로 204."""
    user, session = current_user(request)
    if user is None:
        return error(401, "unauthorized", "로그인이 필요합니다.")
    if not check_csrf(request, session):
        return error(403, "csrf", "CSRF 토큰이 올바르지 않습니다.")
    query("UPDATE users SET consented_at = now() WHERE id = %s AND consented_at IS NULL RETURNING id",
          (user["id"],), one=True)
    return Response(status_code=204)


class ProfileIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
    student_id: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[0-9]{6,12}$")]
    department: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
    consent: bool = False


@app.post("/api/me/profile")
def save_profile(request: Request, body: ProfileIn):
    """회원가입 정보 저장 (처음 가입 또는 수정). 학생은 동의도 함께 (consent: true)."""
    user, session = current_user(request)
    if user is None:
        return error(401, "unauthorized", "로그인이 필요합니다.")
    if not check_csrf(request, session):
        return error(403, "csrf", "CSRF 토큰이 올바르지 않습니다.")
    if user["role"] == "STUDENT" and user["consented_at"] is None and not body.consent:
        return error(400, "consent_required", "수집·공개 범위 안내에 동의해야 가입할 수 있습니다.")
    try:
        query("""UPDATE users SET name = %s, student_id = %s, department = %s,
                          registered_at = COALESCE(registered_at, now()),
                          consented_at = CASE WHEN %s THEN COALESCE(consented_at, now()) ELSE consented_at END
                   WHERE id = %s RETURNING id""",
              (body.name, body.student_id, body.department, body.consent, user["id"]), one=True)
    except psycopg.errors.UniqueViolation:
        return error(409, "duplicate_student_id", "이미 가입된 학번입니다. 학번을 확인하고, 맞다면 운영자에게 문의하세요.")
    audit(user, "PROFILE_SET", f"user:{user['id']}")  # 이름·학번은 감사 기록에도 쓰지 않는다
    return Response(status_code=204)


@app.get("/api/my/repos")
def my_repos(request: Request):
    """내가 GitHub에서 접근할 수 있고 App이 설치되어 수집 중인 저장소 (로그인할 때 확인한 목록)."""
    user, denied = require_participant(request)
    if denied:
        return denied
    access = query("SELECT repo_id, checked_at FROM user_repos WHERE user_id = %s", (user["id"],))
    ids = [row["repo_id"] for row in access]
    return {"items": repo_stats(status="LINKED", repo_ids=ids) if ids else [],
            "checked_at": iso(max((row["checked_at"] for row in access), default=None))}


@app.patch("/api/my/repos/{repo_id}")
def update_my_repo(request: Request, body: RepoPatch, repo_id: int = Path(ge=1, le=MAX_ID)):
    """내 저장소를 모집 중인 사업·프로그램에 지정하거나(null이면) 해제한다."""
    user, denied = require_participant(request, need_csrf=True)
    if denied:
        return denied
    if not query("SELECT 1 AS ok FROM user_repos WHERE user_id = %s AND repo_id = %s", (user["id"], repo_id), one=True):
        return error(404, "not_found")  # 내 저장소가 아니면 있는지도 알려 주지 않는다
    if body.program_id is not None:
        program = query("SELECT is_open FROM programs WHERE id = %s", (body.program_id,), one=True)
        if not program or not program["is_open"]:
            return error(400, "unknown_program", "모집 중인 프로그램이 아닙니다.")
    row = query("""UPDATE repos SET program_id = %s WHERE repo_id = %s AND status = 'LINKED'
                   RETURNING repo_id, program_id""", (body.program_id, repo_id), one=True)
    if row is None:
        return error(404, "not_found")
    audit(user, "REPO_PROGRAM_SET", f"repo:{repo_id} program:{body.program_id or '-'} by:owner")
    return row


# ---------------------------------------------------------------------------- 사업·프로그램

PROGRAM_SQL = """
SELECT p.id, p.year, p.business, p.name, p.is_open, p.created_at,
       (SELECT count(*) FROM repos r WHERE r.program_id = p.id) AS repos
FROM programs p"""


class ProgramIn(BaseModel):
    year: int = Field(ge=2000, le=2100)
    business: Text
    name: Text
    is_open: bool = True


class ProgramPatch(BaseModel):
    year: int | None = Field(default=None, ge=2000, le=2100)
    business: Text | None = None
    name: Text | None = None
    is_open: bool | None = None


def program_item(program_id):
    return isoformat_row(query(PROGRAM_SQL + " WHERE p.id = %s", (program_id,), one=True))


@app.get("/api/admin/programs")
def admin_programs(request: Request):
    """프로그램 목록 (통계 필터에도 쓰므로 ADMIN/PROFESSOR)."""
    denied = require_stats_reader(request)
    if denied:
        return denied
    rows = query(PROGRAM_SQL + " ORDER BY p.year DESC, p.business, p.name")
    return {"items": [isoformat_row(row) for row in rows]}


@app.post("/api/admin/programs", status_code=201)
def create_program(request: Request, body: ProgramIn):
    user, denied = require_admin_writer(request)
    if denied:
        return denied
    try:
        row = query("""INSERT INTO programs (year, business, name, is_open) VALUES (%s, %s, %s, %s)
                       RETURNING id""", (body.year, body.business, body.name, body.is_open), one=True)
    except psycopg.errors.UniqueViolation:
        return error(409, "duplicate", "같은 연도·사업명·프로그램명이 이미 있습니다.")
    audit(user, "PROGRAM_CREATE", f"program:{row['id']}")
    return JSONResponse({"item": program_item(row["id"])}, status_code=201)


@app.patch("/api/admin/programs/{program_id}")
def update_program(request: Request, body: ProgramPatch, program_id: int = Path(ge=1, le=MAX_ID)):
    user, denied = require_admin_writer(request)
    if denied:
        return denied
    fields = body.model_dump(exclude_none=True)
    if not fields:
        return error(400, "invalid_request")
    # 열 이름은 ProgramPatch의 고정된 필드에서만 온다 (사용자 입력이 SQL 이름이 되지 않음)
    sets = ", ".join(f"{name} = %({name})s" for name in fields)
    try:
        row = query(f"UPDATE programs SET {sets} WHERE id = %(id)s RETURNING id",
                    {**fields, "id": program_id}, one=True)
    except psycopg.errors.UniqueViolation:
        return error(409, "duplicate", "같은 연도·사업명·프로그램명이 이미 있습니다.")
    if row is None:
        return error(404, "not_found")
    audit(user, "PROGRAM_UPDATE", f"program:{program_id}")
    return {"item": program_item(program_id)}


@app.get("/api/programs")
def programs(request: Request):
    """모집 중인 프로그램 (로그인한 사용자, 학생 프로젝트 만들기용)."""
    user, _ = current_user(request)
    if user is None:
        return error(401, "unauthorized", "로그인이 필요합니다.")
    rows = query("""SELECT id, year, business, name, is_open FROM programs WHERE is_open
                    ORDER BY year DESC, business, name""")
    return {"items": rows}


@app.get("/api/admin/users")
def admin_users(request: Request):
    """가입한 사용자와 회원가입 정보 (개인정보: ADMIN·PROFESSOR만, 관리자 토큰으로는 못 봄)."""
    user, _ = current_user(request)
    if user is None:
        return error(401, "unauthorized", "로그인이 필요합니다.")
    if user["role"] not in STATS_ROLES:
        return error(403, "forbidden", "관리자만 볼 수 있습니다.")
    rows = query("""
        SELECT u.id, u.login, u.name, u.student_id, u.department, u.role, u.registered_at,
               (SELECT count(*) FROM user_repos ur JOIN repos r ON r.repo_id = ur.repo_id AND r.status = 'LINKED'
                WHERE ur.user_id = u.id) AS repos
        FROM users u
        ORDER BY u.registered_at DESC NULLS LAST, u.id""")
    return {"items": [isoformat_row(row) for row in rows]}


@app.get("/api/admin/audit")
def admin_audit(request: Request):
    """감사 기록 최근 200건 (ADMIN)."""
    user, _ = current_user(request)
    if user is None:
        return error(401, "unauthorized", "로그인이 필요합니다.")
    if user["role"] != "ADMIN":
        return error(403, "forbidden", "관리자만 볼 수 있습니다.")
    rows = query("""SELECT l.id, l.at AS created_at, u.login AS actor_login, l.action, l.target
                    FROM audit_logs l LEFT JOIN users u ON u.id = l.actor_user_id
                    ORDER BY l.at DESC, l.id DESC LIMIT 200""")
    return {"items": [isoformat_row(row) for row in rows]}


@app.get("/api/admin/repos/{repo_id}")
def admin_repo(request: Request, repo_id: int = Path(ge=1, le=MAX_ID)):
    denied = require_stats_reader(request)
    if denied:
        return denied
    rows = repo_stats(repo_id=repo_id)
    if not rows:
        return error(404, "not_found")
    weekly = query("""
        SELECT date_trunc('week', occurred_at AT TIME ZONE 'Asia/Seoul')::date AS week_start,
               count(*) FILTER (WHERE kind = 'COMMIT') AS commits,
               count(*) FILTER (WHERE kind = 'PR') AS prs,
               count(*) FILTER (WHERE kind = 'ISSUE') AS issues
        FROM activities WHERE repo_id = %s AND occurred_at >= now() - interval '12 weeks'
        GROUP BY 1 ORDER BY 1""", (repo_id,))
    by_actor = query("""
        SELECT coalesce(a.actor_login, '(GitHub 계정 미연결)') AS login, max(u.name) AS name,
               count(*) FILTER (WHERE a.kind = 'COMMIT') AS commits,
               count(*) FILTER (WHERE a.kind = 'PR') AS prs,
               count(*) FILTER (WHERE a.kind = 'ISSUE') AS issues,
               max(a.occurred_at) AS last_activity_at
        FROM activities a LEFT JOIN users u ON lower(u.login) = lower(a.actor_login)
        WHERE a.repo_id = %s
        GROUP BY 1 ORDER BY count(*) DESC, 1""", (repo_id,))
    recent = query("""
        SELECT kind, ref, actor_login, title, state, occurred_at, url
        FROM activities WHERE repo_id = %s ORDER BY occurred_at DESC, id DESC LIMIT 30""", (repo_id,))
    return {**rows[0], "weekly": [isoformat_row(w) for w in weekly],
            "by_actor": [isoformat_row(a) for a in by_actor], "recent": [isoformat_row(a) for a in recent]}
