# worker (B: 수집 백엔드)

SQS에서 이벤트를 꺼내 S3 원본을 읽고 PostgreSQL에 멱등 upsert한다. Python 3.13, boto3, psycopg 3으로 구현했다. 로컬과 AWS에서 같은 `Dockerfile`과 환경변수 계약을 사용한다.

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
./sgd use local
./sgd up
./sgd send installation.created
./sgd logs worker -f
./sgd test
```

Windows PowerShell에서는 `./sgd` 대신 `.\sgd.cmd`를 쓴다. Docker Desktop이 실행 중이어야 한다.
`compose/local/.env`는 실제 워커를 기본 선택한다. 빌드 컨텍스트는 저장소 루트이며, 기동 시 `backend/migrations/`를 적용한다.
`test_pipeline_db`(시연 기준 #3~#5, T2)가 skip 없이 통과하면 M1 저장 흐름을 확인한 것이다. `./sgd check m1`로 시연 기준 전체를 한 번에 볼 수 있다.
`GET /api/installations` 구현은 C 담당이며, API가 아직 stub이면 해당 API 테스트는 skip된다.

IDE에서 직접 실행할 때: `./sgd up --dev-worker`(컨테이너 worker 제외) → IDE 실행 구성에 저장소 루트의 `.env.active`를 환경변수로 불러온다. DB는 `localhost:5432`, 큐/S3는 `localhost:4566`(moto). 저장소 루트에서 아래 명령으로 시작한다.

```bash
python -m pip install -r backend/worker/requirements.txt
python -m backend.worker
```

## M1 할 일 (11/5)

- [x] 마이그레이션: `backend/migrations/`에 M1 테이블 3개. worker 기동 시 적용 ([migrations/README.md](../migrations/README.md))
- [x] SQS 롱 폴링 루프 (`WaitTimeSeconds=20`, 최대 10건), DB 커밋 후에만 `DeleteMessage`
- [x] `processed_deliveries`로 중복 차단 (동시 재전송도 같은 트랜잭션에서 한 번만 반영)
- [x] `installation.created` → installations ACTIVE upsert + repos LINKED upsert
- [x] `installation_repositories.added/removed` → repos LINKED/UNLINKED (설치 행이 없으면 먼저 upsert)
- [x] `installation.deleted` → REMOVED + `removed_at`, repos UNLINKED. `suspend/unsuspend` → SUSPENDED/ACTIVE
- [x] push, pull_request, issues → `IGNORED`로 기록하고 메시지 삭제 (처리는 P0)
- [x] `installation.repository_selection=all`이면 App JWT → 설치 토큰 → `GET /installation/repositories` 전체 페이지 조회
- [x] App ID/키가 없거나 PEM이 아니면(`CHANGE_ME`) App 연동만 끄고 정상 동작
- [x] 커밋 이메일 등 개인정보를 DB와 로그에 남기지 않는다

## 처리와 재시도

- `events.py`: 중복 delivery 선점, 설치별 DB 잠금, 설치/repo upsert, 처리 완료 기록을 하나의 트랜잭션으로 묶는다. 실패하면 전부 롤백한다. 실패 기록 때문에 재시도가 차단되지 않도록 일반 실패는 `processed_deliveries`에 남기지 않는다.
- `queue.py`: DB 커밋 후에만 ACK한다. 실패 시 삭제하지 않아 SQS 설정에 따라 재시도/DLQ로 이동한다. 배치 내 대기 중 메시지를 포함해 20초마다 가시성을 60초로 연장한다.
- 늦게 도착한 `created`는 기존 SUSPENDED/REMOVED 상태와 UNLINKED repo를 되돌리지 않는다. 삭제된 installation ID는 다시 활성화하지 않는다. 중복 upsert는 `team_id`와 `project_id`를 보존한다.
- SIGTERM/SIGINT 시 열린 트랜잭션을 정리하고 종료한다. 커밋 전에 중단된 메시지는 삭제되지 않으며, 커밋 직후 중단된 메시지는 재전달되어도 중복 반영되지 않는다.
- `all` 조회에 필요한 App 키가 없으면 경고를 남기고 payload의 repo만 저장한다. 전체 repo 수는 실제 App 키를 주입한 시연에서 확인해야 한다. 키가 정상인데 GitHub 요청이 실패하면 이벤트 전체를 재시도한다.
- 표준 큐의 임의 순서에서 모든 최신 상태를 판정하는 reconcile은 P1 범위다.

## 워커 테스트

`./sgd test`는 기존 전체 흐름 테스트를 실행한다. 워커 전용 테스트는 아래처럼 실행한다.

```bash
python -m pip install -r backend/worker/requirements.txt pytest
python -m pytest -v backend/worker/tests
```

실제 DB 테스트까지 실행하려면 테스트용 PostgreSQL의 DSN을 `WORKER_TEST_DB_DSN`에 설정한다. 테스트마다 임시 스키마를 만들고 정리하며, 운영 DB를 사용하지 않는다.
CI의 `worker` 작업은 이미지를 빌드하고 실제 Docker 스택을 실행한다. PostgreSQL 17에서 동시 중복 처리, 순서 뒤바뀜, 롤백/재시도, 전체 repo 조회, 마이그레이션 재기동과 수신 → S3/SQS → worker → DB 흐름, SIGTERM 종료를 검증한다.
실제 App 설치/AWS 시연의 역할별 준비와 확인 순서는 [M1 시연 runbook](../../docs/runbook/m1-demo.md)을 따른다.

```powershell
$env:WORKER_TEST_DB_DSN = 'postgresql://dashboard:local-db-password@localhost:5432/dashboard'
python -m pytest -v backend/worker/tests
```

## P0/P1

- P0: push/PR/issue → `activities` upsert (`UNIQUE(repo_id, kind, ref)`, 커밋 제목은 첫 줄만), T3, T5, T6
  - 11/4 구현 (`activities.py`, `V2__p0_tables.sql`). 태그 push·브랜치 삭제는 무시, PR은 merged가 최종 상태, 늦게 온 opened는 closed/merged를 되돌리지 않음, 이슈 삭제는 행 삭제
  - fixture: `push`, `pull_request.opened/closed`, `issues.opened/closed` (`./sgd send push`). 이메일과 여러 줄 커밋 메시지가 일부러 들어 있다
  - 완료 기준: `tests/e2e/test_activities_p0.py`가 skip에서 통과로 바뀐다. 워커가 push를 `IGNORED`로 기록하는 동안(M1)은 skip
  - LINKED가 아닌 repo의 이벤트는 저장하지 않는다 (수신부 e2e가 미등록 repo의 push를 보낸다)
- PR 리뷰와 병합 시각 (11/9, 공통 명세 C-3·C-4·D-5, `V9__reviews_merged_at.sql`)
  - `pull_request_review`의 submitted·edited·dismissed → `kind = 'REVIEW'`, `ref` = 리뷰 ID, `parent_ref` = PR 번호, 작성자 = review.user, 제목 NULL, 상태 소문자, `occurred_at` = 제출 시각. PENDING과 리뷰 본문은 저장하지 않는다. dismissed는 최종 상태
  - PR의 `merged_at`을 저장한다. 값이 없는 이벤트(늦게 온 opened 등)는 지우지 않는다
  - backfill도 PR마다 `/pulls/{번호}/reviews`를 읽어(최근 PR 300개) 같은 행을 만든다. V9를 적용하면 이미 끝난 backfill이 한 번 더 돈다 (과거 리뷰·병합 시각 채우기, 중복 없음)
  - fixture: `pull_request_review.submitted`
- P1 backfill (11/4 앞당김, `backfill.py`, `V3__backfill_jobs.sql`): App 설치 전 과거 활동을 가져온다
  - repo가 LINKED가 되면(이 기능 전부터 있던 repo 포함) `backfill_jobs`에 작업이 생기고, 큐가 비었을 때 15초씩 처리한다
  - GitHub API로 커밋(기본 브랜치 + 다른 브랜치 최대 30개), PR, PR 리뷰, 이슈를 읽어 webhook과 같은 규칙(`activities.upsert`)으로 저장. 큐와 S3 원본은 쓰지 않는다. 이메일·작성자 이름·본문은 저장하지 않는다
  - 기간 `BACKFILL_DAYS` (기본 0 = 전체 기록), 목록 하나당 최대 3,000건. App 키(`github-app-key`)가 없으면 꺼진다
  - '전체 저장소(all)'로 설치한 경우는 가져오지 않는다 (설치 이후 활동만 수집). 나중에 팀 저장소만 고르도록 바꾸면 그때 가져온다
  - 실패하면 10분×시도 횟수 뒤 다시, 5번째면 FAILED(하루 뒤 다시 대상). 저장소 자체가 없으면(404) 바로 FAILED.
    지워진 브랜치, PR·이슈를 끈 저장소는 그 부분만 건너뛴다. 이름이 바뀐 저장소는 GitHub이 알려 주는 새 이름으로 읽는다
  - 포크한 저장소는 포크한 시점 이후 커밋만 (원본 프로젝트 기록 제외). 목록 상한에 걸리면 DONE + last_error='truncated'
  - 별도 스레드에서 돈다 (큰 저장소를 읽는 동안에도 webhook 처리는 계속). 긴급 정지: `BACKFILL=off`
    (deploy.tf app_env에 넣고 배포). V3 적용 뒤 worker 이미지를 V3 이전으로 되돌리면 마이그레이션 확인에서 멈춘다
  - 로그: `backfill_finished`(truncated, fork 포함), `backfill_failed`, `backfill_skipped`, `backfill_error`
- P1 reconcile (11/10, `reconcile.py`, `V10__reconcile_runs.sql`, 공통 명세 C-3·D-4, T10): 빠진 webhook을 GitHub API로 메운다
  - `RECONCILE_HOURS`(기본 6)마다 정기 실행, 관리자 화면 '저장소 통계'의 'GitHub과 다시 맞추기'(`POST /api/admin/reconcile`)로 바로 실행.
    실행 기록은 `reconcile_runs`, 열린 실행은 한 번에 하나. App 키가 없으면 꺼진다
  - LINKED 저장소(설치 ACTIVE)의 최근 `RECONCILE_DAYS`일(기본 7, 마지막 실행이 더 오래됐으면 그때부터, 최대 30일)에 바뀐
    PR·이슈(`sort=updated`), 그 PR들의 리뷰, 그 기간 커밋을 읽어 `activities.upsert`로 저장. 큐·S3 원본·processed_deliveries는 쓰지 않는다
  - backfill과 같은 읽기 코드(`backfill.fetch(recent=True)`)와 같은 저장 규칙이라 중복이 없고, 늦게 온 webhook과 결과가 같다.
    closed를 open으로 되돌리지 않고(빠진 reopened는 다음 webhook이 고침), 목록에서 사라진 이슈는 지우지 않는다
  - 저장소 하나가 실패해도 나머지는 계속 (`failed_repos`). 실행 중 멈추면 15분 뒤 다시 잡는다. backfill과 같은 스레드에서 차례로 돈다
  - 로그: `reconcile_finished`(repos, items, added, failed_repos), `reconcile_recovered`(저장소별 복구 수), `reconcile_repo_failed`, `reconcile_failed`
- P1: 공개 스냅샷 `WEB_BUCKET`의 `data/public/{summary,weekly,teams}.json` (업로드 전에 스키마 검증, T8)
- P1: 관리자 파이프라인 화면용 큐/DLQ 수치를 DB에 기록 (api는 AWS에 접근 못 함, [결정 0002](../../docs/decisions/0002-container-credentials.md))

## AWS 권한 (EC2 역할, 명세 9장)

SQS 수신/삭제/가시성 변경/속성 조회, S3 raw 읽기, S3 web `data/public/*` 쓰기/삭제. **그 외는 없다**: 큐에 메시지를 넣거나(SendMessage) raw에 쓰는 권한이 없으므로 reconcile/backfill을 큐로 돌리려면 A에게 권한 추가 PR을 요청한다.

## 배포

`git tag v0.1.0 && git push origin v0.1.0` → CI가 `ghcr.io/onezero-gdgoc-dju/student-github-dashboard-worker:v0.1.0`을 만든다 → A가 `sgd aws deploy --version v0.1.0`. 상세: [docs/runbook/deploy.md](../../docs/runbook/deploy.md)
