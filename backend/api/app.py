"""웹 API (명세 8장, docs/contracts/openapi.yaml).

M1: health, version, installations. P0 일부: GitHub 로그인, /api/me, 로그아웃, 관리자 현황/저장소 통계.
설정은 환경변수로만 받는다 (docs/contracts/runtime.md). AWS 자격증명과 App 키는 쓰지 않는다.
"""

import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import sys
import time

from datetime import date
from typing import Annotated, Literal

import psycopg
from fastapi import FastAPI, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from psycopg.rows import dict_row
from pydantic import BaseModel, BeforeValidator, Field, StringConstraints
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import auth, operators

INSTALLATION_STATUSES = ("ACTIVE", "SUSPENDED", "REMOVED")
REPO_STATUSES = ("LINKED", "UNLINKED")
# 직위: SUPER_ADMIN(최고관리자) > ADMIN(관리자, 사업단) > PROFESSOR(교수) > STUDENT(학생) > GUEST(일반)
ROLES = ("SUPER_ADMIN", "ADMIN", "PROFESSOR", "STUDENT", "GUEST")
STATS_ROLES = ("SUPER_ADMIN", "ADMIN", "PROFESSOR")  # 통계·참여자 보기, 프로그램 관리, 저장소-프로그램 지정
MANAGER_ROLES = ("SUPER_ADMIN", "ADMIN")             # 계정 직위 변경, 감사 기록
GITHUB_ROLES = ("ADMIN", "PROFESSOR", "STUDENT", "GUEST")  # GitHub 계정에 줄 수 있는 직위 (최고관리자는 ID 계정만)
OPERATOR_COOKIE = "admin_session"
CSRF_INVALID = "로그인 상태가 바뀌었습니다. 화면을 새로 고친 뒤 다시 시도해 주세요."
MAX_ID = 2**63 - 1  # bigint. 더 큰 값은 DB에 보내지 않고 400 (invalid_request)
Id = Annotated[int, Field(ge=1, le=MAX_ID)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Text50 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]  # 이름, 학과
StudentId = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[0-9]{6,12}$")]


def _date_text(value):
    # pydantic date는 숫자(타임스탬프)나 시각이 붙은 문자열도 받는다. "YYYY-MM-DD"만 받는다
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("expected YYYY-MM-DD")
    return value


IsoDate = Annotated[date, BeforeValidator(_date_text)]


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


def current_operator(request, stages=("ACTIVE",)):
    """운영자 ID 계정 세션 (쿠키 admin_session). 30분 무활동·8시간이 지나거나, 비활성·사용 기한이 지난 계정이면 없음.
    맞으면 마지막 활동 시각을 갱신한다. (user, session) — session["n"]은 CSRF 토큰 재료."""
    token = request.cookies.get(OPERATOR_COOKIE)
    if not token:
        return None, None
    digest = operators.token_hash(token)
    user = query("""
        WITH s AS (
            UPDATE operator_sessions ses SET last_seen_at = now()
            FROM operator_credentials cred
            WHERE ses.id_hash = %(h)s AND ses.stage = ANY(%(stages)s) AND ses.expires_at > now()
              AND ses.last_seen_at > now() - make_interval(secs => %(idle)s)
              AND cred.user_id = ses.user_id AND cred.disabled_at IS NULL
              AND (cred.expires_at IS NULL OR cred.expires_at > now())
            RETURNING ses.user_id, ses.stage)
        SELECT u.id, u.github_id, u.login, u.role, u.consented_at, u.name, u.student_id, u.department,
               s.stage, c.username
        FROM s JOIN users u ON u.id = s.user_id
        JOIN operator_credentials c ON c.user_id = u.id AND c.disabled_at IS NULL
                                   AND (c.expires_at IS NULL OR c.expires_at > now())""",
                 {"h": digest, "stages": list(stages), "idle": operators.IDLE_SECONDS}, one=True)
    if not user or (user["stage"] == "ACTIVE" and user["role"] not in STATS_ROLES):
        return None, None
    return user, {"n": digest, "kind": "operator"}


def current_user(request):
    user, session = current_operator(request)
    if user:
        return user, session
    session = current_session(request)
    if not session:
        return None, None
    # GitHub 세션은 GitHub 계정만 (운영자 ID 계정은 ID/PW + OTP로만)
    user = query("""SELECT id, github_id, login, role, consented_at, name, student_id, department
                    FROM users WHERE id = %s AND github_id IS NOT NULL""", (session["uid"],), one=True)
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


def require_role(request, roles, need_csrf=True):
    """관리 화면 쓰기: 세션 + 직위 + CSRF 헤더 (관리자 토큰으로는 쓰지 않는다). (user, 오류 응답 또는 None)."""
    user, session = current_user(request)
    if user is None:
        return None, error(401, "unauthorized", "로그인이 필요합니다.")
    if user["role"] not in roles:
        return None, error(403, "forbidden", "권한이 없습니다.")
    if need_csrf and not check_csrf(request, session):
        return None, error(403, "csrf", CSRF_INVALID)
    return user, None


def require_admin_writer(request):
    """통계 관리 쓰기 (프로그램, 저장소 지정): 최고관리자·관리자·교수."""
    return require_role(request, STATS_ROLES)


def is_github(user):
    return user.get("github_id") is not None


def profile_missing(user):
    """GitHub 계정 참여자는 가입 정보를 넣어야 가입이 끝난다 (학생: 이름·학번·학과, 일반: 이름·소속)."""
    if not is_github(user) or user["role"] not in ("STUDENT", "GUEST"):
        return False
    if user["role"] == "STUDENT":
        return not (user.get("name") and user.get("student_id") and user.get("department"))
    return not (user.get("name") and user.get("department"))


def consent_missing(user):
    return is_github(user) and user["role"] in ("STUDENT", "GUEST") and user["consented_at"] is None


def require_participant(request, need_csrf=False):
    """내 저장소 API: 로그인 + (쓰기면 CSRF) + 학생은 가입 정보와 동의까지. (user, 오류 응답 또는 None)"""
    user, session = current_user(request)
    if user is None:
        return None, error(401, "unauthorized", "로그인이 필요합니다.")
    if need_csrf and not check_csrf(request, session):
        return None, error(403, "csrf", CSRF_INVALID)
    if profile_missing(user):
        return None, error(403, "profile_required", "회원가입 정보를 먼저 입력해야 합니다.")
    if consent_missing(user):
        return None, error(403, "consent_required", "수집·공개 범위 안내에 먼저 동의해야 합니다.")
    if user["role"] == "GUEST":
        return None, error(403, "forbidden", "학생 계정만 쓸 수 있습니다. 학생이라면 운영자에게 직위 변경을 요청하세요.")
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
        return error(503, "db_not_ready", "서비스를 준비하고 있습니다. 잠시 후 다시 시도해 주세요.")
    return error(503, "db_unavailable", "일시적인 문제로 처리하지 못했습니다. 잠시 후 다시 시도해 주세요.")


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
        log.warning("github login disabled")
        return RedirectResponse(auth.with_login_result(auth.safe_next(next), "failed"), status_code=302)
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
        # 진행 중인 로그인의 state 쿠키는 지우지 않는다 (엉뚱한 콜백이 정상 로그인을 끊지 못하게)
        log.warning("github login state invalid")
        return RedirectResponse(auth.with_login_result(saved["next"] if saved else "/", "failed"), status_code=302)
    elif auth.github_client() is None:
        log.warning("github login disabled")
        return RedirectResponse(auth.with_login_result(saved["next"], "failed"), status_code=302)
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
    operator, op_session = current_operator(request, stages=("PASSWORD_CHANGE", "OTP_SETUP", "OTP", "ACTIVE"))
    session = op_session or current_session(request)
    if session and not hmac.compare_digest(request.headers.get("x-csrf-token", ""), auth.csrf_token(session)):
        return error(403, "csrf", CSRF_INVALID)
    if operator:  # 서버에서 바로 무효 (복사한 쿠키로도 못 씀)
        query("DELETE FROM operator_sessions WHERE id_hash = %s RETURNING user_id", (op_session["n"],), one=True)
        audit(operator, "ADMIN_LOGOUT", f"operator:{operator['id']}")
    elif request.cookies.get(OPERATOR_COOKIE):  # 만료·비활성 계정의 세션도 남기지 않는다
        query("DELETE FROM operator_sessions WHERE id_hash = %s RETURNING user_id",
              (operators.token_hash(request.cookies[OPERATOR_COOKIE]),))
    response = Response(status_code=204)
    response.delete_cookie(auth.SESSION_COOKIE, path="/")
    response.delete_cookie(OPERATOR_COOKIE, path="/")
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
        "user": {"id": user["id"], "github_id": user["github_id"], "login": user["login"], "role": user["role"],
                 "name": user["name"]},
        "auth": "operator" if session.get("kind") == "operator" else "github",
        "teams": teams,
        "csrf_token": auth.csrf_token(session),
        # 동의 대상은 GitHub로 가입하는 학생·일반. 운영자는 막지 않는다.
        "consent_required": consent_missing(user),
        # GitHub 계정은 처음 로그인할 때 가입 정보를 넣어야 가입이 끝난다 (본인 정보만 돌려준다)
        "profile": {"name": user["name"], "student_id": user["student_id"], "department": user["department"]},
        "profile_required": profile_missing(user),
        "registered": not profile_missing(user),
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
       count(*) FILTER (WHERE a.kind = 'REVIEW') AS reviews,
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
               count(*) FILTER (WHERE kind = 'REVIEW') AS reviews,
               count(DISTINCT coalesce(actor_login, actor_github_id::text)) AS contributors,
               max(occurred_at) AS last_activity_at
        FROM activities""", one=True)
    weekly = query("""
        SELECT date_trunc('week', occurred_at AT TIME ZONE 'Asia/Seoul')::date AS week_start,
               count(*) FILTER (WHERE kind = 'COMMIT') AS commits,
               count(*) FILTER (WHERE kind = 'PR') AS prs,
               count(*) FILTER (WHERE kind = 'ISSUE') AS issues,
               count(*) FILTER (WHERE kind = 'REVIEW') AS reviews,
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
        return error(403, "csrf", CSRF_INVALID)
    query("UPDATE users SET consented_at = now() WHERE id = %s AND consented_at IS NULL RETURNING id",
          (user["id"],), one=True)
    return Response(status_code=204)


DUPLICATE_STUDENT_ID = "이미 가입된 학번입니다. 학번을 확인하고, 맞다면 운영자에게 문의하세요."
DUPLICATE_STUDENT_ID_ADMIN = "다른 참여자가 이미 쓰고 있는 학번입니다."  # 관리자 화면에서 고칠 때


class ProfileIn(BaseModel):
    name: Text50
    student_id: StudentId | None = None
    department: Text50
    consent: bool = False
    # 처음 가입할 때만: 학생 또는 일반(게스트). 교수는 일반으로 가입한 뒤 관리자가 올린다
    role: Literal["STUDENT", "GUEST"] | None = None


@app.post("/api/me/profile")
def save_profile(request: Request, body: ProfileIn):
    """회원가입 정보 저장 (처음 가입 또는 수정). 학생·일반은 동의도 함께 (consent: true)."""
    user, session = current_user(request)
    if user is None:
        return error(401, "unauthorized", "로그인이 필요합니다.")
    if not is_github(user):
        return error(403, "forbidden", "운영자 ID 계정은 가입 정보를 쓰지 않습니다.")
    if not check_csrf(request, session):
        return error(403, "csrf", CSRF_INVALID)
    # 직위는 처음 가입할 때만 학생/일반 중에서 고른다. 그 뒤로는 관리자가 바꾼다
    first = profile_missing(user) and user["role"] in ("STUDENT", "GUEST")
    role = (body.role or user["role"]) if first else user["role"]
    if role == "STUDENT" and not body.student_id:
        return error(400, "invalid_request", "학생은 학번을 넣어야 합니다.")
    if consent_missing({**user, "role": role}) and not body.consent:
        return error(400, "consent_required", "수집·공개 범위 안내에 동의해야 가입할 수 있습니다.")
    try:
        query("""UPDATE users SET name = %(name)s, student_id = %(sid)s, department = %(dept)s,
                          role = CASE WHEN %(first)s AND registered_at IS NULL AND role = %(old)s
                                           AND NOT EXISTS (SELECT 1 FROM audit_logs WHERE action = 'ROLE_CHANGED'
                                                           AND target LIKE %(changed)s)
                                      THEN %(role)s ELSE role END,
                          registered_at = COALESCE(registered_at, now()),
                          consented_at = CASE WHEN %(consent)s THEN COALESCE(consented_at, now()) ELSE consented_at END
                   WHERE id = %(id)s RETURNING id""",
              {"name": body.name, "sid": body.student_id, "dept": body.department, "first": first,
               "old": user["role"], "role": role, "consent": body.consent, "id": user["id"],
               "changed": f"user:{user['id']} %"}, one=True)
    except psycopg.errors.UniqueViolation:
        return error(409, "duplicate_student_id", DUPLICATE_STUDENT_ID)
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


ADMIN_USER_SQL = """
SELECT u.id, u.login, u.name, u.student_id, u.department, u.role, u.registered_at,
       (SELECT count(*) FROM user_repos ur JOIN repos r ON r.repo_id = ur.repo_id AND r.status = 'LINKED'
        WHERE ur.user_id = u.id) AS repos
FROM users u
WHERE u.github_id IS NOT NULL"""


def admin_user_item(actor, row):
    """참여자 목록 한 행 (GET /api/admin/users 항목, PATCH 응답). 요청자가 이 계정에 할 수 있는 것도 함께."""
    item = isoformat_row(row)
    item["role_options"] = role_options(actor, item)
    item["profile_editable"] = profile_editable(actor, item)
    return item


@app.get("/api/admin/users")
def admin_users(request: Request):
    """가입한 GitHub 계정과 회원가입 정보 (개인정보: 운영자만, 관리자 토큰으로는 못 봄).
    운영자 ID 계정은 /api/admin/operators (최고관리자)."""
    user, _ = current_user(request)
    if user is None:
        return error(401, "unauthorized", "로그인이 필요합니다.")
    if user["role"] not in STATS_ROLES:
        return error(403, "forbidden", "관리자만 볼 수 있습니다.")
    rows = query(ADMIN_USER_SQL + " ORDER BY u.registered_at DESC NULLS LAST, u.id")
    return {"items": [admin_user_item(user, row) for row in rows]}


def role_options(actor, target):
    """actor가 target(GitHub 계정)에게 줄 수 있는 직위. 바꿀 수 없으면 []."""
    if actor["role"] not in MANAGER_ROLES or actor["id"] == target["id"] or target["role"] == "SUPER_ADMIN":
        return []
    return list(GITHUB_ROLES)


def profile_editable(actor, target):
    """actor가 target(GitHub 계정)의 이름·학과·학번을 고칠 수 있는지. 자기 정보도 고칠 수 있다.
    가입 전인 학생·일반 계정은 안 된다: 본인이 가입하면서 채운다 (미리 채우면 본인이 학생/일반을 고르지 못하고
    동의 전에 개인정보가 저장된다). 관리자·교수 GitHub 계정은 가입 화면을 거치지 않으니 가입일과 상관없다."""
    if actor["role"] not in MANAGER_ROLES or target["role"] == "SUPER_ADMIN":
        return False
    return target["role"] not in ("STUDENT", "GUEST") or target.get("registered_at") is not None


PROFILE_FIELDS = ("name", "department", "student_id")


class UserPatch(BaseModel):
    """보낸 키만 본다. 지금 값과 같은 키는 바꾸지 않는다 (student_id: null이면 학번을 지움)."""
    role: Literal["SUPER_ADMIN", "ADMIN", "PROFESSOR", "STUDENT", "GUEST"] | None = None
    name: Text50 | None = None
    department: Text50 | None = None
    student_id: StudentId | None = None


@app.patch("/api/admin/users/{user_id}")
def update_user(request: Request, body: UserPatch, user_id: int = Path(ge=1, le=MAX_ID)):
    """GitHub 계정의 직위와 가입 정보(이름·학과·학번) 수정 (최고관리자·관리자).
    직위: 최고관리자 계정과 자기 자신은 못 바꾸고, 최고관리자 직위는 GitHub 계정에 줄 수 없다 (최고관리자는 ID/PW + OTP 계정만).
    가입 정보: 최고관리자 계정은 못 고친다 (자기 정보는 고칠 수 있다)."""
    actor, denied = require_role(request, MANAGER_ROLES)
    if denied:
        return denied
    sent = [field for field in UserPatch.model_fields if field in body.model_fields_set]
    if not sent:
        return error(400, "invalid_request", "바꿀 내용이 없습니다.")
    if any(getattr(body, field) is None for field in sent if field != "student_id"):
        return error(400, "invalid_request")  # 직위·이름·학과는 비울 수 없다
    target = query("""SELECT id, role, github_id, name, department, student_id, registered_at
                      FROM users WHERE id = %s""", (user_id,), one=True)
    if not target or target["github_id"] is None:
        return error(404, "not_found")
    changes = {field: getattr(body, field) for field in sent if getattr(body, field) != target[field]}
    if "role" in changes and body.role not in role_options(actor, target):
        return error(403, "forbidden", "이 계정에 그 직위를 줄 수 없습니다.")
    edited = [field for field in PROFILE_FIELDS if field in changes]
    if edited and not profile_editable(actor, target):
        return error(403, "forbidden", "이 계정의 가입 정보는 고칠 수 없습니다.")
    if changes:
        # 직위와 가입 정보를 한 문장으로. 열 이름은 UserPatch의 고정된 필드에서만 온다
        sets = ", ".join(f"{field} = %({field})s" for field in changes)
        try:
            row = query(f"UPDATE users SET {sets} WHERE id = %(id)s AND github_id IS NOT NULL RETURNING id",
                        {**changes, "id": user_id}, one=True)
        except psycopg.errors.UniqueViolation:
            return error(409, "duplicate_student_id", DUPLICATE_STUDENT_ID_ADMIN)
        if row is None:
            return error(404, "not_found")
        if "role" in changes:
            audit(actor, "ROLE_CHANGED", f"user:{user_id} {target['role']}->{body.role}")
        if edited:  # 고친 항목 이름만 (이름·학번 값은 감사 기록에 쓰지 않는다)
            audit(actor, "PROFILE_EDITED", f"user:{user_id} {','.join(edited)}")
    row = query(ADMIN_USER_SQL + " AND u.id = %s", (user_id,), one=True)
    if row is None:
        return error(404, "not_found")
    return {"item": admin_user_item(actor, row)}


@app.get("/api/admin/audit")
def admin_audit(request: Request):
    """감사 기록 최근 200건 (최고관리자·관리자)."""
    user, _ = current_user(request)
    if user is None:
        return error(401, "unauthorized", "로그인이 필요합니다.")
    if user["role"] not in MANAGER_ROLES:
        return error(403, "forbidden", "관리자만 볼 수 있습니다.")
    rows = query("""SELECT l.id, l.at AS created_at, u.login AS actor_login, l.action, l.target
                    FROM audit_logs l LEFT JOIN users u ON u.id = l.actor_user_id
                    ORDER BY l.at DESC, l.id DESC LIMIT 200""")
    return {"items": [isoformat_row(row) for row in rows]}


# reconcile (D-4, T10): api는 요청 행만 만들고 실행은 worker가 한다 (api는 GitHub App 키가 없음, 결정 0002)
RECONCILE_SQL = """SELECT id, trigger, status, requested_at, started_at, finished_at, since,
                          repos, items, added, failed_repos
                   FROM reconcile_runs"""


@app.get("/api/admin/reconcile")
def reconcile_status(request: Request):
    """마지막 reconcile 실행 (최고관리자·관리자)."""
    _, denied = require_role(request, MANAGER_ROLES, need_csrf=False)
    if denied:
        return denied
    row = query(RECONCILE_SQL + " ORDER BY id DESC LIMIT 1", one=True)
    return {"run": isoformat_row(row) if row else None}


@app.post("/api/admin/reconcile", status_code=202)
def request_reconcile(request: Request):
    """GitHub과 다시 맞추기 요청. 이미 기다리거나 도는 실행이 있으면 그것을 돌려준다 (실행은 한 번에 하나)."""
    user, denied = require_role(request, MANAGER_ROLES)
    if denied:
        return denied
    row = query("""INSERT INTO reconcile_runs (trigger, requested_by) VALUES ('MANUAL', %s)
                   ON CONFLICT DO NOTHING RETURNING id""", (user["id"],), one=True)
    if row:
        audit(user, "RECONCILE_REQUESTED", f"reconcile:{row['id']}")
    run = query(RECONCILE_SQL + " WHERE status IN ('PENDING', 'RUNNING') ORDER BY id DESC LIMIT 1", one=True) \
        or query(RECONCILE_SQL + " ORDER BY id DESC LIMIT 1", one=True)
    return JSONResponse({"run": isoformat_row(run)}, status_code=202)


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
               count(*) FILTER (WHERE kind = 'ISSUE') AS issues,
               count(*) FILTER (WHERE kind = 'REVIEW') AS reviews
        FROM activities WHERE repo_id = %s AND occurred_at >= now() - interval '12 weeks'
        GROUP BY 1 ORDER BY 1""", (repo_id,))
    by_actor = query("""
        SELECT coalesce(a.actor_login, '(GitHub 계정 미연결)') AS login, max(u.name) AS name,
               count(*) FILTER (WHERE a.kind = 'COMMIT') AS commits,
               count(*) FILTER (WHERE a.kind = 'PR') AS prs,
               count(*) FILTER (WHERE a.kind = 'ISSUE') AS issues,
               count(*) FILTER (WHERE a.kind = 'REVIEW') AS reviews,
               max(a.occurred_at) AS last_activity_at
        FROM activities a LEFT JOIN users u ON lower(u.login) = lower(a.actor_login) AND u.github_id IS NOT NULL
        WHERE a.repo_id = %s
        GROUP BY 1 ORDER BY count(*) DESC, 1""", (repo_id,))
    recent = query("""
        SELECT kind, ref, actor_login, title, state, occurred_at, url, merged_at, parent_ref
        FROM activities WHERE repo_id = %s ORDER BY occurred_at DESC, id DESC LIMIT 30""", (repo_id,))
    return {**rows[0], "weekly": [isoformat_row(w) for w in weekly],
            "by_actor": [isoformat_row(a) for a in by_actor], "recent": [isoformat_row(a) for a in recent]}


# ---------------------------------------------------------------------------- 운영자 ID 로그인 (ID/PW + OTP)
#
# 단계: POST /auth/admin/login → (임시 비밀번호면) POST /auth/admin/password → OTP 등록(처음) 또는 OTP 입력 → ACTIVE.
# 단계마다 세션(operator_sessions.stage)이 있고, ACTIVE가 되면 토큰을 새로 발급한다 (세션 고정 방지).
# 오류는 ID가 있는지 알 수 없게 같은 문구. 연속 5번 틀리면 15분 잠금, IP별로도 15분 20번 제한.

PENDING_STAGES = ("PASSWORD_CHANGE", "OTP_SETUP", "OTP")
INVALID_LOGIN = ("ID 또는 비밀번호가 올바르지 않습니다. 여러 번 실패했다면 잠시 후 다시 시도하고, "
                 "계속 안 되면 최고관리자에게 문의하세요.")


def client_ip(request):
    """실제 접속 IP. 운영은 CloudFront가 붙이는 CloudFront-Viewer-Address(ip:port)를 쓴다
    (origin request policy AllViewerAndCloudFrontHeaders-2022-06. Caddy는 X-Origin-Verify가 맞는 요청만 받는다).
    Caddy가 X-Forwarded-For를 CloudFront 주소로 바꾸므로 그 값은 쓰지 않는다. IPv6는 /64로 묶는다."""
    viewer = request.headers.get("cloudfront-viewer-address", "").strip()
    address = viewer.rsplit(":", 1)[0].strip("[]") if ":" in viewer else ""
    if not address:
        address = request.client.host if request.client else ""
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return "unknown"
    if parsed.version == 6:
        return str(ipaddress.ip_network(f"{parsed}/64", strict=False))
    return str(parsed)


IP_COUNT_SQL = "SELECT count(*) AS n FROM login_attempts WHERE ip = %s AND at > now() - make_interval(secs => %s)"


def ip_reserve(ip):
    """시도를 확인하기 전에 먼저 기록하고 센다 (동시 요청으로 한도를 넘지 못하게). 한도를 넘었으면 True."""
    if query(IP_COUNT_SQL, (ip, operators.IP_WINDOW_SECONDS), one=True)["n"] >= operators.IP_LIMIT:
        return True  # 막힌 동안의 요청은 기록하지 않는다 (표가 끝없이 커지지 않게)
    query("INSERT INTO login_attempts (ip) VALUES (%s) RETURNING ip", (ip,), one=True)
    query("DELETE FROM login_attempts WHERE at < now() - interval '1 day' RETURNING ip")
    return query(IP_COUNT_SQL, (ip, operators.IP_WINDOW_SECONDS), one=True)["n"] > operators.IP_LIMIT


ATTEMPT_COUNTERS = ("failed_attempts", "otp_failed_attempts")


def reserve_attempt(user_id, counter):
    """비밀번호(failed_attempts)·OTP(otp_failed_attempts) 시도 하나를 확인하기 전에 먼저 센다.
    원자적이라 동시에 보내도 한도를 넘지 못한다. 잠겼거나 어느 한도라도 찼으면 None.
    비밀번호가 맞으면 비밀번호 횟수만 0이 되고, OTP 횟수는 OTP까지 맞아야 0이 된다
    (비밀번호를 아는 사람이 로그인을 되풀이하며 OTP를 끝없이 시도하지 못하게)."""
    if counter not in ATTEMPT_COUNTERS:
        raise ValueError(counter)
    row = query(f"""UPDATE operator_credentials SET {counter} = {counter} + 1
                    WHERE user_id = %(id)s AND failed_attempts < %(n)s AND otp_failed_attempts < %(n)s
                      AND (locked_until IS NULL OR locked_until <= now())
                    RETURNING {counter} AS n""", {"id": user_id, "n": operators.LOCK_AFTER}, one=True)
    if row is None:
        lock_account(user_id, only_if_full=True)  # 횟수만 차고 잠기지 않은 채로 남지 않게
    return row


def lock_account(user_id, only_if_full=False):
    """15분 잠금 (횟수는 0으로). 진행 중인 로그인 단계 세션만 끝낸다:
    이미 로그인해 쓰고 있는 세션은 남긴다 (ID만 아는 사람이 틀린 비밀번호로 쫓아낼 수 없게)."""
    row = query("""UPDATE operator_credentials SET failed_attempts = 0, otp_failed_attempts = 0,
                          locked_until = now() + make_interval(secs => %(lock)s)
                   WHERE user_id = %(id)s
                     AND (NOT %(full)s OR failed_attempts >= %(n)s OR otp_failed_attempts >= %(n)s)
                   RETURNING user_id""",
                {"id": user_id, "lock": operators.LOCK_SECONDS, "full": only_if_full, "n": operators.LOCK_AFTER},
                one=True)
    if row:
        query("DELETE FROM operator_sessions WHERE user_id = %s AND stage <> 'ACTIVE' RETURNING user_id", (user_id,))
        audit({"id": user_id}, "ADMIN_LOCKED", f"operator:{user_id}")
    return bool(row)


def attempt_failed(user_id, reserved):
    """확인에 실패한 시도. 이 시도로 한도가 찼으면 잠그고 True."""
    return reserved["n"] >= operators.LOCK_AFTER and lock_account(user_id)


def set_operator_cookie(response, token, max_age):
    response.set_cookie(OPERATOR_COOKIE, token, max_age=max_age, path="/", httponly=True,
                        secure=auth.secure_cookies(), samesite="strict")
    response.headers["Cache-Control"] = "no-store"


def no_store(body, status_code=200):
    response = JSONResponse(body, status_code=status_code)
    response.headers["Cache-Control"] = "no-store"
    return response


def next_stage(cred):
    if cred["must_change_password"]:
        return "PASSWORD_CHANGE"
    return "OTP" if cred["totp_enabled_at"] else "OTP_SETUP"


def activate(user, old_hash):
    """OTP까지 마침 → 새 토큰으로 ACTIVE 세션. 단계 세션이 그사이 지워졌으면(로그아웃·잠금·비활성) 로그인하지 않는다."""
    token, digest = operators.new_session_token()
    row = query("""WITH old AS (DELETE FROM operator_sessions WHERE id_hash = %(old)s AND stage <> 'ACTIVE'
                                RETURNING ip, user_id)
                   INSERT INTO operator_sessions (id_hash, user_id, stage, expires_at, ip)
                   SELECT %(h)s, user_id, 'ACTIVE', now() + make_interval(secs => %(ttl)s), ip FROM old
                   RETURNING id_hash""",
                {"old": old_hash, "h": digest, "ttl": operators.SESSION_SECONDS}, one=True)
    if not row:
        return error(401, "login_required", "로그인 시간이 지났거나 중단되었습니다. 처음부터 다시 로그인하세요.")
    query("""UPDATE operator_credentials SET last_login_at = now(), failed_attempts = 0, otp_failed_attempts = 0
               WHERE user_id = %s RETURNING user_id""", (user["id"],), one=True)
    audit(user, "ADMIN_LOGIN", f"operator:{user['id']}")
    response = no_store({"stage": "ACTIVE", "csrf_token": auth.csrf_token({"n": digest})})
    set_operator_cookie(response, token, operators.SESSION_SECONDS)
    return response


class AdminLoginIn(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, min_length=1, max_length=64)]
    password: Annotated[str, StringConstraints(min_length=1, max_length=128)]


@app.post("/auth/admin/login")
def admin_login(request: Request, body: AdminLoginIn):
    """ID/PW. 실패는 이유(없는 ID, 틀린 비밀번호, 잠김, 비활성, 사용 기한 지남)와 상관없이 같은 401과 문구다.
    시도는 해시를 계산하기 전에 계정·IP 모두 먼저 센다 (동시 요청으로 한도를 넘지 못하게)."""
    ip = client_ip(request)
    if ip_reserve(ip):
        return error(429, "too_many_attempts", "로그인 시도가 너무 많습니다. 잠시 후 다시 시도하세요.")
    cred = query("""SELECT c.user_id, c.password_hash, c.must_change_password, c.totp_enabled_at, c.disabled_at,
                           u.role, c.temp_password_expires_at < now() AS temp_expired,
                           (c.expires_at IS NOT NULL AND c.expires_at <= now()) AS expired
                    FROM operator_credentials c JOIN users u ON u.id = c.user_id
                    WHERE c.username = %s""", (body.username,), one=True)
    # 기한이 지난 계정은 비활성 계정과 똑같이 (진짜 비밀번호와 비교하지 않고, 시도 횟수도 세지 않음)
    eligible = (cred is not None and not cred["disabled_at"] and not cred["expired"]
                and cred["role"] in STATS_ROLES)
    reserved = reserve_attempt(cred["user_id"], "failed_attempts") if eligible else None
    # 없는 ID·잠김·비활성도 같은 시간이 걸리게 해시는 늘 계산한다 (잠긴 동안에는 진짜 비밀번호와 비교하지 않는다)
    password_ok = operators.verify_password(body.password, cred["password_hash"] if reserved else operators.DUMMY_HASH)
    if not reserved or not password_ok:
        # 입력한 ID 원문은 남기지 않는다 (ID 칸에 비밀번호를 잘못 넣는 경우가 있다)
        audit({"id": cred["user_id"] if cred else None}, "ADMIN_LOGIN_FAILED",
              f"operator:{cred['user_id']}" if cred else "unknown_id")
        if reserved:
            attempt_failed(cred["user_id"], reserved)
        return error(401, "invalid_credentials", INVALID_LOGIN)
    # 비밀번호가 맞음: 비밀번호 횟수만 0 (OTP 횟수는 OTP까지 맞아야 0)
    query("UPDATE operator_credentials SET failed_attempts = 0 WHERE user_id = %s RETURNING user_id",
          (cred["user_id"],), one=True)
    if cred["must_change_password"] and cred["temp_expired"]:
        return error(401, "temp_password_expired", "임시 비밀번호가 만료됐습니다. 최고관리자에게 다시 발급받으세요.")
    # 맞힌 시도는 IP 한도에서 뺀다 (정상 사용자가 막히지 않게)
    query("""DELETE FROM login_attempts WHERE ctid IN (
               SELECT ctid FROM login_attempts WHERE ip = %s ORDER BY at DESC LIMIT 1) RETURNING ip""", (ip,))
    if not cred["totp_enabled_at"]:  # 등록 전 비밀키는 로그인마다 새로 (버려진 등록 화면의 키를 쓰지 못하게)
        query("UPDATE operator_credentials SET totp_secret = NULL WHERE user_id = %s AND totp_enabled_at IS NULL "
              "RETURNING user_id", (cred["user_id"],), one=True)
    stage = next_stage(cred)
    token, digest = operators.new_session_token()
    query("""INSERT INTO operator_sessions (id_hash, user_id, stage, expires_at, ip)
               VALUES (%s, %s, %s, now() + make_interval(secs => %s), %s) RETURNING id_hash""",
          (digest, cred["user_id"], stage, operators.PENDING_SECONDS, ip), one=True)
    audit({"id": cred["user_id"]}, "ADMIN_PASSWORD_OK", f"operator:{cred['user_id']} next:{stage}")
    response = no_store({"stage": stage, "csrf_token": auth.csrf_token({"n": digest})})
    set_operator_cookie(response, token, operators.PENDING_SECONDS)
    return response


@app.get("/auth/admin/state")
def admin_state(request: Request):
    """운영자 로그인 단계 (화면을 새로 고쳐도 이어서 하도록)."""
    user, session = current_operator(request, stages=PENDING_STAGES + ("ACTIVE",))
    if not user:
        return no_store({"stage": None})
    return no_store({"stage": user["stage"], "username": user["username"], "role": user["role"],
                     "csrf_token": auth.csrf_token(session)})


def pending(request, stages):
    user, session = current_operator(request, stages=stages)
    if not user:
        return None, None, error(401, "login_required", "로그인 시간이 지났거나 중단되었습니다. 처음부터 다시 로그인하세요.")
    if not check_csrf(request, session):
        return None, None, error(403, "csrf", CSRF_INVALID)
    return user, session, None


class PasswordChangeIn(BaseModel):
    current_password: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    new_password: Annotated[str, StringConstraints(min_length=1, max_length=128)]


@app.post("/auth/admin/password")
def admin_password(request: Request, body: PasswordChangeIn):
    """비밀번호 변경. 임시 비밀번호로 들어오면 반드시 이 단계를 거친다. 바꾸면 다른 세션은 모두 끝난다."""
    user, session, denied = pending(request, ("PASSWORD_CHANGE", "ACTIVE"))
    if denied:
        return denied
    cred = query("SELECT password_hash, username, totp_enabled_at FROM operator_credentials WHERE user_id = %s",
                 (user["id"],), one=True)
    reserved = reserve_attempt(user["id"], "failed_attempts")
    if not reserved:
        return error(423, "locked", "로그인 실패가 많아 계정이 잠시 잠겼습니다. 나중에 다시 시도하세요.")
    if not operators.verify_password(body.current_password, cred["password_hash"]):
        locked = attempt_failed(user["id"], reserved)
        return error(423 if locked else 401, "locked" if locked else "invalid_credentials",
                     "계정이 잠시 잠겼습니다. 나중에 다시 시도하세요." if locked else "지금 비밀번호가 올바르지 않습니다.")
    query("UPDATE operator_credentials SET failed_attempts = 0 WHERE user_id = %s RETURNING user_id",
          (user["id"],), one=True)
    problems = operators.password_problems(body.new_password, cred["username"], cred["password_hash"])
    if not operators.alphabet_ok(body.new_password):
        problems.append("비밀번호에는 영문, 숫자, 키보드 특수문자만 쓸 수 있습니다.")
    if problems:
        return error(400, "weak_password", " ".join(problems))
    query("""UPDATE operator_credentials SET password_hash = %s, must_change_password = false,
                      temp_password_expires_at = NULL, password_changed_at = now()
               WHERE user_id = %s RETURNING user_id""", (operators.hash_password(body.new_password), user["id"]),
          one=True)
    query("DELETE FROM operator_sessions WHERE user_id = %s AND id_hash <> %s RETURNING user_id",
          (user["id"], session["n"]))
    audit(user, "PASSWORD_CHANGED", f"operator:{user['id']}")
    if user["stage"] == "ACTIVE":
        return no_store({"stage": "ACTIVE"})
    stage = "OTP" if cred["totp_enabled_at"] else "OTP_SETUP"
    query("UPDATE operator_sessions SET stage = %s WHERE id_hash = %s RETURNING id_hash", (stage, session["n"]),
          one=True)
    return no_store({"stage": stage})


@app.get("/auth/admin/otp/setup")
def admin_otp_setup(request: Request):
    """OTP 등록: 비밀키와 otpauth 주소 (QR). 등록을 끝낼 때까지 같은 키를 다시 보여 준다."""
    user, session = current_operator(request, stages=("OTP_SETUP",))
    if not user:
        return error(401, "login_required", "다시 로그인하세요.")
    cred = query("SELECT totp_secret, totp_enabled_at, username FROM operator_credentials WHERE user_id = %s",
                 (user["id"],), one=True)
    if cred["totp_enabled_at"]:  # 이미 등록된 키는 어떤 단계 세션에도 다시 보여 주지 않는다
        return error(409, "otp_state", "OTP가 이미 등록됐습니다. 다시 로그인하세요.")
    stored = cred["totp_secret"]
    secret = operators.decrypt_secret(stored) if stored else None
    if not secret:
        fresh = operators.new_totp_secret()
        saved = query("""UPDATE operator_credentials SET totp_secret = %s
                         WHERE user_id = %s AND totp_enabled_at IS NULL AND totp_secret IS NOT DISTINCT FROM %s
                         RETURNING user_id""", (operators.encrypt_secret(fresh), user["id"], stored), one=True)
        if not saved:
            return error(409, "otp_state", "OTP 상태가 바뀌었습니다. 다시 로그인하세요.")
        secret = fresh
    return no_store({"secret": secret, "otpauth_uri": operators.otpauth_uri(cred["username"], secret)})


class OtpIn(BaseModel):
    code: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[0-9]{6}$")]


def check_otp(user, code, enrolling, ip):
    """OTP 확인. 맞으면 None, 틀리면 오류 응답 (틀린 것도 연속 실패와 IP 한도에 들어간다)."""
    cred = query("""SELECT totp_secret, totp_last_step, totp_enabled_at
                      FROM operator_credentials WHERE user_id = %s""", (user["id"],), one=True)
    if enrolling == bool(cred["totp_enabled_at"]) or not cred["totp_secret"]:
        return error(409, "otp_state", "OTP 상태가 바뀌었습니다. 다시 로그인하세요.")
    secret = operators.decrypt_secret(cred["totp_secret"])
    if not secret:
        return error(409, "otp_reset_required", "OTP를 다시 등록해야 합니다. 최고관리자에게 OTP 초기화를 요청하세요.")
    reserved = reserve_attempt(user["id"], "otp_failed_attempts")
    if not reserved:
        return error(423, "locked", "로그인 실패가 많아 계정이 잠시 잠겼습니다. 나중에 다시 시도하세요.")
    step = operators.verify_totp(secret, code, cred["totp_last_step"])
    if step is not None:
        # 같은 코드로 동시에 여러 번 들어오지 못하게: 마지막 단계보다 클 때만, 확인한 그 키일 때만 (원자적)
        used = query("""UPDATE operator_credentials SET totp_last_step = %(step)s,
                               totp_enabled_at = COALESCE(totp_enabled_at, now())
                        WHERE user_id = %(id)s AND totp_secret = %(stored)s
                          AND (totp_last_step IS NULL OR totp_last_step < %(step)s)
                        RETURNING user_id""", {"step": step, "id": user["id"], "stored": cred["totp_secret"]},
                     one=True)
        if not used:
            step = None
    if step is None:
        ip_reserve(ip)
        audit(user, "ADMIN_OTP_FAILED", f"operator:{user['id']}")
        locked = attempt_failed(user["id"], reserved)
        return error(423 if locked else 401, "locked" if locked else "invalid_otp",
                     "계정이 잠시 잠겼습니다. 나중에 다시 시도하세요." if locked else "OTP 코드가 올바르지 않습니다.")
    if enrolling:
        audit(user, "OTP_ENROLLED", f"operator:{user['id']}")
    return None


@app.post("/auth/admin/otp/setup")
def admin_otp_setup_finish(request: Request, body: OtpIn):
    user, session, denied = pending(request, ("OTP_SETUP",))
    if denied:
        return denied
    failed = check_otp(user, body.code, enrolling=True, ip=client_ip(request))
    return failed or activate(user, session["n"])


@app.post("/auth/admin/otp")
def admin_otp(request: Request, body: OtpIn):
    user, session, denied = pending(request, ("OTP",))
    if denied:
        return denied
    failed = check_otp(user, body.code, enrolling=False, ip=client_ip(request))
    return failed or activate(user, session["n"])


# ---------------------------------------------------------------------------- 운영자 계정 관리 (최고관리자)

OPERATOR_SQL = """
SELECT u.id, c.username, u.name, u.role, c.must_change_password, c.temp_password_expires_at,
       c.totp_enabled_at IS NOT NULL AS otp_enabled, c.locked_until > now() AS locked,
       c.disabled_at IS NOT NULL AS disabled, c.expires_at,
       (c.expires_at IS NOT NULL AND c.expires_at <= now()) AS expired, c.last_login_at, c.created_at
FROM operator_credentials c JOIN users u ON u.id = c.user_id"""


@app.get("/api/admin/operators")
def list_operators(request: Request):
    user, denied = require_role(request, ("SUPER_ADMIN",), need_csrf=False)
    if denied:
        return denied
    rows = query(OPERATOR_SQL + " ORDER BY c.created_at, u.id")
    return no_store({"items": [isoformat_row(row) for row in rows]})


class OperatorIn(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, min_length=4, max_length=32)]
    name: Text50
    role: Literal["ADMIN", "PROFESSOR"]
    expires_on: IsoDate | None = None  # 마지막 사용일 (한국 시간). 없으면 기한 없음


def operator_expiry(expires_on):
    """마지막 사용일 → operator_credentials.expires_at (그다음 날 0시, 한국 시간). (값, 오류 응답). None이면 기한 없음."""
    if expires_on is None:
        return None, None
    expires_at = operators.expiry_at(expires_on)
    if expires_at is None:
        return None, error(400, "invalid_expiry", "만료일은 오늘부터 3년 안으로 정하세요.")
    return expires_at, None


def issue_temp_password(user_id):
    password = operators.temp_password()
    query("""UPDATE operator_credentials SET password_hash = %s, must_change_password = true,
                      temp_password_expires_at = now() + make_interval(secs => %s),
                      failed_attempts = 0, otp_failed_attempts = 0, locked_until = NULL
               WHERE user_id = %s RETURNING user_id""",
          (operators.hash_password(password), operators.TEMP_PASSWORD_SECONDS, user_id), one=True)
    query("DELETE FROM operator_sessions WHERE user_id = %s RETURNING user_id", (user_id,))
    return password


@app.post("/api/admin/operators", status_code=201)
def create_operator(request: Request, body: OperatorIn):
    """관리자·교수 ID 계정을 만들고 임시 비밀번호를 한 번만 보여 준다 (72시간 안에 첫 로그인, 바로 변경)."""
    actor, denied = require_role(request, ("SUPER_ADMIN",))
    if denied:
        return denied
    if not operators.username_ok(body.username):
        return error(400, "invalid_username", "ID는 영문 소문자로 시작하고 영문 소문자·숫자·. _ - 로 4~32자입니다.")
    expires_at, denied = operator_expiry(body.expires_on)
    if denied:
        return denied
    password = operators.temp_password()
    try:
        with connect() as conn, conn.transaction():
            row = conn.execute("""INSERT INTO users (github_id, login, role, name) VALUES (NULL, %s, %s, %s)
                                  RETURNING id""", (body.username, body.role, body.name)).fetchone()
            conn.execute("""INSERT INTO operator_credentials (user_id, username, password_hash, must_change_password,
                                                                temp_password_expires_at, created_by, expires_at)
                            VALUES (%s, %s, %s, true, now() + make_interval(secs => %s), %s, %s)""",
                         (row["id"], body.username, operators.hash_password(password),
                          operators.TEMP_PASSWORD_SECONDS, actor["id"], expires_at))
    except psycopg.errors.UniqueViolation:
        return error(409, "duplicate_username", "이미 있는 ID입니다.")
    except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn) as exc:
        raise DbNotReady("db_not_ready") from exc
    audit(actor, "OPERATOR_CREATED",
          f"operator:{row['id']} role:{body.role} expires:{body.expires_on or 'none'}")
    item = query(OPERATOR_SQL + " WHERE u.id = %s", (row["id"],), one=True)
    return no_store({"item": isoformat_row(item), "temp_password": password}, status_code=201)


def editable_operator(actor, user_id):
    target = query("SELECT u.id, u.role FROM operator_credentials c JOIN users u ON u.id = c.user_id WHERE u.id = %s",
                   (user_id,), one=True)
    if not target:
        return None, error(404, "not_found")
    if target["id"] == actor["id"] or target["role"] == "SUPER_ADMIN":
        return None, error(403, "forbidden", "자기 자신과 최고관리자 계정은 바꾸거나 지울 수 없습니다.")
    return target, None


@app.post("/api/admin/operators/{user_id}/reset-password")
def reset_operator_password(request: Request, user_id: int = Path(ge=1, le=MAX_ID)):
    actor, denied = require_role(request, ("SUPER_ADMIN",))
    if denied:
        return denied
    target, denied = editable_operator(actor, user_id)
    if denied:
        return denied
    password = issue_temp_password(user_id)
    audit(actor, "OPERATOR_PASSWORD_RESET", f"operator:{user_id}")
    return no_store({"temp_password": password})


@app.post("/api/admin/operators/{user_id}/reset-otp")
def reset_operator_otp(request: Request, user_id: int = Path(ge=1, le=MAX_ID)):
    actor, denied = require_role(request, ("SUPER_ADMIN",))
    if denied:
        return denied
    target, denied = editable_operator(actor, user_id)
    if denied:
        return denied
    query("""UPDATE operator_credentials SET totp_secret = NULL, totp_enabled_at = NULL, totp_last_step = NULL
               WHERE user_id = %s RETURNING user_id""", (user_id,), one=True)
    password = issue_temp_password(user_id)  # 세션도 여기서 끝난다
    audit(actor, "OPERATOR_OTP_RESET", f"operator:{user_id}")
    return no_store({"temp_password": password})


class OperatorPatch(BaseModel):
    role: Literal["ADMIN", "PROFESSOR"] | None = None
    disabled: bool | None = None
    name: Text50 | None = None
    expires_on: IsoDate | None = None  # 보낸 경우만 바꾼다. null이면 기한 없음


@app.patch("/api/admin/operators/{user_id}")
def update_operator(request: Request, body: OperatorPatch, user_id: int = Path(ge=1, le=MAX_ID)):
    actor, denied = require_role(request, ("SUPER_ADMIN",))
    if denied:
        return denied
    target, denied = editable_operator(actor, user_id)
    if denied:
        return denied
    expiry = "expires_on" in body.model_fields_set
    expires_at, denied = operator_expiry(body.expires_on) if expiry else (None, None)
    if denied:
        return denied
    if body.role is not None or body.name is not None:
        query("""UPDATE users SET role = COALESCE(%s, role), name = COALESCE(%s, name)
                 WHERE id = %s AND EXISTS (SELECT 1 FROM operator_credentials c WHERE c.user_id = users.id)
                 RETURNING id""", (body.role, body.name, user_id), one=True)
    if body.disabled is not None:
        query("""UPDATE operator_credentials SET disabled_at = CASE WHEN %s THEN COALESCE(disabled_at, now()) END
                   WHERE user_id = %s RETURNING user_id""", (body.disabled, user_id), one=True)
    if expiry:
        query("UPDATE operator_credentials SET expires_at = %s WHERE user_id = %s RETURNING user_id",
              (expires_at, user_id), one=True)
    if body.role is not None or body.disabled or expiry:  # 기한을 늘려도 만료됐던 세션은 되살아나지 않는다
        query("DELETE FROM operator_sessions WHERE user_id = %s RETURNING user_id", (user_id,))
    expires = f" expires:{body.expires_on or 'none'}" if expiry else ""
    item = query(OPERATOR_SQL + " WHERE u.id = %s", (user_id,), one=True)
    if item is None:  # 그사이 지워짐
        return error(404, "not_found")
    audit(actor, "OPERATOR_UPDATED", f"operator:{user_id} role:{body.role or '-'} disabled:{body.disabled}{expires}")
    return no_store({"item": isoformat_row(item)})


@app.delete("/api/admin/operators/{user_id}", status_code=204)
def delete_operator(request: Request, user_id: int = Path(ge=1, le=MAX_ID)):
    """운영자 ID 계정 삭제 (최고관리자). 로그인 정보와 세션은 지운다. users 행은 감사 기록이 가리키므로 남기고
    빈 행(직위 GUEST, login 'deleted:<id>', 이름 없음)으로 바꾼다: 어느 목록에도 안 보이고 로그인할 수 없다.
    지운 ID는 감사 기록 OPERATOR_DELETED에 남고, 같은 ID로 새 계정을 만들 수 있다."""
    actor, denied = require_role(request, ("SUPER_ADMIN",))
    if denied:
        return denied
    target, denied = editable_operator(actor, user_id)
    if denied:
        return denied
    try:
        with connect() as conn, conn.transaction():
            cred = conn.execute("DELETE FROM operator_credentials WHERE user_id = %s RETURNING username",
                                (user_id,)).fetchone()
            if cred is None:  # 그사이 지워짐
                return error(404, "not_found")
            conn.execute("DELETE FROM operator_sessions WHERE user_id = %s", (user_id,))
            conn.execute("""UPDATE users SET role = 'GUEST', login = 'deleted:' || id, name = NULL,
                                             student_id = NULL, department = NULL
                            WHERE id = %s AND github_id IS NULL""", (user_id,))
            # 삭제와 같은 트랜잭션에 남긴다 (어떤 ID였는지 기록이 빠지지 않게)
            conn.execute("INSERT INTO audit_logs (actor_user_id, action, target) VALUES (%s, %s, %s)",
                         (actor["id"], "OPERATOR_DELETED", f"operator:{user_id} username:{cred['username']}"))
    except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn) as exc:
        raise DbNotReady("db_not_ready") from exc
    return Response(status_code=204)
