# api (웹 API, A)

OAuth 로그인, 팀/프로젝트/repo, 활동 조회, 관리자 API. Python(FastAPI)으로 구현한다. 이 폴더에 코드와 `Dockerfile`을 두면 로컬과 AWS에 그대로 올라간다.

## 먼저 읽을 것

| 문서 | 내용 |
| --- | --- |
| [docs/contracts/openapi.yaml](../../docs/contracts/openapi.yaml) | **API 계약** (명세 8장). M1 경로는 확정, P0/P1은 초안 |
| [docs/contracts/runtime.md](../../docs/contracts/runtime.md) | 컨테이너 계약: 포트 8080, 환경변수, 권한 |
| [docs/contracts/db-schema.sql](../../docs/contracts/db-schema.sql) | DB 스키마 (테이블은 B의 마이그레이션이 만든다) |
| 명세 4장(쿠키), 8장(repo 등록 검증 규칙), 9장(공개 범위) | |

## 시작하기 (AWS 없이)

```bash
./sgd up              # 전체 로컬 스택. http://localhost:8000 = CloudFront 대역 (지금은 stub api)
./sgd db contract     # B의 마이그레이션 전이라면 계약 스키마로 테이블을 만들어 개발
```
1. `backend/api/Dockerfile`을 만든다. 빌드 컨텍스트는 저장소 루트다 (`COPY backend/api/ /app/`). 8080에서 받는다.
2. `compose/local/.env`에서 `API_DOCKERFILE=backend/api/Dockerfile`로 바꾼다 (이 변경도 커밋).
3. `./sgd up` → `curl http://localhost:8000/api/health`
4. `./sgd test` → `test_api_contract`가 skip에서 **통과**로 바뀌면 M1 API 완료.

IDE에서 직접 실행할 때: `./sgd up --dev-api` → Caddy가 내 PC의 8080으로 보낸다. IDE 실행 구성에 `.env.active`를 환경변수로 불러온다. 브라우저는 항상 `http://localhost:8000`(CloudFront 대역)으로 접속한다. 웹과 API가 같은 주소라 CORS 설정이 필요 없다.

## M1 할 일 (11/5)

- [x] `GET /api/health` → 200 `{"status":"ok"}` (DB가 없어도 200)
- [x] `GET /api/version` → `{"version": APP_VERSION}`
- [x] `GET /api/installations` → `Authorization: Bearer <ADMIN_TOKEN>`이 맞을 때만, 설치와 repo 목록 (시연 기준 #6). 토큰 없음 401, 틀림 403, 테이블 없음/DB 끊김 503

구현: Python 3.13, FastAPI, psycopg 3 (`app.py`). 단위 테스트는 `python -m pytest backend/api/tests` (DB 불필요, CI `python-tests`).

## 11/4 구현 (관리자 통계, P0 일부)

| 경로 | 내용 |
| --- | --- |
| `GET /auth/github/login?next=` | GitHub 로그인 시작 (state는 서명 쿠키, 10분) |
| `GET /auth/github/callback` | 사용자 확인 → `users` upsert → `session` 쿠키(서명, 8시간). GitHub 사용자 토큰은 저장하지 않는다 |
| `POST /auth/logout` | `X-CSRF-Token` 필요 |
| `GET /api/me` | `user`, `teams`, `csrf_token`, `consent_required`(STUDENT만) |
| `GET /api/admin/overview` | 전체 합계, 최근 12주 주간 활동 (ADMIN/PROFESSOR) |
| `GET /api/admin/repos?status=` | 등록된 모든 저장소와 저장소별 Commit/PR/Issue/참여자/최근 활동 |
| `GET /api/admin/repos/{repo_id}` | 저장소 하나의 주간 활동, 참여자별, 최근 30건 |
| `GET/POST /api/admin/programs`, `PATCH /api/admin/programs/{id}` | 사업·프로그램 목록(ADMIN·PROFESSOR), 추가·수정(ADMIN, CSRF). 같은 연도·사업명·프로그램명은 409 |
| `PATCH /api/admin/repos/{repo_id}` | 저장소를 프로그램에 지정 `{"program_id": 3}` 또는 해제 `null` (ADMIN, CSRF). `/api/admin/repos?program_id=`로 거름 |
| `GET /api/programs` | 모집 중인 프로그램 (로그인한 사용자) |
| `POST /api/me/profile` | 회원가입 정보(이름·학번·학과, 동의) 저장 (CSRF). 학생은 이걸 넣어야 가입이 끝나고 내 저장소를 쓸 수 있다. 학번 중복은 409 |
| `GET /api/admin/users` | 가입한 사용자와 회원가입 정보 (ADMIN·PROFESSOR, 세션만). 개인정보라 로그·감사 기록·공개 화면에는 쓰지 않는다 |
| `POST /api/me/consent` | 수집·공개 범위 안내 동의 (CSRF). 학생은 동의해야 내 저장소를 바꿀 수 있다 |
| `GET /api/my/repos`, `PATCH /api/my/repos/{repo_id}` | 내 저장소 목록·통계, 모집 중인 프로그램 지정 (CSRF). 로그인할 때 GitHub에서 확인한 접근 가능 저장소(user_repos)만 |
| `GET /api/admin/audit` | 감사 기록 최근 200건 (ADMIN). 프로그램 추가·수정, 저장소 지정이 남는다 |

- GitHub App 설치 정리: `./sgd app list`(설치된 계정 목록), `./sgd app uninstall <번호>`(App 소유자 권한으로 그 설치 삭제, 계정 이름을 입력해 확인).
  App 키는 SSM `github-app-key`에서 읽어 메모리에서만 쓴다. 지우면 installation.deleted 이벤트로 저장소가 '제외됨'이 된다
- 관리자 지정: `./sgd admin add <github-login> [--target aws]` (로그인 전에 지정해도 된다). 목록 `sgd admin list`, 해제 `sgd admin remove`
- 관리자 API는 M1 관리자 토큰(`Authorization: Bearer`)으로도 조회할 수 있다 (점검용)
- 로그인에는 `GITHUB_CLIENT_SECRET`(SSM `github-client-secret`)이 있어야 한다. 없으면 `/auth/github/login`이 503
- 로그인 실패 원인은 api 로그의 `github login failed`/`github login error`에 GitHub 오류 코드로만 남는다 (code·토큰·secret은 남기지 않음).
  `incorrect_client_credentials` = SSM client secret이 틀림, `redirect_uri_mismatch` = App의 Callback URL이 `PUBLIC_BASE_URL/auth/github/callback`과 다름,
  `bad_verification_code` = code 만료·재사용. 웹은 `/?login=failed`(실패), `/?login=cancelled`(사용자가 취소)를 안내로 보여 준다
- App 설정 "Request user authorization (OAuth) during installation"이 켜져 있어 설치 직후 state 없이 callback으로 오면 로그인하지 않고 `/install/complete`로 보낸다
- PROFESSOR는 `/admin`(통계)만 볼 수 있다. 나머지 `/admin/*` 관리 화면은 ADMIN만
- 참여자 로그인: 홈 헤더의 "GitHub 로그인" → `/my/repos`. 로그인할 때 사용자 토큰으로 `GET /user/installations`,
  `/user/installations/{id}/repositories`를 읽어 접근 가능한 저장소를 `user_repos`에 저장한다 (토큰은 저장 안 함). 목록을 바꾸려면 다시 로그인
- **운영자 로그인 주소는 `/oz-7k2m9x`** (web `ADMIN_ENTRY`). 메뉴와 공개 화면에는 로그인 버튼이 없고, 운영자가 아닌 사람에게는 `/admin`도 "페이지를 찾을 수 없습니다"로 보인다.
  주소를 숨기는 것은 노출을 줄이는 것뿐이고 실제 권한은 서버가 `users.role`로 확인한다. 주소를 바꾸려면 `web/src/App.jsx`의 `ADMIN_ENTRY`만 고치면 된다
- 로그인할 때 GitHub 계정 선택 화면이 뜬다 (`prompt=select_account`). 다른 GitHub 계정으로 로그인하려면 운영자 로그인 화면의 "다른 계정으로 로그인"을 누른다.
  로그인에 실패하거나 취소하면 로그인을 시작한 화면으로 `?login=failed|cancelled`를 붙여 돌려보낸다

## P0 (11/19) 주의할 것

- OAuth callback: `{PUBLIC_BASE_URL}/auth/github/callback`. 로컬은 `http://localhost:8000/auth/github/callback` → 개발용 GitHub App에 등록 ([docs/runbook/github-app.md](../../docs/runbook/github-app.md))
- 세션 쿠키 `HttpOnly; Secure; SameSite=Lax; Path=/`, Domain 없음. 사용자 토큰은 서버 세션에만 암호화 저장(TTL 8시간), 로그 금지
- repo 등록(T9): 복귀 URL의 `installation_id`를 믿지 말고 사용자 토큰으로 `GET /user/installations`, `GET /user/installations/{id}/repositories` 확인, push 권한 이상만
- 타 팀 프로젝트 조회는 403 (T11). 관리자 행위는 `audit_logs`
- **App 키 없음**: api는 사용자 토큰으로만 GitHub를 호출한다. AWS 자격증명도 없다 ([결정 0002](../../docs/decisions/0002-container-credentials.md))
- 계약에 없는 **프로젝트 생성 API**를 먼저 제안해야 한다 ([docs/contracts/README.md](../../docs/contracts/README.md) 확인 필요 항목)

## 개발용 GitHub 값

`.sgd/local/github.env`(sgd가 빈 템플릿을 만듦, 커밋 안 됨)에 개발용 App의 `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`을 넣고 `./sgd up`. 운영 App의 secret은 쓰지 않는다.

## 배포

`git tag v0.1.0 && git push origin v0.1.0` → CI가 `ghcr.io/onezero-gdgoc-dju/student-github-dashboard-api:v0.1.0`을 만든다 → A가 `sgd aws deploy --version v0.1.0`. 상세: [docs/runbook/deploy.md](../../docs/runbook/deploy.md)
