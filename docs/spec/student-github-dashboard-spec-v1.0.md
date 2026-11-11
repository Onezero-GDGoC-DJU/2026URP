# student-github-dashboard 개발 명세서 v1.0 (확정본)

Nov 2, 2026 · @하늘

## 1. 개요와 확정 사항

student-github-dashboard는 참여자가 GitHub App을 설치하면 repo 활동(commit, PR, issue)을 자동 수집해 공개/관리 대시보드로 보여주는 서비스다. **11/5(목)까지의 목표는 "App 설치 → 설치자와 repo 목록이 우리 DB에 등록"까지이며, 전 구간 월 0원으로 운영한다.**

**확정(변경 시 3인 합의 필요)**

- 구조는 제안서(PDF) 그대로: API Gateway → Lambda → SQS(+DLQ) → EC2 워커 → RDS, 원본은 S3 보관
- 인증은 GitHub 로그인. 처음 로그인하면 가입 구분(학생·일반)과 이름·학번·학과를 넣고 개인정보 수집·이용에 동의해야 가입이 끝난다 (11/4). 운영자는 별도 ID/PW + OTP 계정. 공개 화면에는 **승인된 팀명과 집계만** 노출
- 공개용 데이터와 관리용 데이터는 분리 생성 (공개는 S3 정적 JSON)
- 커스텀 도메인은 쓰지 않는다(무과금 원칙, 2장). 주소는 CloudFront 기본 도메인
- 이미지 저장소는 ECR 대신 GHCR(GitHub Container Registry)
- 폐기: "백엔드 없음 / Actions 폴링" 안

* **인프라는 Terraform(IaC)으로만 생성·변경한다.** 콘솔 수정 금지, 상세는 13장. 수동 항목은 AWS 계정, GitHub App, 비밀값 입력뿐이다

**우선순위**

| 등급 | 기한 | 항목 |
| --- | --- | --- |
| M1 | 11/5 | 수신(서명 검증, S3, SQS), `installation*` 이벤트 처리, 설치/repo 저장, 조회 API |
| P0 | 11/19 | push/PR/issue 멱등 upsert, 활동 조회 API, GitHub 로그인, 팀/프로젝트/repo 등록, 프로젝트 활동 화면, 공개 요약, 알람 |
| P1 | 11/26 | backfill, reconcile, 공개 스냅샷 + 안전 검증, 관리자 화면(팀명 승인, 무활동, 파이프라인 상태), 팀 초대, 탈퇴/삭제 |
| P2 | 여력 시 | 일정/마일스톤, 코멘트 이벤트, 주간 리포트 (PR 리뷰는 공통 명세 D-5로 제출 전에 앞당김) |

## 2. 무과금 원칙

**프로젝트 기간(\~11/30) 중 청구액 0원을 목표로 하며, 그 근거는 AWS 계정 플랜 확인(Day 0)이다.** 2025년 7월 15일 이후 만든 신규 계정은 크레딧 기반 Free 플랜이라 크레딧 소진 시 과금 대신 계정이 제한되고, 그 이전 계정이나 유료 플랜 계정은 무료 한도를 넘으면 실제 과금된다. 아래 수치는 작성자의 기억 기준이므로 A가 Day 0에 콘솔에서 확인한다.

### 2-1. Day 0 체크리스트 (A, 11/2)

- [ ] Billing → Free Tier 페이지에서 계정 플랜(Free/Paid)과 잔여 크레딧, 만료일 확인 후 3인 공유
- [ ] 루트 계정 MFA 활성화, 일상 작업은 IAM 사용자/역할로 수행
- [ ] AWS Budgets에 **Zero-spend 예산**(0.01 USD 초과 시 이메일)과 월 예산 알림 생성 (예산 2개까지 무료)
- [ ] 인스턴스/DB 생성 시 "Free Tier eligible" 표시를 확인하고, 표시가 없으면 생성하지 않고 팀에 공유
- [ ] 모든 자원에 태그 `project=student-github-dashboard` 부여 (비용 추적용)

### 2-2. 사용 금지 목록 (과금 위험)

| 금지 | 이유 | 대체 |
| --- | --- | --- |
| NAT Gateway | 시간당 + 처리량 과금 | EC2를 퍼블릭 서브넷에 배치 (PDF 설계 그대로) |
| ALB/NLB | 시간당 과금 | CloudFront가 EC2로 직접 연결 |
| Route 53, 도메인 구매 | 호스티드 존 + 도메인 연회비 | CloudFront 기본 도메인 사용 |
| Interface VPC Endpoint | 시간당 과금 | EC2가 인터넷 경로로 SQS 접근 |
| Secrets Manager, 고객관리형 KMS 키 | 항목당 월 과금 | Parameter Store 표준(SecureString, 기본 키 `aws/ssm`) |
| RDS Multi-AZ, Aurora, 스냅샷 수동 보관 | 2배 과금 / 스토리지 과금 | 단일 AZ, 자동 백업 7일 이내 |
| 큰 인스턴스, 추가 EBS, 추가 Elastic IP | 무료 범위 초과 | t3.small 1대, 루트 볼륨 20GB 이하, EIP 1개 |
| WAF, X-Ray, CloudWatch 상세 모니터링 | 추가 과금 | 기본 지표 + 알람 3개 이내 |
| ECR 이미지 무제한 보관 | 저장량 과금 | GHCR 사용 (공개 이미지, 비밀값은 이미지에 넣지 않음) |

### 2-3. 자원별 비용 통제

| 자원 | 통제 방법 |
| --- | --- |
| EC2 | 1대만 운영, 중지하지 않고 상시 가동. 중지/재시작이 필요하면 EIP가 붙은 상태에서만 수행 |
| 퍼블릭 IPv4 / EIP | 시간당 소액 과금 대상이라 무료 한도(또는 크레딧)에 의존. 1개만 사용하고 미사용 EIP는 즉시 반납 |
| RDS | db.t4g.micro, gp3 20GB, 단일 AZ, 자동 백업 7일, 삭제 보호 ON. 미사용 시간에도 과금되므로 시연 외 중지 금지(7일 후 자동 재시작되므로 방치 불가) |
| S3 | 퍼블릭 차단, 버저닝 OFF, 수명주기: raw 이벤트 90일 후 삭제, 미완료 멀티파트 7일 후 삭제 |
| SQS | 롱 폴링 20초(빈 요청 억제), 메시지 보관 4일 기본값 |
| Lambda / API GW | HTTP API 사용, 스로틀 기본 10 rps 이하 유지. 로그 그룹 보관 7일 |
| CloudWatch | 로그 보관 7일, 커스텀 지표 10개 이하, 알람 10개 이하(목표 3개), 컨테이너 로그는 로컬 파일 + 로테이션 |
| 데이터 전송 | 응답은 CloudFront 경유, 정적 JSON은 작게 유지 |

### 2-4. 모니터링과 책임

- Zero-spend 예산 알림이 오면 **즉시 원인 자원을 찾아 정리**하고 3인 채널에 공유한다. 담당은 A.
- 매주 목요일 Billing 화면 캡처를 운영 기록(PDF 항목 16)에 포함한다.
- Webhook은 인터넷에서 누구나 호출할 수 있으므로, 서명 검증 실패 요청은 S3/SQS에 쓰지 않고 즉시 401로 종료한다.

### 2-5. 종료 후 처리

프로젝트 종료(11/30) 후에는 무료가 아니다. 12개월 무료 한도나 크레딧이 끝난 뒤 단순 추정으로 월 수십 달러(EC2, RDS, 퍼블릭 IPv4)가 발생할 수 있어, 실제 금액은 AWS 요금 계산기로 확인한다.

- 11/30까지: 최종 `pg_dump`를 만들어 팀원 로컬과 GitHub(비공개)에 보관
- 인계 대상(SW중심대학 사업단) 계정으로 옮기지 않을 경우: RUNBOOK 절차대로 **전 자원 삭제** (EC2, EIP, RDS, S3, SQS, Lambda, API GW, CloudFront, SSM, 로그 그룹)
- 인계할 경우: 인계 측이 월 운영비를 확인하고 승인한 뒤에만 계정/자원을 이전
- 삭제 후 Billing에서 잔여 과금이 없는지 다음 달 초에 한 번 더 확인

## 3. 아키텍처

**수신과 처리를 큐로 분리해, 서버가 멈춰도 GitHub에는 항상 2xx로 응답하고 이벤트를 잃지 않는다.** 구조는 PDF와 같고, 사용자 접속만 CloudFront 한 주소로 통합했다.

&#91;embedded content: 전체 아키텍처 · 수신/처리/사용자 3개 경로\]

강조한 Worker가 큐에서 이벤트를 꺼내 S3 원본을 읽고 멱등 upsert로 RDS에 저장한다. CloudFront 한 주소가 정적 파일(S3)과 `/api/*`(EC2)를 모두 전달하므로 도메인 구매와 로드밸런서가 필요 없다. EC2는 CloudFront 외의 접근을 보안그룹으로 막는다.

## 4. AWS 자원과 설정값

**리전은 서울(ap-northeast-2), 자원은 아래 표 외에는 만들지 않는다.** PDF 설계에서 바뀐 부분은 도메인 제거(CloudFront 기본 주소), ECR → GHCR, 비밀값 5개, SNS 추가다.

| 자원 | 설정값 | 비고 |
| --- | --- | --- |
| VPC | 10.0.0.0/16, 퍼블릭 10.0.1.0/24(AZ a), 프라이빗 10.0.11.0/24(AZ a), 10.0.12.0/24(AZ c, DB 서브넷 그룹용, 인스턴스 없음) | NAT 없음 |
| EC2 | t3.small, 루트 20GB gp3, 퍼블릭 서브넷, Elastic IP 1개 | Free Tier eligible 표시 확인 후 생성 |
| 보안그룹(EC2) | 80: CloudFront 관리형 프리픽스 리스트만, 22: 관리자 IP만(가능하면 SSM Session Manager) | 8080은 외부 비공개 |
| 보안그룹(RDS) | 5432: EC2 보안그룹만 |  |
| RDS | PostgreSQL db.t4g.micro, gp3 20GB, 단일 AZ, 자동 백업 7일, 삭제 보호 ON | 퍼블릭 접근 OFF |
| API Gateway | HTTP API, `POST /webhook` → Lambda | 기본 URL 사용 |
| Lambda(수신) | 256MB, 타임아웃 5초, 로그 보관 7일 | DB 접근 없음 |
| SQS | `student-github-dashboard-events`: 표준 큐, 가시성 타임아웃 60초, 최대 수신 5회 → DLQ `student-github-dashboard-events-dlq`, 롱 폴링 20초 |  |
| S3 raw | `student-github-dashboard-raw-events`: 퍼블릭 차단, SSE-S3 암호화, 90일 수명주기 | 키 형식 `날짜/delivery_id.json` |
| S3 web | `student-github-dashboard-web`: 퍼블릭 차단, CloudFront OAC로만 접근 | 정적 SPA + `data/public/*.json` |
| CloudFront | 기본 도메인 `xxxx.cloudfront.net` 하나로 통합 | 아래 경로 규칙 참고 |
| SSM Parameter Store | 표준 티어 SecureString 6개 | 아래 표 참고 |
| SNS | 이메일 구독 1개(팀 공용 주소) | 알람 수신 |
| CloudWatch 알람 | DLQ 메시지 수 > 0, 큐 최고령 메시지 > 10분, Lambda 오류 > 0 | 3개로 제한 |
| 이미지 | GHCR 공개 이미지 `ghcr.io/<org>/student-github-dashboard-api`, `student-github-dashboard-worker` | 태그 = `/api/version` 값 |

**CloudFront 경로 규칙 (도메인 없이 HTTPS 단일 주소를 쓰기 위함)**

| 경로 | 오리진 | 캐시 |
| --- | --- | --- |
| `/api/*`, `/auth/*` | EC2 퍼블릭 DNS, HTTP 80, 모든 헤더/쿠키 전달 | 사용 안 함 |
| `/data/public/*` | S3 web | 짧게(5분) |
| 그 외 | S3 web (SPA, 404는 `index.html`) | 기본 |

- 웹과 API가 같은 도메인이므로 CORS가 필요 없고 세션 쿠키는 `Host-only; HttpOnly; Secure; SameSite=Lax`로 둔다.
- CloudFront → EC2 구간은 HTTP다. 보완책으로 EC2 보안그룹을 CloudFront 프리픽스 리스트로 제한하고, CloudFront가 붙이는 비밀 헤더(`X-Origin-Verify`)를 Caddy가 검증해 불일치 요청은 거부한다. 도메인을 확보하게 되면 HTTPS 오리진으로 전환한다.

**비밀값 (SSM Parameter Store)**

| 이름 | 읽을 수 있는 주체 |
| --- | --- |
| `/student-github-dashboard/webhook-secret` | Lambda |
| `/student-github-dashboard/github-app-key` | 워커 컨테이너만 |
| `/student-github-dashboard/github-client-secret` | API 컨테이너 |
| `/student-github-dashboard/session-secret` | API 컨테이너 |
| `/student-github-dashboard/db-password` | API, 워커 |

- `X-Origin-Verify` 값은 여섯 번째 비밀값 \`/student-github-dashboard/origin-verify\`로 SSM에 저장하고(읽는 주체: EC2 역할), CloudFront 오리진 헤더와 같은 값을 Compose 기동 시 Caddy에 주입한다.

## 5. GitHub App 설정

**아래 값은 App 생성 시 한 번에 정한다. 특히 권한을 나중에 늘리면 모든 설치자가 재승인해야 하므로 처음부터 전부 넣는다.**

| 항목 | 확정 값 |
| --- | --- |
| 소유자 | GitHub **조직**(개인 계정 금지), Owner 최소 2명 |
| 공개 여부 | Public (다른 계정/조직 참여자가 설치하려면 필요) |
| 권한 (모두 Read-only) | Metadata, Contents, Pull requests, Issues |
| 구독 이벤트 | push, pull\_request, pull\_request\_review, issues (installation 계열은 기본 수신. 리뷰는 11/9 추가, 권한 추가 없음) |
| Webhook URL | API Gateway 기본 주소 `.../webhook` |
| Webhook secret | 랜덤 32바이트 이상 → SSM `/student-github-dashboard/webhook-secret` |
| 사용자 인증(OAuth) | P0에서 사용. 지금 활성화하고 callback은 `https://<CloudFront 도메인>/auth/github/callback`으로 나중에 수정 |
| Setup URL | 안내 페이지(설치 완료 안내). "설치 중 사용자 인증 요청" 옵션은 로그인 구현 후 ON |
| App 키(.pem) | 생성 후 SSM `/student-github-dashboard/github-app-key`에만 저장, repo 커밋/메신저 공유 금지 |
| 설치 링크 | `https://github.com/apps/<app-slug>/installations/new` |

- CloudFront 도메인은 배포 후에야 정해지므로, OAuth callback과 Setup URL은 **수정 가능한 값**이다. 수정해도 기존 설치자의 재승인은 필요 없다.
- **재승인이 필요한 변경은 권한 추가뿐**이다. 그래서 Metadata, Contents, Pull requests, Issues는 지금 확정한다.
- 설치는 조직 소유자만 할 수 있고, 일반 멤버는 "설치 요청"만 가능하다. 안내 페이지에 명시한다.

## 6. 목요일(11/5) 목표: App 설치 → 등록 기록

**설치 이벤트(`installation`, `installation_repositories`)만으로 설치 계정과 repo 목록을 저장하는 것까지가 11/5 범위다.** 로그인, 팀, 대시보드, 활동 상세 수집은 이후 단계다. 놓친 설치는 `GET /app/installations`(App JWT)로 언제든 다시 조회할 수 있어, 목요일 목표가 webhook 완성 여부에만 좌우되지 않는다.

### 6-1. 처리 규칙

**수신(Lambda)**: `X-Hub-Signature-256` 검증(불일치 시 401, 저장 안 함) → 원본을 S3에 저장 → SQS에 `{delivery_id, event, s3_key}` 적재 → 즉시 2xx

**워커**

| 이벤트 | 처리 |
| --- | --- |
| `installation.created` | installations에 ACTIVE로 upsert, payload의 repo를 repos에 저장 (`repositories_selection=all`이면 설치 토큰으로 `GET /installation/repositories` 호출) |
| `installation_repositories.added/removed` | repo 추가/해제 반영 |
| `installation.deleted` | REMOVED 처리 |
| `installation.suspend/unsuspend` | 상태 반영 |
| push, pull\_request, issues | M1에서는 S3 보관만, 처리는 P0 |
| pull\_request\_review | submitted·edited·dismissed를 REVIEW 활동으로 저장 (11/9, 공통 명세 C-3) |

- repo는 숫자 `repo_id`가 키이고, `delivery_id`로 중복 처리를 막는다.
- 커밋 이메일 등 개인정보는 DB에 넣지 않는다.
- EC2/RDS가 수요일까지 준비되지 않으면 **로컬 Postgres + 로컬 워커**로 저장하고 AWS 수신부(Lambda, SQS, S3)와 연결해 시연한다. 목표는 "저장된다"이지 "AWS에서 완결"이 아니다.

### 6-2. 시연 완료 기준

| # | 확인 항목 | 통과 기준 |
| --- | --- | --- |
| 1 | 설치 링크 | 팀 외부 계정(개인 또는 다른 조직)이 설치 가능 |
| 2 | 서명 검증 | 잘못된 서명은 401, S3/SQS에 0건 |
| 3 | 등록 | 설치 후 1분 안에 installations 1행, 선택한 repo 수만큼 repos 행 |
| 4 | repo 변경 | repo 추가/제거가 DB에 반영 |
| 5 | 재전송 | 같은 이벤트를 재전송해도 행이 늘지 않음 |
| 6 | 조회 | `GET /api/installations`(임시 관리자 토큰)에서 목록 확인 |
| 7 | 비용 | Billing 화면에서 당일 과금 0원, Budgets 알림 설정 확인 |

시연 때 S3 원본, 큐 상태, DB 조회 화면, Billing 화면을 함께 캡처해 PDF의 증빙 항목(13번, 16번)에 사용한다.

### 6-3. 이번 주 일정

| 날짜 | A 인프라/수신 | B 수집 백엔드 | C 웹/문서 |
| --- | --- | --- | --- |
| 월 11/2 | Day 0 체크리스트, 조직과 App 생성(수동), Terraform bootstrap, cost/secrets 모듈, ingest 모듈 시작 | 로컬 Postgres + installations/repos DDL | 참여 안내 페이지(설치 링크, 수집 항목, 공개 범위, 삭제 정책) |
| 화 11/3 | ingest 모듈 apply(Lambda, API GW, SQS, S3), 401 확인 | installation 이벤트 처리 로직(fixtures로 테스트) | 안내 페이지 임시 호스팅 |
| 수 11/4 | network/data/app 모듈 apply, Compose로 워커 기동, 큐 → DB 연결 | 워커 배포, `/api/installations` | 설치 방법, 조직 소유자 승인 안내 |
| 목 11/5 | 실설치 시연, 증빙 캡처 | 시연 중 DB 확인 | 시연 시나리오 정리 |

## 7. 데이터 계약

**A, B, C 사이의 인터페이스는 이 장의 세 가지(SQS 메시지, DB 스키마, 공개 JSON)이며, 변경은 3인 승인 PR로만 한다.** 확정되면 `docs/contracts/`에 JSON Schema와 `openapi.yaml`로 옮긴다.

### 7-1. SQS 메시지

본문 대신 S3 포인터만 담는다(SQS 메시지는 256KB 제한). 과거 기록 가져오기(backfill)와 reconcile은 큐를 쓰지 않고 GitHub API로 읽어 activities에 바로 upsert한다 (공통 명세 C-2, 11/9).

```json
{
  "schema_version": 1,
  "source": "webhook",
  "delivery_id": "X-GitHub-Delivery 값",
  "event": "installation | installation_repositories | push | pull_request | pull_request_review | issues",
  "s3_key": "2026-11-02/<delivery_id>.json",
  "received_at": "2026-11-02T01:23:45Z"
}
```

### 7-2. DB 스키마 (PostgreSQL)

**M1(11/5)에 필요한 테이블은 `installations`, `repos`, `processed_deliveries` 세 개**이고 나머지는 P0에서 추가한다. `team_id`, `project_id`는 미리 NULL 허용으로 두어 마이그레이션을 피한다.

```
installations(installation_id PK, account_login, account_id, account_type,
              repo_selection ['all','selected'], status ['ACTIVE','SUSPENDED','REMOVED'],
              team_id NULL, installed_at, removed_at)
repos(repo_id PK, installation_id FK, full_name, is_private,
      status ['LINKED','UNLINKED'], project_id NULL, last_synced_at)
processed_deliveries(delivery_id PK, event, received_at, processed_at, status)

-- P0
users(id, github_id UNIQUE, login, role ['ADMIN','PROFESSOR','STUDENT'], consented_at)
teams(id, name UNIQUE, status ['PENDING','APPROVED','REJECTED'], created_by)
team_members(team_id, user_id, role ['LEADER','MEMBER'])
projects(id, team_id, title, status, starts_on, ends_on)
activities(id, repo_id, kind ['COMMIT','PR','ISSUE','REVIEW'], ref, actor_github_id,
           actor_login, title, state, occurred_at, url, merged_at, parent_ref,
           UNIQUE(repo_id, kind, ref))
audit_logs(id, actor_user_id, action, target, at)

-- P1
reconcile_runs(id, trigger ['SCHEDULE','MANUAL'], requested_by NULL, requested_at,
               status ['PENDING','RUNNING','DONE','FAILED'], since, started_at, finished_at,
               repos, items, added, failed_repos)
```

- `ref`는 커밋이면 SHA, PR/이슈면 번호, 리뷰면 리뷰 ID다. 같은 키가 다시 오면 최신 상태로 덮어쓴다(upsert). 늦게 도착한 이벤트는 최신 상태를 되돌리지 않고, PR의 merged와 리뷰의 dismissed는 최종 상태다.
- 리뷰(REVIEW, 11/9): `pull_request_review`의 submitted·edited·dismissed와 REST `/pulls/{번호}/reviews`에서 읽고 두 경로의 결과는 같다. 작성자는 review.user, 제목은 NULL, 상태는 소문자(approved/changes\_requested/commented/dismissed), `occurred_at`은 제출 시각, `parent_ref`는 PR 번호. PENDING 리뷰와 리뷰 본문은 저장하지 않는다.
- `merged_at`(11/9): PR 병합 시각. `pull_request.merged_at`과 REST `/pulls`에서 읽고, 값이 없는 이벤트는 저장된 값을 지우지 않는다.
- reconcile(11/10, D-4): worker가 6시간마다(`RECONCILE_HOURS`), 또는 관리자 요청(`POST /api/admin/reconcile`)으로 LINKED 저장소의 최근 7일(`RECONCILE_DAYS`, 마지막 실행이 더 오래됐으면 그때부터, 최대 30일)에 바뀐 PR·이슈, 그 PR들의 리뷰, 그 기간 커밋을 GitHub API로 읽어 같은 upsert 규칙으로 저장한다. 큐, S3 원본, `processed_deliveries`는 쓰지 않는다. 실행 기록은 `reconcile_runs`이고 열린 실행은 한 번에 하나다.
- repo는 이름이 아니라 숫자 `repo_id`로 식별한다. 사업·프로그램은 `repos.program_id`로 저장소에 바로 지정한다. `teams`, `team_members`, `projects`는 쓰지 않는다 (11/11, [결정 0003](../decisions/0003-programs-instead-of-teams.md)).
- `title`은 커밋 메시지 첫 줄만 저장한다. 이메일과 diff는 저장하지 않는다.
- 설치가 삭제(REMOVED)되면 해당 repo의 수집을 중단하고, 데이터 삭제는 보관 정책(9장)에 따른다.

### 7-3. 공개 JSON (S3 web `data/public/`, P1)

| 파일 | 내용 |
| --- | --- |
| `summary.json` | 승인된 팀 수, 연결 repo 수, 참여자 수, 누적 commit/PR/issue 합계 |
| `weekly.json` | 주 단위 활동량, 활성 팀 수 |
| `teams.json` | 승인된 팀명, 팀별 주간 활동량 |

공개 JSON에는 로그인 ID, repo 이름, 커밋 제목을 넣지 않고, private repo는 합계에만 반영한다. 생성 단계에서 허용 필드 스키마 검증을 통과해야만 업로드한다.

## 8. API 목록과 권한

**11/5 필수는 운영 API 2개와 임시 설치 조회 1개이고, 나머지는 P0/P1에서 구현한다.** 모든 경로는 CloudFront의 `/api/*`, `/auth/*` 아래에 있다.

> 11/11: 팀·프로젝트·초대 API(아래 표의 `/api/teams*`, `/api/installations/mine`, `/api/installations/{id}/repos`, `/api/projects/*`, `/api/invites/*`, `PATCH /api/admin/teams/{id}`)는 만들지 않는다. 팀은 App 설치만 하고, 저장소를 사업·프로그램에 바로 지정한다. 실제 API는 [openapi.yaml](../contracts/openapi.yaml)이 기준이다 ([결정 0003](../decisions/0003-programs-instead-of-teams.md)).

| 단계 | 엔드포인트 | 권한 |
| --- | --- | --- |
| M1 | `GET /api/health`, `GET /api/version` | 없음 |
| M1 | `GET /api/installations` | 임시 관리자 토큰(환경변수), P0에서 ADMIN 로그인으로 교체 |
| P0 | `GET /auth/github/login`, `GET /auth/github/callback`, `POST /auth/logout`, `GET /api/me` | 없음 / 로그인 |
| P0 | `POST /api/teams`, `GET /api/teams/{id}` | 로그인 |
| P0 | `GET /api/installations/mine`, `GET /api/installations/{id}/repos`, `POST /api/projects/{id}/repos`, `DELETE /api/projects/{id}/repos/{repoId}` | 팀 LEADER |
| P0 | `GET /api/projects/{id}/activities?from&to&kind&actor`, `GET /api/projects/{id}/stats` | 팀원, PROFESSOR, ADMIN |
| P1 | `POST /api/teams/{id}/invites`, `POST /api/invites/{token}/accept` | 로그인 |
| P1 | `GET /api/admin/overview`, `PATCH /api/admin/teams/{id}`, `GET /api/admin/inactive?days=`, `GET /api/admin/pipeline`, `POST /api/admin/reconcile`, `GET /api/admin/audit` | ADMIN (일부 조회는 PROFESSOR) |

**repo 등록 검증 규칙 (P0, 반드시 지킬 것)**

- 설치 완료 후 복귀 URL의 `installation_id`는 신뢰하지 않는다. 사용자 토큰으로 `GET /user/installations`를 호출해 **그 사용자가 실제 접근 가능한 설치인지** 확인한다.
- 선택 가능한 repo는 `GET /user/installations/{id}/repositories` 결과에 한정하고, push 권한 이상인 사용자만 등록할 수 있다.
- OAuth `state`로 CSRF를 막고, 상태 변경 요청에는 CSRF 토큰을 요구한다.
- 사용자 토큰은 서버 세션에만 암호화 저장하고 TTL은 8시간 이내, 로그에는 남기지 않는다.

## 9. 보안과 개인정보 규칙

**IAM은 최소 권한이며, App 키는 워커 컨테이너만 읽는다.**

| 주체 | 허용 | 거부 |
| --- | --- | --- |
| Lambda 역할 | SSM `webhook-secret` 읽기, S3 raw 쓰기, SQS 전송 | App 키, DB, S3 읽기 (시연 항목) |
| EC2 역할 | SQS 수신/삭제, SSM 4개(\`github-app-key\`, \`github-client-secret\`, \`session-secret\`, \`db-password\`) + \`origin-verify\` 읽기, S3 raw 읽기, S3 web `data/public/*` 쓰기 | 그 외 전부 |
| 컨테이너 | App 키는 워커에만 주입, API는 사용자 토큰으로만 GitHub 호출 | API 컨테이너의 App 키 접근 |

**개인정보와 보관**

- 저장하는 항목은 설치 계정, repo 메타데이터, 활동 메타데이터(SHA, 작성자 로그인, 제목, 시각)로 한정한다. 커밋 이메일, 코드 내용, diff는 DB에 저장하지 않는다.
- S3 원본에는 payload 전체가 들어 있어(이메일 포함 가능) 90일 후 삭제하고 접근 권한을 EC2/Lambda 역할로 제한한다.
- 참여자가 App을 제거하거나 탈퇴하면 해당 repo 데이터를 **30일 내 삭제**한다(숫자는 11/4까지 확정, 12장). 이 정책과 수집 항목, 관리자 열람 범위, 공개 범위를 가입 전 안내 페이지와 README에 명시한다.
- 공개 화면은 **승인된 팀명(`APPROVED`)과 집계만** 보여준다. 팀명은 길이/문자 제한과 금칙어 검사를 거치고, 관리자가 승인해야 공개된다. 팀 수가 적어 개별 팀이 특정될 수 있으므로 팀별 수치는 주 단위로만 표시한다.
- private repo는 합계에만 반영하고 repo 이름, 커밋 제목은 공개하지 않는다.
- 관리자 행위(팀 승인, 열람, 삭제)는 `audit_logs`에 기록한다.

**운영 보안**

- SSH 22는 관리자 IP만 허용하고, 가능하면 SSM Session Manager로 대체한다.
- 루트 계정 MFA, App 키와 Webhook secret은 저장소/메신저 공유 금지, 유출 의심 시 즉시 재발급하고 SSM 값을 교체한다.
- 서명 검증 실패 요청은 어떤 저장소에도 쓰지 않는다.

## 10. 역할 분담, 저장소, 일정

**역할은 인프라/수신(A), 수집 백엔드(B), 웹/API(C) 세 갈래이고, 담당자 이름은 12장에서 확정한다.**

| 역할 | 담당 | PDF 항목 |
| --- | --- | --- |
| **A 인프라/수신** | 계정/비용 통제, Terraform 전체(13장), VPC, IAM, SSM, Lambda, API GW, SQS/DLQ, S3, CloudFront, SNS/알람, EC2, Compose, 시험 증빙 | 11, 12, 13, 15, 16\~18 |
| **B 수집 백엔드** | 워커, DB 스키마(마이그레이션), 멱등 upsert, backfill/reconcile, 공개 스냅샷 + 검증 | 13, 14, 17 |
| **C 웹 API/프런트** | OAuth, 팀/프로젝트/repo API, 관리자 API, SPA, 안내 페이지, RUNBOOK | 14, 19, 20 |

C의 부담이 가장 크다. 일정이 밀리면 P1 관리자 화면은 API만 만들고 UI는 줄인다.

**monorepo 구조 (개발 중에는 repo 하나)**

```
infra/            Terraform 코드 (bootstrap, modules, envs/prod), 13장 참고
lambda/ingest/    수신 함수
backend/{api,worker,common}/
web/              SPA, 안내 페이지
compose/          local: postgres + localstack, deploy: 운영 compose
fixtures/         GitHub 샘플 payload (installation, push 등)
docs/{contracts,runbook,decisions}/
```

- `fixtures/`와 로컬 Compose를 A가 먼저 제공하면 B와 C는 AWS 없이 개발할 수 있다.
- main 브랜치는 직접 push 금지, PR 리뷰 1명 필수. `docs/contracts/`와 공개 JSON 검증 코드는 `CODEOWNERS`로 3인 전원 승인.
- 결정은 `docs/decisions/`에 한 결정당 한 파일로 남긴다(인수인계 자료).
- **저장소는 비공개로 두거나, 공개하려면 비밀값과 개인정보가 없는지 확인한다.** GHCR 공개 이미지에도 비밀값은 넣지 않는다.

**마일스톤**

| 날짜 | 완료 기준 |
| --- | --- |
| 11/2 | Day 0 체크리스트, App 생성, 계약 초안 |
| 11/5 | M1 시연(6장), 증빙 캡처 |
| 11/12 | 실행환경 기동, 배포 재현(PDF 11, 12), 로그인 흐름 시작 |
| 11/19 | T1\~T6 통과, push → 조회 API 전체 흐름, 가입 → repo 확인 UI (P0 종료) |
| 11/26 | P1, T7\~T11, 운영조건 변경(v0.1.0 → v0.2.0), 결과표 |
| 11/30 | RUNBOOK, 최종 `pg_dump`, 삭제/인계 결정, 제출 |

## 11. 점검조건

**PDF의 점검조건 6개(T1\~T6)는 그대로 유지하고, 아래 T7\~T12를 추가한다.**

| ID | 입력 | 통과 기준 | 단계 |
| --- | --- | --- | --- |
| T1 | GitHub Webhook 1건 수신 | 10초(Cold Start 포함) 안에 2xx, S3 원본 1개, SQS 메시지 1건 | M1 |
| T2 | 큐 메시지 1건 | 60초 안에 RDS 저장, 큐에서 삭제 | M1 |
| T3 | 테스트 repo에 push 1건 | 수신 → 큐 → 워커 → RDS → 활동 조회 API에 해당 커밋 표시 | P0 |
| T4 | 이미지 태그 v0.1.0 → v0.2.0 | `/api/version`이 v0.2.0, 수집 정상 | P1 |
| T5 | push 3회, 같은 이벤트 재전송 2회 | push마다 저장 +1, 재전송은 추가 0, DLQ 0 | P0 |
| T6 | 워커 중지 상태에서 push 3회 | GitHub 응답 2xx 유지, 큐에 3건 대기, 재기동 후 5분 안에 3건 저장 | P0 |
| T7 | 잘못된 서명으로 POST | 401, S3와 SQS에 0건 | M1 |
| T8 | 공개 JSON 생성 | 스키마 검증 통과, private repo 이름/로그인/이메일 문자열 0건 | P1 |
| T9 | 다른 사람의 `installation_id`로 repo 등록 → (11/11, 결정 0003) 내 저장소가 아닌 repo를 프로그램에 지정 | 404, 바뀌지 않음 (`test_owner_mapping_is_limited`) | P0 |
| T10 | 워커 중지 중 수신 + reconcile 실행 | 누락분 복구, 중복 0건 (`test_t10_reconcile_recovers_events_missed_while_the_worker_was_down`) | P1 |
| T11 | 학생이 타 팀 프로젝트 조회 → (11/11, 결정 0003) 학생이 남의 저장소·관리자 통계 조회 | 내 저장소만 보임, 관리자 API 403 (`test_my_repos_lists_only_accessible_linked_repos`) | P0 |
| T12 | 당일 Billing 확인 | 과금 0원, Budgets 알림 구성 확인 | 매주 목요일 |

## 12. 미결정 사항

**아래 항목은 기한 안에 정하지 못하면 "기본값"으로 진행한다.** 담당자와 기한은 킥오프에서 채운다.

| 항목 | 기본값 | 기한 | 담당 |
| --- | --- | --- | --- |
| A/B/C 담당자 배정 | 강점 기준 합의 | 11/2 | 3인 |
| AWS 계정 플랜과 잔여 크레딧 | Day 0에 확인한 값 | 11/2 | A |
| EC2 t3.small이 무료 대상인지 | 대상이 아니면 t3.micro + 단일 JVM 구성 검토 | 11/2 | A |
| 삭제 정책 일수 | 30일 | 11/4 | 3인 |
| S3 원본 보관 기간 | 90일 | 11/4 | A |
| 프로젝트 종료 후 인계 또는 삭제 | 삭제(비용 이유) | 11/26 | 3인 + 지도교수/사업단 |
| 도메인 확보 여부 | 없음(CloudFront 기본 도메인) | P1 | A |
| 저장소 공개 여부 | 비공개 | 11/2 | 3인 |
| 팀명 승인자 | ADMIN 역할 사용자 | 11/19 | C |
| 안내 페이지 호스팅 | S3 + CloudFront(11/3까지 임시 GitHub Pages) | 11/3 | C |

**PDF 수정 필요 사항**

- 10쪽 아키텍처 슬라이드의 편집 메모("그냥 범용 파일 저장소", "서버 같은 거", "작업 큐", "단락 텍스트")를 정식 명칭으로 교체
- "선ㅌ개" 오타, "롱 풀링/롱 폴링" 표기 통일
- 도메인 제거(`reposcope.com` → CloudFront 기본 주소), 비밀값 3개 → 6개, SNS와 GHCR 반영
- "8쪽 점검조건", "18쪽 절차" 등 쪽수 참조를 최종본에서 재확인
- EC2 역할이 "수신/삭제만 허용"으로 적혀 있으나 S3 접근이 필요하므로 9장 표로 수정

**4장 보정**: `X-Origin-Verify` 값을 포함해 SSM 비밀값은 총 6개이며, 4장 표의 5개에 \`origin-verify\`가 추가된 것이다.

## 13. IaC 구성 (Terraform)

**AWS 자원은 Terraform 코드로만 만들고 바꾸며, 콘솔 수정은 금지한다.** 4장의 표가 코드의 기준이고, 코드가 곧 인수인계 문서와 삭제 절차(`terraform destroy`)가 된다. 비용은 Terraform 자체가 무료이고 state 저장용 S3 버킷 1개(몇 KB)만 추가된다.

### 13-1. 확정 결정

| 항목 | 결정 | 이유 |
| --- | --- | --- |
| 도구 | Terraform 1.10 이상 (AWS provider 버전 고정) | 초보자 자료가 많고 AWS 외 인수인계도 쉬움. OpenTofu로 교체 가능 |
| state | S3 원격 백엔드(`use_lockfile = true`), 별도 버킷 `student-github-dashboard-tfstate`, 버저닝 ON, 퍼블릭 차단 | DynamoDB 락 테이블을 쓰면 자원이 늘어 제외 |
| state 버킷 생성 | `infra/bootstrap/create-state-bucket.sh` (CLI 1회, 코드로 기록) | 닭과 달걀 문제 해결 |
| 실행 주체 | **A만 `apply`**, 나머지는 PR의 `plan` 결과를 리뷰 | 장기 키 확산 방지, 실수로 인한 과금 방지 |
| CI | GitHub Actions에서 `fmt`, `validate`만 실행(AWS 자격증명 없음) | 비공개 repo는 월 2,000분 무료이고 이 작업은 1분 미만 |
| 태그 | provider `default_tags`로 `project=student-github-dashboard` 일괄 적용 | 비용 추적 |

### 13-2. 디렉터리와 모듈

```
infra/
  bootstrap/        state 버킷 생성 스크립트, README
  modules/
    network/        VPC, 서브넷, IGW, 라우팅, 보안그룹
    ingest/         API GW, Lambda(수신), SQS, DLQ, S3 raw, 알람, SNS
    data/           RDS, 서브넷 그룹
    app/            EC2, EIP, IAM 역할, 인스턴스 프로파일, user_data
    web/            S3 web, CloudFront(OAC, /api 오리진)
    secrets/        SSM 파라미터(껍데기만)
    cost/           Budgets(Zero-spend, 월 예산)
  envs/prod/        main.tf, variables.tf, backend.tf, terraform.tfvars.example
```

- 환경은 `prod` 하나만 둔다. 환경을 늘리면 EC2/RDS가 2배가 되어 무료 범위를 넘는다.
- Lambda 코드는 `lambda/ingest/`를 `archive_file`로 압축해 배포한다.
- 배포 번들(`compose.yml`, `.env` 템플릿)은 `s3://student-github-dashboard-raw-events/deploy/`에 올리고 EC2가 기동 시 받아 실행한다(EC2 역할은 이미 raw 버킷 읽기 허용).

### 13-3. 코드로 만들지 않는 것 (수동 항목)

| 항목 | 이유 | 방법 |
| --- | --- | --- |
| AWS 계정, 루트 MFA, 플랜 확인 | 코드 대상 아님 | Day 0 체크리스트(2장) |
| GitHub App 생성, App 키(.pem) | GitHub 쪽 자원 | 5장 설정대로 수동 생성 |
| **비밀값 입력** | state에 평문이 남는 것을 막기 위함 | Terraform은 파라미터 껍데기만 만들고(`lifecycle { ignore_changes = [value] }`), 값은 `aws ssm put-parameter --overwrite`로 입력 |
| DB 비밀번호 | RDS가 state에 저장함 | `TF_VAR_db_password`로 주입, state 버킷 접근을 A에게만 허용 |
| CloudFront 도메인을 GitHub App에 반영 | 배포 후에야 값이 나옴 | `terraform output`으로 주소 확인 후 App의 callback/Setup URL 수정 |

### 13-4. 작업 순서와 일정 매핑

| 순서 | 대상 | 시점 | 완료 확인 |
| --- | --- | --- | --- |
| 1 | bootstrap, `cost`(Budgets), `secrets` | 11/2 | Budgets 이메일 수신, SSM 껍데기 생성 |
| 2 | `ingest` (S3 raw, SQS/DLQ, Lambda, API GW, SNS, 알람) | 11/3 | 잘못된 서명 401, 정상 요청 → 큐 1건 (T1, T7) |
| 3 | `network`, `data`, `app` | 11/4 (미완이면 로컬 DB로 시연, 6장 대체안) | `/api/health` 200, 워커 폴링 로그 |
| 4 | `web` | 11/12 | CloudFront 주소로 정적 페이지와 `/api/health` 응답 |

- **M1(11/5) 범위는 1, 2번이 필수**이고 3번은 목표이다. IaC 때문에 일정이 늘어나므로 A가 막히면 B가 `modules/data`를 맡는다.
- 모듈마다 `terraform plan` 결과가 "변경 없음"이어야 완료로 본다.

### 13-5. 안전 규칙

- `apply` 전에 plan에 NAT Gateway, ALB, Route 53, 추가 EC2/RDS가 없는지 확인한다(2장 금지 목록). 리뷰어가 plan 요약을 PR에 붙인다.
- RDS는 `deletion_protection = true`, S3 raw는 `force_destroy = false`로 두고, 종료 시에만 변수로 해제한 뒤 `terraform destroy`를 실행한다.
- `terraform.tfvars`, state, `.pem`은 repo에 커밋하지 않는다(`.gitignore`, pre-commit 검사).
- PDF 항목 12(배포·구성 재현)는 `terraform apply -replace=aws_instance.app`으로 EC2를 재생성해 같은 결과가 나오는 것을 증빙한다(자원 중복 생성 없음).

### 13-6. 점검조건 추가

| ID | 입력 | 통과 기준 |
| --- | --- | --- |
| T13 | `terraform plan` (코드 변경 없이) | 변경 0건 (콘솔 수정 없음 확인) |
| T14 | `apply -replace=aws_instance.app` | 재생성 후 `/api/health` 200, 워커 폴링 재개, 자원 중복 0 |
| T15 | plan 검사 | NAT, ALB, Route 53, 추가 인스턴스 0건 |

### 13-7. 미결정

| 항목 | 기본값 | 담당 |
| --- | --- | --- |
| Terraform vs OpenTofu | Terraform | A |
| plan 리뷰 방식 | 로컬 `terraform plan` 출력을 PR 댓글에 첨부 | A |
| state 접근 권한자 | A 1명 + 백업 관리자 1명(인수인계 대비) | 3인 |
