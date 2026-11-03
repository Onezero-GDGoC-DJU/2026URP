# 개발 환경: 로컬(Docker) ↔ AWS

필요한 것은 **Docker Desktop 하나**다. Python, Terraform, AWS CLI는 `sgd`가 컨테이너 안에서 실행하므로 설치하지 않아도 된다.

## 빠른 시작

| | macOS / Linux / Git Bash | Windows (PowerShell, cmd) |
| --- | --- | --- |
| 메뉴 | `./sgd` | `sgd` 또는 탐색기에서 `sgd.cmd` 더블클릭 |
| 로컬 전체 기동 | `./sgd use local` → `./sgd up` | `sgd use local` → `sgd up` |
| 테스트 | `./sgd test` | `sgd test` |
| AWS로 전환 | `./sgd use aws` → `./sgd up` | `sgd use aws` → `sgd up` |

`sgd use`로 정한 대상이 저장되어, 이후 `up`, `test`, `send`, `status`가 그 대상으로 동작한다. 한 번만 다른 대상으로 실행하려면 `--target aws`처럼 붙인다.

## 명령

```
sgd up                      local: 전체 스택 기동 / aws: 초기 세팅 자동 (아래 참고)
sgd up --dev-api            api는 컨테이너 대신 내 PC(IDE, 8080)의 것을 사용 (--dev-worker도 있음)
sgd status                  상태
sgd test [unit|e2e|all]     테스트. -k 이름으로 골라 실행
sgd send <fixture>          샘플 이벤트 전송 (--bad-signature, --delivery <id>)
sgd check m1                M1 시연 기준(명세 6-2) 점검 + 증빙 표 (--installation <id>: 실제 설치 확인)
sgd logs [서비스] [-f]       로컬 로그 (ingest, worker, api, caddy, edge, moto, postgres)
sgd down [-v]               로컬 종료 (-v: DB 데이터 삭제)
sgd web deploy [폴더]        SPA 빌드(기본 web/dist)를 S3 web에 올림 → http://localhost:8000
sgd db contract|reset|psql  로컬 DB: 계약 스키마로 테이블 생성 / 비우기 / 접속
sgd aws login | secret | show | deploy
```

## 로컬 구성 (AWS 대응)

```
사용자 ─▶ edge :8000 ─┬─ /api/*, /auth/* ─▶ caddy :8088 ─▶ api
         (CloudFront) │                     (EC2, X-Origin-Verify 검사)
                      └─ 그 외 ─────────────▶ S3 web (SPA, 공개 JSON)
GitHub ─▶ ingest :9000 ─▶ moto :4566 (S3 raw, SQS+DLQ, SSM) ─▶ worker ─▶ postgres :5432
          (API GW + Lambda)                                      (EC2)      (RDS)
```

| 서비스 | AWS | 로컬 구현 |
| --- | --- | --- |
| edge | CloudFront | 경로 규칙과 헤더 추가를 흉내 낸 프록시 |
| caddy | EC2의 Caddy | **운영과 같은 Caddyfile** (`compose/caddy/`) |
| api | EC2 API 컨테이너 (C) | 지금은 stub (`/api/health`, `/api/version`만). AWS 자격증명 없음 (운영과 같음) |
| worker | EC2 워커 컨테이너 (B) | 실제 M1 워커: 마이그레이션 → 설치 이벤트 멱등 저장. App 키는 `/run/secrets/github-app-key` |
| ingest | API Gateway + Lambda | **운영과 같은 `handler.py`** |
| moto | S3, SQS, SSM | 오픈소스 AWS 에뮬레이터 (가입 불필요) |
| postgres | RDS PostgreSQL | `postgres:17` |

### stub을 실제 코드로 교체 (B, C)
`backend/worker/Dockerfile`(또는 `backend/api/Dockerfile`)을 만들고, `compose/local/.env`에서 경로를 바꾼다.
```
WORKER_DOCKERFILE=backend/worker/Dockerfile
API_DOCKERFILE=backend/api/Dockerfile
```
빌드 컨텍스트는 저장소 루트다. 다음 `sgd up`부터 실제 코드가 올라간다. 컨테이너가 지킬 약속(포트, 환경변수, 권한)은 [docs/contracts/runtime.md](../../docs/contracts/runtime.md).

### 개발용 GitHub App 값
`sgd up`이 `.sgd/local/github.env`(App ID, Client ID, Client secret)와 `.sgd/local/github-app-key.pem`을 빈 값으로 만든다. 개발용 App을 만들었다면 값을 채우고 `sgd up`을 다시 실행한다. 둘 다 커밋되지 않는다. 비어 있어도 GitHub 연동 외 기능은 동작해야 한다.

### IDE에서 직접 실행할 때
`sgd use local`(또는 `aws`)를 실행하면 저장소 루트에 `.env.active`가 생긴다. IDE 실행 구성에서 이 파일을 환경변수로 불러오면 된다. 컨테이너판을 빼려면 `sgd up --dev-api`나 `--dev-worker`를 쓴다.

| 환경변수 | 로컬 값 | 비고 |
| --- | --- | --- |
| `AWS_ENDPOINT_URL` | `http://localhost:4566` | AWS에서는 없음. SDK가 자동 인식하므로 코드에 쓰지 않는다 |
| `QUEUE_URL`, `RAW_BUCKET`, `WEB_BUCKET` | moto 주소 | AWS 값은 `sgd use aws`가 자동으로 찾아 넣는다 |
| `DB_HOST/PORT/NAME/USER/PASSWORD`, `DB_SSLMODE` | `localhost`, `disable` | 운영 RDS는 SSL 강제 → `DB_SSLMODE=require` |
| `APP_VERSION`, `ADMIN_TOKEN`, `SESSION_SECRET`, `PUBLIC_BASE_URL` | 로컬 값 | `/api/version`, 임시 관리자 토큰, 세션, OAuth 주소 |
| `GITHUB_*` | `.sgd/local/github.env` 값 | App 키는 `GITHUB_APP_PRIVATE_KEY_FILE` 경로의 파일 |

전체 목록: [docs/contracts/runtime.md](../../docs/contracts/runtime.md)

## AWS 초기 세팅 (`sgd up`, 대상 aws)
아무것도 없는 계정에서도 한 번에 세팅된다. 여러 번 실행해도 안전하다.
1. 자격증명 확인 (없으면 `sgd aws login`, 루트 계정 키면 중단)
2. Terraform state 버킷 생성 (`student-github-dashboard-tfstate-<계정ID>`)
3. 알림 이메일 입력 (최초 1회)
4. 처음 한 번: 수신부(cost, secrets, ingest)를 먼저 apply → 비밀값 중 생성 가능한 것을 랜덤 생성 (값은 출력하지 않음)
5. 전체 `terraform plan` → **과금 위험 자원 검사(T15)** → 확인 후 `apply` (VPC, RDS, EC2, CloudFront, 배포 번들)

배포와 운영: [docs/runbook/deploy.md](../../docs/runbook/deploy.md)

상세: [infra/bootstrap/README.md](../../infra/bootstrap/README.md)

## 테스트

| 묶음 | 내용 | local | aws |
| --- | --- | --- | --- |
| unit | 수신 핸들러, plan 금지 자원 검사 | ✔ | ✔ (AWS 접속 안 함) |
| e2e `test_ingest` | T1, T7, 변조 본문, ping, 재전송, DLQ 0 | ✔ | ✔ |
| e2e `test_pipeline_db` | 시연 기준 #3~#5, T2, T5 (명세 7-2 컬럼 기준) | M1 테이블이 생기면 자동 실행 | RDS 직접 접속 불가로 skip |
| e2e `test_edge` | CloudFront → Caddy → api, SPA, X-Origin-Verify | ✔ | CloudFront 적용 후 |
| e2e `test_api_contract` | M1 API(#6), 공개 JSON 스키마/개인정보(T8) | 실제 api, 공개 JSON이 생기면 자동 실행 | ✔ |
| contracts | `docs/contracts/` 문법, 수신 메시지 ↔ 계약 | ✔ | ✔ |

DB 테스트는 테이블이 없으면 "워커/마이그레이션(B) 구현 후 통과 대상"으로 skip된다. 명세 7-2 계약대로 구현하면 그대로 통과해야 한다.

## 운영과 다른 점 (로컬에서 통과해도 AWS에서 깨질 수 있는 것)

| 항목 | 로컬 | AWS | 대응 |
| --- | --- | --- | --- |
| SQS 전달 | 1번씩, 순서대로 | 표준 큐는 **중복 전달, 순서 뒤바뀜 가능** | 워커는 `delivery_id`로 중복 제거하고 순서와 무관하게 처리 |
| IAM | 검사 없음 | 역할별 최소 권한 (명세 9장) | 권한 누락은 AWS 배포 후에야 드러남 |
| 자격증명 | 고정 키 `test` | EC2/Lambda 역할 | 코드에 키나 endpoint를 넣지 않는다 |
| DB 접속 | SSL 없음 | RDS PostgreSQL은 기본 **SSL 강제** | `DB_SSLMODE` 환경변수 사용 |
| GitHub App 키 | `CHANGE_ME` | 실제 키 | App JWT가 필요한 기능은 개발용 키가 있어야 시험 가능 |
| 네트워크 | 모든 포트가 localhost에 열림 | 보안그룹으로 제한 | — |
| 진입점 | HTTP, 제한 없음 | HTTPS, 10 rps, Lambda 5초/256MB, Cold Start | T1의 10초 기준은 AWS에서 측정 |
| moto | 메모리 저장 (재시작하면 비워짐) | 영구 | `sgd up`을 다시 실행하면 다시 만든다 |

재현하지 않는 것: S3 수명주기/암호화, CloudWatch 로그·알람·SNS, Budgets, CloudFront 캐시, EC2 배포 과정(GHCR 이미지, SSM 주입, api의 IMDS 차단).
여기 있는 비밀값은 모두 로컬 전용이다. 운영 SSM에 같은 값을 넣지 않는다.

## 실제 GitHub webhook을 로컬로 받기 (선택)
```bash
docker compose -f compose/local/compose.yml --profile tunnel up -d tunnel
docker compose -f compose/local/compose.yml logs tunnel | grep trycloudflare.com
```
출력된 `https://xxxx.trycloudflare.com` 주소에 `/webhook`을 붙여 GitHub App의 Webhook URL로 넣고, secret은 로컬 값(`local-dev-webhook-secret-not-for-production`)으로 맞춘다. 주소는 재시작할 때마다 바뀐다. App의 Webhook URL은 하나뿐이므로 AWS와 동시에 쓰려면 개발용 App을 따로 만든다.
