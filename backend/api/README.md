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
- 관리자 지정: `./sgd admin add <github-login> [--target aws]` (로그인 전에 지정해도 된다). 목록 `sgd admin list`, 해제 `sgd admin remove`,
  가입 정보 삭제 `sgd admin delete <github-login>` (직위·이름·학번·학과·내 저장소 지정을 지움. 감사 기록은 작업자만 비우고 남김,
  관리자가 한 명도 남지 않으면 거부. 다시 로그인하면 새로 가입)
- 관리자 API는 M1 관리자 토큰(`Authorization: Bearer`)으로도 조회할 수 있다 (점검용)
- 로그인에는 `GITHUB_CLIENT_SECRET`(SSM `github-client-secret`)이 있어야 한다. 없으면 `/auth/github/login`이 503
- 로그인 실패 원인은 api 로그의 `github login failed`/`github login error`에 GitHub 오류 코드로만 남는다 (code·토큰·secret은 남기지 않음).
  `incorrect_client_credentials` = SSM client secret이 틀림, `redirect_uri_mismatch` = App의 Callback URL이 `PUBLIC_BASE_URL/auth/github/callback`과 다름,
  `bad_verification_code` = code 만료·재사용. 웹은 `/?login=failed`(실패), `/?login=cancelled`(사용자가 취소)를 안내로 보여 준다
- App 설정 "Request user authorization (OAuth) during installation"이 켜져 있어 설치 직후 state 없이 callback으로 오면 로그인하지 않고 `/install/complete`로 보낸다
- 참여자 로그인: 홈 헤더의 "GitHub 로그인" → `/my/repos`. 로그인할 때 사용자 토큰으로 `GET /user/installations`,
  `/user/installations/{id}/repositories`를 읽어 접근 가능한 저장소를 `user_repos`에 저장한다 (토큰은 저장 안 함). 목록을 바꾸려면 다시 로그인
- GitHub 로그인 때 계정 선택 화면이 뜬다 (`prompt=select_account`). 실패하거나 취소하면 로그인을 시작한 화면으로 `?login=failed|cancelled`를 붙여 돌려보낸다

## 직위와 운영자 ID 계정 (11/4)

| 직위 | 계정 | 할 수 있는 것 |
| --- | --- | --- |
| 최고관리자 SUPER_ADMIN | ID 계정만 (`sgd admin bootstrap`) | 전부 + 운영자 ID 계정 관리(만들기, 임시 비밀번호 재발급, OTP 초기화, 비활성화, 사용 기한, 삭제) |
| 관리자 ADMIN (사업단) | ID 계정 또는 승급한 GitHub 계정 | 통계·참여자·프로그램·저장소 지정 + GitHub 계정 직위 변경(관리자까지)·가입 정보 수정 + 감사 기록 |
| 교수 PROFESSOR | ID 계정 또는 승급한 GitHub 계정 | 통계·참여자·프로그램·저장소 지정 (직위 변경, 감사 기록 불가) |
| 학생 STUDENT | GitHub (가입 때 선택) | 내 저장소 프로그램 지정 |
| 일반 GUEST | GitHub (가입 때 선택, 새 계정 기본값) | 공개 화면만. 교수는 일반으로 가입한 뒤 관리자가 교수로 올린다 |

- **운영자 로그인 주소 `/oz-7k2m9x`** (web `ADMIN_ENTRY`, 메뉴에 없음): ID/PW → 임시 비밀번호면 변경 강제 → OTP(TOTP) 등록 또는 입력 → 로그인.
  주소를 숨기는 것은 노출을 줄이는 것뿐이고 실제 권한은 서버가 확인한다
- **첫 최고관리자**: `.\sgd.cmd admin bootstrap <id> --target aws` → 임시 비밀번호가 한 번만 보인다 (72시간 안에 로그인, 바로 변경 + OTP 등록).
  잠겼거나 OTP 기기를 잃으면 `.\sgd.cmd admin reset <id> --target aws` (새 임시 비밀번호, OTP·잠금·세션 초기화. 비활성 계정은 다시 켜지 않고 사용 기한도 그대로다: 경고만 보여 준다)
- **참여자 정보 수정** `PATCH /api/admin/users/{id}` (최고관리자·관리자, CSRF): 직위·이름·학과·학번을 한 번에 (보낸 키만, 지금 값과 같으면 그대로). `student_id: null`이면 학번을 지운다.
  최고관리자 계정은 못 고치고 자기 직위는 못 바꾼다 (목록의 `role_options`, `profile_editable`). 학번 중복은 409. 응답은 목록 한 행과 같은 모양 `{"item": ...}`.
  감사 기록 `PROFILE_EDITED user:<id> name,student_id`처럼 고친 항목 이름만 남긴다
- **운영자 ID 계정 사용 기한**: 만들거나 바꿀 때 `expires_on`(마지막 사용일, 한국 시간, 오늘부터 3년 안). 그다음 날 0시부터 로그인할 수 없고 쓰던 세션도 끝난다
  (`operator_credentials.expires_at`, V8). 기한이 지난 계정의 로그인 실패는 비활성 계정과 같은 401이고 시도 횟수도 세지 않는다. 날짜를 늘리면 다시 쓸 수 있고 `null`이면 기한 없음. 최고관리자 계정은 기한이 없다
- **운영자 ID 계정 삭제** `DELETE /api/admin/operators/{id}` (최고관리자, 자기 자신·최고관리자 계정 제외): 로그인 정보와 세션을 지운다.
  users 행은 감사 기록이 가리키므로 빈 행(직위 GUEST, login `deleted:<id>`, 이름 없음)으로 남긴다: 로그인할 수 없고 어느 목록에도 안 보인다.
  지운 ID는 감사 기록 `OPERATOR_DELETED operator:<id> username:<ID>`에 남고, 같은 ID로 새 계정을 만들 수 있다
- **보안**: 비밀번호는 scrypt 해시만 저장, 규칙(12자 이상, 문자 3종류 이상, ID 포함 금지, 같은 문자 4번 연속 금지, 흔한 비밀번호 금지).
  - 잠금: 비밀번호를 연속 5번 틀리면 15분 잠금. OTP는 따로 세어 연속 5번 틀리면 잠금이고, **비밀번호가 맞아도 OTP 횟수는 줄지 않는다**
    (OTP까지 모두 맞아야 0). 시도는 확인하기 전에 먼저 세므로(원자적) 동시에 보내도 한도를 넘지 못한다
  - 잠겨도 응답은 틀렸을 때와 같은 401이다 (잠김·ID 유무·비밀번호가 맞았는지 드러내지 않음, 잠긴 동안에는 진짜 비밀번호와 비교하지 않음).
    잠금은 새 로그인만 막는다: 이미 로그인해 쓰고 있는 세션은 끝내지 않는다 (ID만 아는 사람이 쫓아낼 수 없게)
  - IP 제한: 한 IP에서 15분 동안 20번 넘게 시도하면 429. IP는 CloudFront가 붙이는 `CloudFront-Viewer-Address`로 본다
    (API 경로의 origin request policy가 `AllViewerAndCloudFrontHeaders-2022-06`이어야 한다. IPv6는 /64 단위)
  - 세션은 서버에 저장(쿠키 `admin_session`, DB에는 SHA-256만), 30분 무활동·8시간이면 끝, 로그인 단계 세션은 15분.
    로그아웃·처음부터 다시·비밀번호 변경·비활성화·직위 변경·계정 삭제 때 즉시 무효, 사용 기한이 지나면 그 시각부터 무효
  - OTP: 같은 코드 재사용 불가(동시 요청 포함), 등록이 끝난 비밀키는 다시 보여 주지 않고, 등록 전 키는 로그인마다 새로 만든다.
    OTP 초기화는 임시 비밀번호도 새로 발급한다 (옛 비밀번호를 아는 사람이 먼저 새 OTP를 등록하지 못하게)
  - OTP 비밀키는 `SESSION_SECRET`에서 만든 키로 암호화한다 → **`SESSION_SECRET`을 바꾸면 모든 운영자가 OTP를 다시 등록해야 한다** (`sgd admin reset` 또는 최고관리자의 OTP 초기화)
  - 해시 계산은 동시에 4개까지만 (요청이 몰려도 메모리를 다 쓰지 않게)
- GitHub 계정을 관리자·교수로 올리면 그 사람은 GitHub 로그인으로 들어온다 (ID/PW·OTP를 거치지 않음). 올리기 전에 GitHub 2단계 인증을 켜게 한다
- 로그인 성공·실패, 잠금, 비밀번호 변경, OTP 등록, 계정 생성·변경·삭제, 직위 변경, 참여자 정보 수정은 감사 기록에 남는다
  (비밀번호·OTP·이름·학번은 남기지 않음. 없는 ID로 로그인하면 입력한 ID 대신 `unknown_id`로 남긴다: ID 칸에 비밀번호를 넣는 실수가 있어서)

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
