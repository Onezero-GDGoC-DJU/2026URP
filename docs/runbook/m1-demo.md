# M1 설치 수집 시연 (11/5)

## 현재 범위

B의 워커, M1 마이그레이션, Docker 이미지는 `backend/worker/`와 `backend/migrations/`에 있다.
`worker` CI는 이미지 빌드 후 실제 로컬 Docker 스택(S3/SQS 대역, PostgreSQL, worker, API stub, Caddy, edge)을 실행한다.
기존 수신/E2E 테스트와 워커 전용 테스트를 실행하고 SIGTERM 종료 코드 0을 확인한다.

이 검증은 실제 AWS IAM, GitHub App 권한/설치, 외부 계정 설치 가능 여부, 비용 검증을 대신하지 않는다.
`/api/installations`와 공개 스냅샷이 아직 구현되지 않았다면 해당 테스트는 skip되며, M1 수집 테스트는 DB가 준비된 뒤 실행한다.

## 실제 시연 전 준비

| 담당 | 준비할 내용 | 기준 문서 |
| --- | --- | --- |
| A | 계정 Free Tier/크레딧 확인, Budgets 설정, Terraform으로 AWS 환경 준비 | [배포](deploy.md), 명세 2장/13장 |
| A | 조직 소유 Public GitHub App, Webhook URL/secret, read-only 권한, App ID와 SSM App 키 | [GitHub App](github-app.md) |
| B/C | 구현 PR 검토·병합 후 릴리스 이미지 생성, GHCR 공개 여부 확인 | [배포](deploy.md) |
| A | 승인된 버전으로 워커 배포, DB/큐 접근과 컨테이너 로그 확인 | [배포](deploy.md) |
| A | 임시 관리자 토큰을 검사하는 `GET /api/installations` 구현 (완료) | [API README](../../backend/api/README.md) |
| A/B | 시연용 저장소와 외부 설치 계정 확보 | 명세 6-2 |

AWS 자원 생성/변경과 배포는 A가 기존 runbook에 따라 진행한다. B는 워커 이미지와 DB 결과를 확인한다.
EC2/RDS 준비가 늦어지면 명세 6-1에 따라 AWS 수신부에 로컬 worker/PostgreSQL을 연결하는 대체 시연을 사용한다.
AWS 자격증명과 실제 App 키가 필요하며, `CHANGE_ME`로는 전체 저장소 API 조회를 검증할 수 없다.

## 로컬 Docker 재현 (B)

Docker Desktop이 준비된 Windows PowerShell에서 저장소 루트를 기준으로 실행한다.

```powershell
.\sgd.cmd use local
.\sgd.cmd up
.\sgd.cmd send installation.created
.\sgd.cmd test
.\sgd.cmd logs worker
.\sgd.cmd db psql
```

DB에서는 아래 쿼리로 설치/저장소 상태와 delivery 중복 여부를 확인한다.

```sql
SELECT installation_id, status, repo_selection, installed_at, removed_at
FROM installations ORDER BY installation_id;
SELECT repo_id, installation_id, status FROM repos ORDER BY installation_id, repo_id;
SELECT delivery_id, event, status, processed_at FROM processed_deliveries ORDER BY processed_at;
```

동일한 delivery 재전송은 `sgd send <fixture> --delivery <같은-ID>`로 시험한다.
각 테스트의 고유 설치 ID를 사용하므로, 이전 시연의 전체 테이블 행 수와 섞이지 않게 설치 ID별로 조회한다.

## 실제 GitHub App/AWS 시연 순서

자동으로 판정할 수 있는 항목은 아래 [`sgd check m1`](#자동-점검-sgd-check-m1-a)로 확인한다.

1. A가 Webhook URL, App 설치 링크, 배포 버전을 확인한다. App 키와 비밀값은 기존 SSM 주입 경로만 사용한다.
2. 외부 계정에서 App 설치 링크를 열고 테스트 저장소를 선택해 설치한다.
3. Recent Deliveries에서 해당 `installation` delivery ID와 HTTP 2xx를 확인한다.
4. B가 EC2 worker 로그와 DB를 확인한다. 60초 안에 해당 설치 1행과 선택한 저장소 수만큼 LINKED 행이 있어야 한다.
5. 설치 설정에서 저장소를 추가/제거하고, 해당 `repo_id`가 LINKED/UNLINKED로 변경되는지 확인한다.
6. Recent Deliveries에서 같은 delivery를 재전송한다. `processed_deliveries`는 해당 ID 1행이며 설치/repo가 중복 생성되지 않아야 한다.
7. 일시중지/해제 후 SUSPENDED/ACTIVE를 확인하고, 마지막에 App을 제거해 REMOVED 및 `removed_at`, repo UNLINKED를 확인한다.
8. C의 `/api/installations`에서 같은 설치/repo를 조회한다. 관리자 토큰이 없거나 틀리면 거부되어야 한다.
9. A가 잘못된 서명 요청의 401, 원본/큐 미저장, DLQ 0건과 Billing/Budgets 상태를 확인한다.

S3 원본, 큐 상태, DB 결과, API 응답, Billing 화면을 증빙으로 남긴다.
원본 payload/스크린샷에 토큰, 이메일 등 개인정보가 포함되어 있으면 그대로 저장소에 올리지 않는다.

## 완료 기록

| 항목 | 합격 기준 | 기록 |
| --- | --- | --- |
| Docker | 빌드, 컨테이너 저장 흐름, SIGTERM 종료 성공 | 해당 commit의 `worker` CI 링크 |
| 설치 | 외부 계정 설치, 60초 안에 DB 반영 | delivery ID, 설치 ID, 확인 시각 |
| 변경/중복 | 추가·제거 반영, 동일 delivery 중복 0 | delivery ID와 DB 조회 결과 |
| 조회 | 관리자 토큰 검사, 설치와 repo 목록 반환 | API 응답 |
| 운영 | 잘못된 서명 저장 0, DLQ 0, 비용/예산 확인 | A 확인 및 증빙 |

## 자동 점검: `sgd check m1` (A)

`sgd check m1`이 시연 기준 7개 중 자동으로 판정할 수 있는 것을 실제로 보내고 조회해서 판정한다. 결과 표는 `.sgd/evidence/m1-<시각>-<대상>.md`에 남는다 (커밋 안 됨). 증빙 PDF 13·16번에 붙인다.

| # | 항목 | 판정 방법 |
| --- | --- | --- |
| 1 | 설치 링크 | 수동. 팀 외부 계정으로 설치 |
| 2 / T7 | 서명 검증 | 잘못된 서명으로 전송 → 401, S3 원본 0건 |
| T1 | 수신 | 정상 서명 → 2xx, 10초 이내, S3 원본 1건 |
| 3 / T2 | 등록 | fixture 설치(가짜 ID) → 60초 안에 installations ACTIVE, repos LINKED 2개. `--installation`이면 실제 설치도 확인 |
| 5 / T5 | 재전송 | 같은 delivery 2회 재전송 → processed_deliveries 1행, 행 수 그대로 |
| 4 | repo 변경 | repo 추가/제거 fixture → LINKED / UNLINKED |
| 6 | 조회 | `GET /api/installations`: 토큰 없으면 401/403, 관리자 토큰이면 200이고 위 설치가 목록에 있음 |
| T5 | DLQ | 0건 |
| 7 | 비용 | aws: Budgets 개수 자동 확인, Billing 화면은 수동 캡처 |

결과 값: `통과`, `실패`, `구현 대기`(B/C 구현 전이거나 AWS 자원이 아직 없음), `수동 확인`, `해당 없음`. `실패`가 하나라도 있으면 종료 코드 1.

### 순서

**전날 (11/4)**
1. `sgd use local` → `sgd up` → `sgd check m1`: B 워커와 C API가 들어온 상태에서 `구현 대기` 없이 통과하는지 확인
2. AWS가 준비됐으면 `sgd use aws` → `sgd check m1`. 준비가 안 됐으면 명세 6-1 마지막 줄대로 로컬 Postgres와 로컬 워커로 시연한다

**당일**
1. `sgd check m1`: 시연 전 점검 (가짜 설치로 전체 흐름 확인. aws 대상이면 끝나고 가짜 행을 지운다)
   - aws 점검이 도는 1~2분 동안은 가짜 설치(`example-student`)가 `/admin`에 보인다. `/admin` 화면 시연은 점검이 `fixture 설치 … 행 삭제`를 출력한 뒤에 한다
2. 팀 외부 계정이 설치 링크로 App을 설치하고 repo를 선택한다 (#1)
3. App 설정 → Advanced → Recent Deliveries에서 `installation` 이벤트가 202인지 확인하고, payload의 `installation.id`를 확인한다
4. `sgd check m1 --installation <id>`: 실제 설치가 DB와 API에 들어왔는지 확인 (#3, #6)
5. 설치한 계정이 repo를 하나 추가하거나 제거한다 → `sgd check m1 --installation <id>`를 다시 실행해 LINKED repo 수가 바뀌었는지 확인 (#4)
6. 캡처: S3 raw 객체, SQS/DLQ 0건, DB 조회 결과(아래), Billing 당일 0원과 Budgets

### DB 화면 캡처

- local: `sgd db psql` → `select * from installations; select * from repos;`
- aws: RDS는 VPC 내부라 PC에서 직접 접속할 수 없다. `sgd check m1 --installation <id>`의 결과 표를 쓰거나, Session Manager로 EC2에 접속해 조회한다. `sgd check`는 EC2에서 SSM Run Command로 일회용 `postgres:17-alpine` 컨테이너를 띄워 조회한다 (비밀번호는 EC2의 `/opt/sgd/secrets/`에서만 읽고 출력하지 않는다)

### 주의

- aws 대상의 `sgd check m1`은 운영 수신부로 가짜 설치 이벤트를 보낸다. 가짜 ID는 900000000~999999999 범위이고, 끝에 installations/repos 행을 지운다. 남기려면 `--keep`. S3 원본은 90일 수명주기로 지워진다.
- aws 대상의 DB 조회(SSM Run Command → EC2 → RDS)는 11/3 첫 apply 뒤 확인했다. 테이블이 없으면(worker 배포 전) 결과는 `구현 대기`.
