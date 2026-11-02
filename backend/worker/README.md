# worker (B: 수집 백엔드)

SQS에서 이벤트를 꺼내 S3 원본을 읽고 RDS에 멱등 upsert한다. 언어/프레임워크는 B가 정한다. 이 폴더에 코드와 `Dockerfile`을 두면 로컬과 AWS에 그대로 올라간다.

## 먼저 읽을 것

| 문서 | 내용 |
| --- | --- |
| [docs/contracts/runtime.md](../../docs/contracts/runtime.md) | **컨테이너 계약**: 환경변수, App 키 파일, SQS 처리 규칙, 마이그레이션 시점 |
| [docs/contracts/sqs-message.schema.json](../../docs/contracts/sqs-message.schema.json) | 큐 메시지 (7-1) |
| [docs/contracts/db-schema.sql](../../docs/contracts/db-schema.sql) | DB 스키마 (7-2). 마이그레이션 결과가 이것과 같아야 한다 |
| [docs/contracts/public/](../../docs/contracts/public/) | 공개 JSON 스키마 (7-3, P1) |
| 명세 6-1, 7장, 9장 | 이벤트별 처리 규칙, 개인정보 |
| [fixtures/](../../fixtures/) | 샘플 payload |

## 시작하기 (AWS 없이)

```bash
./sgd up                                 # 전체 로컬 스택 (지금은 stub worker가 큐를 비움)
```
1. `backend/worker/Dockerfile`을 만든다. 빌드 컨텍스트는 저장소 루트다 (`COPY backend/worker/ /app/`).
2. `compose/local/.env`에서 `WORKER_DOCKERFILE=backend/worker/Dockerfile`로 바꾼다 (이 변경도 커밋).
3. `./sgd up` → `./sgd send installation.created` → `./sgd logs worker -f`
4. `./sgd test` → `test_pipeline_db`(시연 기준 #3~#5, T2, T5)가 skip에서 **통과**로 바뀌면 M1 완료.

IDE에서 직접 실행할 때: `./sgd up --dev-worker`(컨테이너 worker 제외) → IDE 실행 구성에 저장소 루트의 `.env.active`를 환경변수로 불러온다. DB는 `localhost:5432`, 큐/S3는 `localhost:4566`(moto).

## M1 할 일 (11/5)

- [ ] 마이그레이션: `backend/migrations/`에 M1 테이블 3개. worker 기동 시 적용 ([migrations/README.md](../migrations/README.md))
- [ ] SQS 롱 폴링 루프 (`WaitTimeSeconds=20`, 최대 10건), 처리 후에만 `DeleteMessage`
- [ ] `processed_deliveries`로 중복 차단 (같은 `delivery_id`는 한 번만 반영, 트랜잭션 안에서)
- [ ] `installation.created` → installations ACTIVE upsert + repos LINKED upsert
- [ ] `installation_repositories.added/removed` → repos LINKED/UNLINKED (설치 행이 없으면 payload의 installation으로 먼저 upsert: 순서 뒤바뀜 대비)
- [ ] `installation.deleted` → REMOVED + `removed_at`, `suspend/unsuspend` → SUSPENDED/ACTIVE
- [ ] push, pull_request, issues → `IGNORED`로 기록하고 메시지 삭제 (처리는 P0)
- [ ] `repositories_selection=all`이면 설치 토큰으로 `GET /installation/repositories` (App 키 필요 → 키가 없으면 로그 남기고 건너뜀)
- [ ] `/run/secrets/github-app-key`가 PEM이 아니면(`CHANGE_ME`) App 연동만 끄고 정상 동작
- [ ] 커밋 이메일 등 개인정보를 DB와 로그에 남기지 않는다

## P0/P1

- P0: push/PR/issue → `activities` upsert (`UNIQUE(repo_id, kind, ref)`, 커밋 제목은 첫 줄만), T3, T5, T6
- P1: backfill/reconcile (T10), 공개 스냅샷 `WEB_BUCKET`의 `data/public/{summary,weekly,teams}.json` (업로드 전에 스키마 검증, T8)
- P1: 관리자 파이프라인 화면용 큐/DLQ 수치를 DB에 기록 (api는 AWS에 접근 못 함, [결정 0002](../../docs/decisions/0002-container-credentials.md))

## AWS 권한 (EC2 역할, 명세 9장)

SQS 수신/삭제/가시성 변경/속성 조회, S3 raw 읽기, S3 web `data/public/*` 쓰기/삭제. **그 외는 없다**: 큐에 메시지를 넣거나(SendMessage) raw에 쓰는 권한이 없으므로 reconcile/backfill을 큐로 돌리려면 A에게 권한 추가 PR을 요청한다.

## 배포

`git tag v0.1.0 && git push origin v0.1.0` → CI가 `ghcr.io/onezero-gdgoc-dju/student-github-dashboard-worker:v0.1.0`을 만든다 → A가 `sgd aws deploy --version v0.1.0`. 상세: [docs/runbook/deploy.md](../../docs/runbook/deploy.md)
