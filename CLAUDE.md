# CLAUDE.md

AI 코딩 도구가 이 저장소에서 작업할 때 지킬 규칙. 사람용 상세 지침은 [CONTRIBUTING.md](CONTRIBUTING.md), 기준 문서는 [docs/spec/student-github-dashboard-spec-v1.0.md](docs/spec/student-github-dashboard-spec-v1.0.md).

## 프로젝트
GitHub App webhook → API Gateway → Lambda(서명 검증) → S3 raw + SQS(+DLQ) → EC2 워커 → RDS PostgreSQL. 리전 ap-northeast-2. 사용자 접속은 CloudFront 기본 도메인 하나.

## 규칙
- `main` 직접 push 금지. 브랜치 + PR.
- 인프라는 `infra/`의 Terraform으로만 변경. 콘솔/CLI로 자원을 만드는 명령을 제안하거나 실행하지 않는다 (예외: 비밀값 `aws ssm put-parameter`, state 버킷 bootstrap 스크립트). `terraform apply`는 실행하지 않는다.
- 과금 자원 금지: NAT Gateway, ALB/NLB, Route 53, Interface VPC Endpoint, Secrets Manager, 고객관리형 KMS, RDS Multi-AZ/Aurora, 추가 EC2/RDS/EIP/EBS, WAF, X-Ray.
- 비밀값을 코드, 테스트, 로그, 이미지, 커밋에 넣지 않는다. SSM `/student-github-dashboard/*`에서 읽는다.
- api/worker 설정은 환경변수로만 받는다. 이름과 권한 경계는 `docs/contracts/runtime.md` (api는 AWS 자격증명 없음, App 키는 worker만).
- `docs/contracts/`와 명세 7장(SQS 메시지, DB 스키마, 공개 JSON)은 3인 합의 없이 바꾸지 않는다. 바꿔야 하면 변경 이유를 사람에게 알린다.
- DB에 커밋 이메일, 코드, diff를 저장하지 않는다. repo는 숫자 `repo_id`로 식별한다.
- 이벤트 처리는 멱등이어야 한다 (`delivery_id` 중복 방지, `UNIQUE(repo_id, kind, ref)` upsert).
- 서명 검증 실패 요청은 어떤 저장소에도 쓰지 않고 401.
