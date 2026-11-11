# 배포와 운영 (A)

AWS에 반영하는 사람은 A 한 명이다 (명세 13-1). 팀원은 코드를 merge하고 태그를 push하면 된다.

## 전체 흐름

```
B/C: main에 merge → git tag vX.Y.Z → push
       │
       ▼ .github/workflows/images.yml
GHCR: ghcr.io/onezero-gdgoc-dju/student-github-dashboard-{api,worker}:vX.Y.Z
       │
       ▼ A: sgd aws deploy --version vX.Y.Z
Terraform: tfvars app_version 변경 → apply → S3 deploy/app.env 갱신
SSM Run Command: EC2에서 sgd-deploy 실행 → 비밀값 다시 읽기 → 이미지 pull → compose up
       │
       ▼
확인: sgd test e2e   (/api/version = vX.Y.Z, T4)
```

## 처음 한 번

1. AWS 자격증명: `sgd aws login` (IAM 사용자 키. 루트 키 금지)
2. `sgd use aws` → `sgd up`
   - state 버킷 → tfvars(알림 이메일) → **1단계** cost/secrets/ingest → 비밀값 생성 → **2단계** network/data/app/web/배포 번들
   - plan마다 금지 자원 검사(T15) 후 확인을 받고 apply한다. RDS·CloudFront 생성에 10~20분 걸린다.
3. SNS 구독 확인 메일에서 Confirm
4. GitHub App 설정: [github-app.md](github-app.md)
5. **GHCR 패키지 공개**: 첫 이미지 push 후 GitHub 조직 → Packages → `student-github-dashboard-api`(와 `-worker`) → Package settings → Change visibility → Public.
   조직 Settings → Packages에서 public 패키지 생성이 막혀 있으면 먼저 허용한다. 비공개로 두면 EC2가 이미지를 받지 못한다.
6. `git tag v0.1.0 && git push origin v0.1.0` → Actions의 images 성공 확인 → `sgd aws deploy`
7. `sgd status`, `sgd test` (대상 aws)

> Dockerfile이 아직 없으면 api는 stub 이미지로 배포되고 worker는 건너뛴다. 그래도 `/api/health`, CloudFront → Caddy 경로는 확인할 수 있다.

## 자주 하는 일

| 하고 싶은 일 | 명령 |
| --- | --- |
| 새 버전 배포 (T4) | `sgd aws deploy --version v0.2.0` |
| 같은 버전 재배포 (비밀값 바꾼 뒤 등) | `sgd aws deploy` |
| 웹(SPA) 배포 | `npm run build` 등으로 `web/dist` 생성 → `sgd web deploy --target aws` |
| GitHub App 설정값 확인 | `sgd aws show github` |
| 비밀값 교체 | `sgd aws secret <이름>` → `sgd aws deploy` |
| 수집을 쉬는 동안 EC2·RDS 끄기 / 다시 켜기 | `sgd aws pause` / `sgd aws resume` (아래 "일시 중지와 재가동") |
| 오래 쉴 때 EC2·퍼블릭 IP·RDS 지우기 / 다시 만들기 | `sgd aws close` / `sgd aws open` (아래 "닫기와 다시 열기") |
| 운영 DB를 PC로 백업 | `sgd aws backup` (`.sgd/backup/`, 복원 시험 포함) |
| 재생성 시험 (T14) | `infra/envs/prod`에서 `terraform apply -replace=module.app.aws_instance.app` (sgd 툴박스 안이나 A의 PC) |
| 변경 없음 확인 (T13) | `sgd up` → "변경 없음" |

## EC2 들여다보기

SSH는 닫혀 있다. AWS 콘솔 → EC2 → 인스턴스 → 연결 → **Session Manager** (조회 목적이라 콘솔 사용 허용 범위).

```bash
sudo journalctl -u sgd-deploy -n 100        # 배포 로그
sudo cat /var/log/sgd-bootstrap.log         # 최초 부팅 로그
cd /opt/sgd && sudo docker compose -p sgd ps
sudo docker compose -p sgd logs --tail 100 worker
sudo sgd-deploy                             # 수동 재배포
```

RDS는 퍼블릭 접근이 꺼져 있다. 직접 조회가 필요하면 Session Manager로 EC2에 들어가 `docker run --rm -it postgres:17-alpine psql "host=<rds_address> user=dashboard dbname=dashboard sslmode=require"`.

## 일시 중지와 재가동 (비용 줄이기)

켜 둔 시간만큼 과금되는 것은 EC2와 RDS뿐이다. 수집을 쉬는 동안에는 둘을 끈다. 지우는 것이 아니라서 데이터와 주소(EIP, RDS 주소, CloudFront)는 그대로다.

```bash
sgd aws pause     # EC2 → RDS 순서로 끈다 (RDS는 5~10분)
sgd aws resume    # RDS → EC2 순서로 켜고 api가 응답할 때까지 기다린다
```

| 꺼 둔 동안 | 상태 |
| --- | --- |
| App 설치, webhook 수신 | 동작한다 (API Gateway → Lambda → S3 원본 90일, 큐 4일) |
| 홈, 설치 가이드, 설치 완료 화면 | 동작한다 (S3·CloudFront). 로그인 버튼은 숨는다 |
| 로그인, 내 저장소, 관리자 화면 | 안 된다 ('쉬고 있습니다' 안내가 나온다) |
| 활동 저장, backfill, reconcile | 멈춘다. 다시 켜면 이어서 한다 |
| 비용 | 퍼블릭 IP 1개와 디스크 값만 나온다 (2026-11 단가로 월 8달러쯤. 켜 두면 45~50달러쯤) |

- **RDS는 AWS가 7일 뒤 자동으로 다시 켠다.** 계속 꺼 두려면 그 뒤 `sgd aws pause`를 다시 실행한다. 다시 켜지는 시각은 `sgd status`에 나온다.
- **4일 넘게 껐다가 켜면 큐에서 사라진 이벤트가 있다.**
  - 활동(커밋, PR, 이슈, 리뷰)은 backfill과 관리자 화면의 'GitHub과 다시 맞추기'(최대 30일)가 채운다.
  - **그동안 새로 설치한 팀은 자동으로 채워지지 않는다** (설치 이벤트를 다시 읽는 기능이 아직 없다). 켜기 전에 worker에 설치 목록 대조를 넣거나, 켠 뒤 `sgd app list`와 관리자 화면의 저장소 목록을 맞춰 본다.
- 꺼 둔 동안에는 `sgd aws deploy`, `sgd admin ... --target aws`, `sgd test e2e`(대상 aws)를 쓸 수 없다. 화면 배포(`sgd web deploy --target aws`)는 된다.
- 꺼 둔 동안 '큐 지연' 알람(queue-oldest-over-10m)이 울리는 것은 정상이다.
- 시험 기록 (2026-11-12): EC2를 껐다 켰을 때 컨테이너 3개가 자동으로 올라왔고 11초 만에 api가 응답했다. 꺼진 동안 화면은 정상이었고 webhook 주소는 서명 없는 요청에 401을 돌려줬다.

퍼블릭 IP와 디스크 값까지 없애려면 아래 "닫기와 다시 열기"를 쓴다.

## 닫기와 다시 열기 (비용 0)

끄기만 하면 퍼블릭 IP와 디스크 값이 남고 RDS가 7일 뒤 다시 켜진다. 오래 쉴 때는 EC2, 퍼블릭 IP, RDS를 지운다.

```bash
sgd aws close    # 켜기 → api·worker 멈춤 → DB 백업과 복원 시험 → Terraform으로 EC2, 퍼블릭 IP, RDS 삭제
sgd aws open     # Terraform으로 다시 만들고 가장 최근 백업을 복원한다 (20분쯤)
```

- `close`는 plan을 두 번 보여 주고 확인을 받는다. 첫 번째는 RDS 삭제 보호 해제, 두 번째는 삭제 8개와 CloudFront 수정이다. 백업이나 복원 시험이 실패하면 아무것도 지우지 않는다.
- 닫힌 상태는 `terraform.tfvars`의 `collect_enabled = false`다. 이 상태에서 `sgd up`을 실행해도 다시 만들지 않는다.
- **그대로 남는 것**: 수신(API Gateway, Lambda, S3 원본, SQS), 화면과 CloudFront 주소, 네트워크, SSM 비밀값. GitHub App 설정과 팀의 설치는 건드리지 않는다.
- **백업 파일**: `.sgd/backup/db-<시각>.dump`와 같은 이름의 `.json`(표마다 행 수, sha256).
  - 가입 정보(이름, 학번, 학과)와 운영자 계정(비밀번호 해시, OTP)이 들어 있다. git, 공유 폴더, 메신저에 올리지 않는다.
  - 이 파일이 없으면 가입 정보, 운영자 계정, 사업·프로그램 지정, 감사 기록을 되살릴 수 없다. PC 밖 한 곳에 더 보관한다.
  - 설치 목록과 활동(커밋, PR, 이슈, 리뷰)은 GitHub에 남아 있어 다시 열 때 다시 읽는다.
- `sgd aws backup`만 따로 실행할 수 있다 (EC2와 RDS가 켜져 있을 때). `sgd aws restore --check`는 운영 RDS의 임시 DB에 복원해 행 수만 비교하고 지운다.
- **완전히 0으로 하려면**: 닫아 둔 동안에도 webhook 요청 수만큼 API Gateway와 S3 요금이 조금 나온다. GitHub App 설정 → Webhook의 Active를 끄면 요청이 오지 않는다. 팀의 설치에는 영향이 없다. 다시 열 때 켠다.
- **다시 연 뒤**: Webhook Active 켜기 → `sgd test e2e`(대상 aws) → 관리자 화면 'GitHub과 다시 맞추기'. 닫아 둔 동안 새로 설치한 팀은 위 "일시 중지와 재가동"처럼 설치 목록 대조가 필요하다.
- 시험 기록 (2026-11-12):
  - 운영 DB를 백업해 운영 RDS의 임시 DB와 로컬 PostgreSQL 17에 복원했고 행 수가 같았다 (표 17개, 행 159개).
  - `terraform plan`: 지금 설정에서는 변경 0건(주소 이동만), 닫는 설정에서는 삭제 8건과 수정 2건이었다.
  - `sgd aws open`의 새 RDS 생성과 복원은 아직 해 보지 않았다.

## 비용 확인 (매주 목요일, T12)

Billing → Bills/Free Tier 화면 캡처. Budgets 알림 2개 동작 확인. 알림이 오면 `sgd status`와 Billing의 서비스별 금액으로 원인을 찾는다.

## 종료 (11/30, 명세 2-5)

1. 최종 `pg_dump`: A의 PC에 Session Manager 플러그인을 설치하고 EC2를 거쳐 RDS로 포트 포워딩한 뒤 덤프한다 (추가 자원 없음).
   ```bash
   aws ssm start-session --target <app_instance_id> --document-name AWS-StartPortForwardingSessionToRemoteHost \
     --parameters host=<rds_address>,portNumber=5432,localPortNumber=15432
   pg_dump "host=localhost port=15432 user=dashboard dbname=dashboard sslmode=require" -Fc -f final.dump
   ```
2. tfvars: `rds_deletion_protection = false`, 모듈 `force_destroy = true` → apply
3. `terraform destroy`, SSM 파라미터와 state 버킷 정리
4. 다음 달 초 Billing 재확인
