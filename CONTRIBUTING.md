# 작업 지침

기준 문서는 [개발 명세서 v1.0](docs/spec/student-github-dashboard-spec-v1.0.md)이다. 이 문서와 명세가 다르면 명세가 우선이고, 명세를 바꾸려면 3인 합의 PR이 필요하다.

## 1. 브랜치와 PR

- `main`에 직접 push 금지. 작업은 브랜치에서 하고 PR로 합친다.
- PR은 **리뷰 1명 승인** 후 merge한다.
- 브랜치 이름: `<영역>/<요약>` — 예: `infra/ingest-module`, `worker/installation-upsert`, `web/guide-page`
- PR 하나는 한 가지 목적만. 커밋 메시지는 무엇을 왜 바꿨는지 한 줄로.
- **3인 전원 승인이 필요한 변경**: `docs/contracts/`(SQS 메시지, DB 스키마, 공개 JSON), 공개 JSON 검증 코드, `docs/spec/`.

## 2. 절대 금지

| 금지 | 이유 |
| --- | --- |
| 비밀값 커밋/메신저 공유 (`.pem`, webhook secret, DB 비밀번호, `.env`, `terraform.tfvars`, state 파일) | 유출 시 즉시 재발급 필요. 비밀값은 SSM Parameter Store에만 둔다 |
| AWS 콘솔에서 자원 생성/수정 | 인프라는 Terraform으로만 변경한다 (명세 13장). 콘솔은 조회만 |
| NAT Gateway, ALB/NLB, Route 53, Secrets Manager, KMS 고객관리형 키, RDS Multi-AZ, 추가 EC2/RDS | 과금 발생 (명세 2-2) |
| 커밋 이메일, 코드 내용, diff를 DB에 저장 | 개인정보 규칙 (명세 9장) |
| 공개 JSON에 로그인 ID, repo 이름, 커밋 제목 포함 | 공개 범위는 승인된 팀명과 집계뿐 (명세 7-3) |
| GHCR 공개 이미지에 비밀값 포함 | 이미지는 공개다 |

비밀값을 실수로 커밋했다면 **지우지 말고 바로 팀 채널에 알린다**. 히스토리에 남기 때문에 값 재발급이 먼저다.

## 3. 인프라 (Terraform)

- `terraform apply`는 **A만** 실행한다. 다른 사람은 PR에 `plan` 결과를 붙여 리뷰를 요청한다.
- apply 전 plan에 NAT, ALB, Route 53, 추가 EC2/RDS가 없는지 확인한다.
- 모든 자원은 `project=student-github-dashboard` 태그 (provider `default_tags`로 자동 적용).
- 수동 작업은 AWS 계정, GitHub App 생성, 비밀값 입력(`aws ssm put-parameter`)뿐이다.

## 4. 데이터 계약 (A·B·C 인터페이스)

명세 7장이 계약이다. 확정되면 `docs/contracts/`에 JSON Schema와 `openapi.yaml`로 옮긴다.

- **SQS 메시지**: `{schema_version, source, delivery_id, event, s3_key, received_at}` — 본문 대신 S3 포인터만
- **DB 스키마**: M1은 `installations`, `repos`, `processed_deliveries` 3개
- **공개 JSON**: `summary.json`, `weekly.json`, `teams.json` (P1)

계약에 없는 필드를 쓰거나 기대하지 않는다. 필요하면 계약 변경 PR부터 낸다.

## 5. 결정 기록

중요한 결정은 `docs/decisions/`에 한 결정당 한 파일로 남긴다 (`NNNN-제목.md`: 배경, 결정, 이유, 대안). 인수인계 자료가 된다.

## 6. 로컬 개발

A가 `fixtures/`(GitHub 샘플 payload)와 `compose/local`(Postgres + LocalStack)을 제공하면 B와 C는 AWS 없이 개발할 수 있다. AWS 자격증명이 없어도 되도록 만든다.

## 7. 비용

- 목표는 프로젝트 기간 중 **청구액 0원**이다.
- Zero-spend 예산 알림이 오면 A가 즉시 원인 자원을 찾아 정리하고 채널에 공유한다.
- "Free Tier eligible" 표시가 없는 자원은 만들지 않고 먼저 팀에 공유한다.
