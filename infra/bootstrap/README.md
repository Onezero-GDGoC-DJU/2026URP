# AWS 초기 세팅

## 자동 (권장)

```bash
./sgd use aws        # Windows: sgd use aws
./sgd aws login      # IAM 사용자 Access key 입력 (최초 1회, 루트 키 금지)
./sgd up             # 아래 1~5를 자동 실행. 여러 번 실행해도 안전
```

| 단계 | 내용 | 이미 되어 있으면 |
| --- | --- | --- |
| 1 | 자격증명 확인 (루트 계정이면 중단) | — |
| 2 | state 버킷 `student-github-dashboard-tfstate-<계정ID>` 생성 (퍼블릭 차단, 버저닝, 암호화) | 건너뜀 |
| 3 | 1단계 apply: cost, secrets, ingest (`-target`) | db-password, origin-verify가 이미 있으면 건너뜀 |
| 4 | SSM 비밀값 중 생성 가능한 것(webhook-secret, session-secret, origin-verify, db-password, admin-token) 랜덤 생성 | 입력된 값은 유지 |
| 5 | 전체 `plan` → **과금 위험 자원 검사(T15)** → 확인 후 `apply` (network, data, app, web, 배포 번들). DB 비밀번호는 `TF_VAR_db_password`로 넘겨 state에 남지 않음 | 변경 없으면 건너뜀(T13) |

1단계를 따로 두는 이유: RDS 비밀번호와 CloudFront 헤더 값이 SSM에 먼저 있어야 하기 때문이다 ([결정 0002](../../docs/decisions/0002-container-credentials.md)).

금지 자원(NAT, 로드밸런서, Route 53, Secrets Manager, KMS, 추가 EC2/RDS/EIP, 큰 인스턴스 등)이 plan에 있으면 apply하지 않고 중단한다.

### GitHub App 생성 후
```bash
./sgd aws show webhook-secret                                  # App의 Webhook secret 칸에 붙여넣기
./sgd aws secret github-app-key .sgd/secrets/app.pem           # pem을 .sgd/secrets/에 넣고 실행 → SSM 저장 후 삭제
./sgd aws secret github-client-secret                          # 입력 내용이 화면에 보이지 않음
```

## 수동 (sgd를 쓸 수 없을 때)

```bash
./create-state-bucket.sh                                       # state 버킷
cd ../envs/prod
cp terraform.tfvars.example terraform.tfvars                   # 이메일 입력 (커밋 금지)
terraform init -backend-config="bucket=student-github-dashboard-tfstate-<계정ID>"
terraform apply -target=module.cost -target=module.secrets -target=module.ingest
../../bootstrap/put-secret.sh webhook-secret                   # 비밀값 입력 (화면 출력 없음). session-secret,
../../bootstrap/put-secret.sh db-password                      #   origin-verify, admin-token도 같은 방법
export TF_VAR_db_password="$(aws ssm get-parameter --name /student-github-dashboard/db-password --with-decryption --query Parameter.Value --output text)"
terraform plan -out=tfplan                                     # NAT/ALB/Route53/추가 EC2·RDS 없는지 확인
terraform apply tfplan
```

- 수신 Lambda는 webhook secret이 `CHANGE_ME`이거나 32자 미만이면 503을 반환한다. 공개 저장소에 적힌 기본값으로 서명을 위조하는 것을 막기 위해서다.
- Lambda는 secret을 5분 캐시하므로, 값을 바꾼 뒤 최대 5분 동안은 이전 값으로 검증된다.
