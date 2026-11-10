# 컨테이너 실행 계약 (A ↔ B, C)

api(C)와 worker(B) 이미지가 지켜야 할 약속이다. 이 약속을 지키면 **같은 이미지가 로컬(`sgd up`)과 AWS(EC2)에서 설정 변경 없이 동작**한다. 바꾸려면 3인 승인 PR.

## 이미지

| | api (C) | worker (B) |
| --- | --- | --- |
| Dockerfile | `backend/api/Dockerfile` | `backend/worker/Dockerfile` |
| 빌드 컨텍스트 | **저장소 루트** (`COPY backend/api/ ...`, 공통 코드는 `backend/common/`) | 같음 |
| 플랫폼 | `linux/amd64` (EC2 t3.small) | 같음 |
| 운영 이미지 | `ghcr.io/onezero-gdgoc-dju/student-github-dashboard-api:<버전>` | `...-worker:<버전>` |
| 포트 | **8080** (외부 비공개, Caddy만 접근) | 없음 |
| 로그 | stdout/stderr (JSON 한 줄 권장). 파일로 쓰지 않는다 | 같음 |
| 종료 | SIGTERM을 받으면 30초 안에 정리 후 종료 | 처리 중 메시지는 마치거나 삭제하지 않고 종료 (가시성 타임아웃 후 재전달) |
| 메모리 | EC2 2GB에 caddy+api+worker가 같이 뜬다. JVM이면 `-XX:MaxRAMPercentage` 대신 `-Xmx512m` 정도로 상한을 둔다 | 같음 |

- 이미지에 비밀값, `.env`, `.pem`을 넣지 않는다 (GHCR 공개 이미지, 명세 10장).
- 버전 태그는 `vMAJOR.MINOR.PATCH`(예: `v0.1.0`). git 태그를 push하면 CI가 빌드한다 (`.github/workflows/images.yml`).

## 필수 응답 (api)

| 경로 | 응답 |
| --- | --- |
| `GET /api/health` | 200 `{"status":"ok"}` — DB가 끊겨도 프로세스가 살아 있으면 200 (배포 확인용) |
| `GET /api/version` | 200 `{"version":"<APP_VERSION>"}` (T4) |

그 외 경로는 [openapi.yaml](openapi.yaml).

## 환경변수

이름은 로컬과 AWS가 같고 값만 다르다. **설정을 코드나 설정 파일에 하드코딩하지 않는다.**

| 변수 | api | worker | 로컬 값 | AWS 값 (주입 주체) |
| --- | :-: | :-: | --- | --- |
| `APP_VERSION` | ✔ | ✔ | `v0.0.0-local` | 이미지 태그 (Terraform `app_version`) |
| `DB_HOST` `DB_PORT` `DB_NAME` `DB_USER` | ✔ | ✔ | `postgres` `5432` `dashboard` `dashboard` | RDS 엔드포인트 |
| `DB_PASSWORD` | ✔ | ✔ | `local-db-password` | SSM `db-password` |
| `DB_SSLMODE` | ✔ | ✔ | `disable` | `require` (RDS는 SSL 강제) |
| `PUBLIC_BASE_URL` | ✔ | | `http://localhost:8000` | `https://xxxx.cloudfront.net` (OAuth redirect_uri, 링크 생성용) |
| `SESSION_SECRET` | ✔ | | 로컬 고정값 | SSM `session-secret` |
| `ADMIN_TOKEN` | ✔ | | `local-admin-token` | SSM `admin-token` (M1 임시, P0에서 제거 가능) |
| `GITHUB_CLIENT_ID` | ✔ | | `.sgd/local/github.env` | Terraform `github_client_id` |
| `GITHUB_CLIENT_SECRET` | ✔ | | `.sgd/local/github.env` | SSM `github-client-secret` |
| `GITHUB_APP_ID` | | ✔ | `.sgd/local/github.env` | Terraform `github_app_id` |
| `GITHUB_APP_PRIVATE_KEY_FILE` | | ✔ | `/run/secrets/github-app-key` | 같음 (SSM `github-app-key`를 파일로 마운트) |
| `BACKFILL_DAYS` | | (선택) | 없음 (전체 기록) | 없음 (전체 기록). 숫자를 주면 최근 N일만 과거 활동을 가져온다 |
| `BACKFILL` | | (선택) | 없음 (켜짐) | 없음 (켜짐). `off`면 과거 활동을 가져오지 않는다 (긴급 정지: deploy.tf app_env에 넣고 배포) |
| `RECONCILE_HOURS` | | (선택) | 없음 (6) | 없음 (6). 정기 reconcile 간격(시간, 최대 168). `0`이면 정기 실행을 끄고 관리자 요청만 실행 |
| `RECONCILE_DAYS` | | (선택) | 없음 (7) | 없음 (7). reconcile이 다시 읽는 최근 기간(일, 1~30) |
| `AWS_REGION` | | ✔ | `ap-northeast-2` | `ap-northeast-2` |
| `QUEUE_URL` | | ✔ | moto 큐 주소 | SQS `student-github-dashboard-events` |
| `RAW_BUCKET` | | ✔ | `student-github-dashboard-raw-events` | 같음 |
| `WEB_BUCKET` | | ✔ | `student-github-dashboard-web` | 같음 (공개 JSON `data/public/*.json` 업로드) |
| `AWS_ENDPOINT_URL` | | (자동) | `http://moto:5000` | **없음** |

- **AWS 접속**: SDK 기본 자격증명 체인을 그대로 쓴다. 코드에 키, endpoint, 리전 문자열을 넣지 않는다. 최근 AWS SDK(Java v2, boto3, JS v3 등. 2024년 이후 버전)는 `AWS_ENDPOINT_URL`을 자동으로 읽어 로컬에서는 moto로, AWS에서는 실제 서비스로 간다. 운영 자격증명은 EC2 역할(IMDSv2)에서 온다.
- **App 키는 파일로 받는다.** PEM 여러 줄을 환경변수로 옮기다 깨지는 문제를 피하고, worker에만 마운트하기 위해서다.
- 값이 비어 있는 `GITHUB_*`는 "GitHub 연동 비활성"으로 처리하고 프로세스는 정상 기동한다 (로컬에서 App 없이 개발 가능해야 함).

## 권한 경계 (명세 9장, [결정 0002](../decisions/0002-container-credentials.md))

| | api | worker |
| --- | --- | --- |
| AWS 자격증명 | **없음** (EC2에서 IMDS 접근 차단) | EC2 역할 (SQS 수신/삭제, S3 raw 읽기, S3 web `data/public/*` 쓰기) |
| GitHub 호출 | 사용자 토큰으로만 | App JWT / 설치 토큰 |
| App 키 | 접근 불가 | 파일로 주입 |
| DB | 읽기/쓰기 | 읽기/쓰기 |

api는 AWS를 직접 부르지 않는다. 큐 상태 표시나 reconcile 요청처럼 AWS가 필요한 일은 DB를 통해 worker에게 넘긴다.

## SQS 처리 규칙 (worker)

- 롱 폴링 20초(`WaitTimeSeconds=20`), 한 번에 최대 10건. 가시성 타임아웃 60초 안에 처리하거나 연장한다.
- 메시지 형식은 [sqs-message.schema.json](sqs-message.schema.json). 원본은 `RAW_BUCKET`의 `s3_key`에서 읽는다.
- **처리를 DB에 커밋한 뒤에만** 메시지를 삭제한다. 실패하면 삭제하지 않는다 → 5회 실패 시 DLQ (알람).
- 같은 `delivery_id`는 한 번만 반영한다 (`processed_deliveries`). 표준 큐는 중복/순서 뒤바뀜이 있다.
- 처리 대상이 아닌 이벤트도 `processed_deliveries`에 `IGNORED`로 남기고 메시지를 삭제한다.

## DB 마이그레이션

- 마이그레이션 파일은 `backend/migrations/`에 둔다 (B 소유). 결과 스키마는 [db-schema.sql](db-schema.sql)과 같아야 한다.
- **worker가 기동할 때 적용**한다 (api는 적용하지 않음). 그래서 api는 worker보다 늦게 뜨거나, 테이블이 없을 때도 `/api/health`는 200이어야 한다.
