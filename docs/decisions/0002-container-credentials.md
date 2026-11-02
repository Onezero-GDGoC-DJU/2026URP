# 0002. 컨테이너별 자격증명 분리와 비밀값 주입 방식

- 날짜: 2026-11-02
- 작성: A (인프라/수신)
- 상태: 제안 (PR 리뷰로 확정)

## 1. api 컨테이너는 AWS 자격증명을 갖지 않는다

**배경**: 명세 9장은 "App 키는 워커만 읽는다, API 컨테이너의 App 키 접근 거부"를 요구한다. 그런데 EC2에는 IAM 역할이 하나뿐이고(인스턴스 프로파일), 그 역할은 워커를 위해 SSM `github-app-key` 읽기 권한을 가진다. 같은 EC2의 어떤 컨테이너든 IMDS(169.254.169.254)에서 이 역할의 자격증명을 받을 수 있다면, api도 App 키를 읽을 수 있다.

**결정**
- IMDS는 v2만 허용하고 hop limit을 2로 둔다 (worker 컨테이너가 역할 자격증명을 받기 위함).
- api와 worker를 서로 다른 Docker 네트워크(172.30.1.0/24, 172.30.2.0/24)에 두고, 배포 스크립트가 **api 대역 → IMDS 요청을 iptables로 거부**한다.
- 그 결과 api는 AWS를 직접 호출할 수 없다. AWS가 필요한 기능(관리자 파이프라인 상태, reconcile 요청)은 DB를 거쳐 worker가 처리한다.
- 로컬 compose도 api에 AWS 환경변수를 주지 않아 같은 조건에서 개발한다.

**대안**: IMDS hop limit 1(모든 컨테이너 차단) + worker에 장기 액세스 키 → 장기 키 확산이라 제외. 컨테이너별 IAM 역할(ECS) → EC2 단일 구성(명세 4장)과 맞지 않음.

## 2. 비밀값은 EC2 호스트가 SSM에서 읽어 파일로 주입한다

**결정**: 부팅/배포 때 `deploy.sh`(root)가 SSM에서 읽어 `/opt/sgd/secrets/`에 서비스별 파일로 쓴다.

| 파일 | 받는 컨테이너 | 값 |
| --- | --- | --- |
| `caddy.env` | caddy | `origin-verify` |
| `api.env` | api | `db-password`, `session-secret`, `github-client-secret`, `admin-token` |
| `worker.env` | worker | `db-password` |
| `github-app-key.pem` | worker (`/run/secrets/github-app-key`) | `github-app-key` |

- App 키는 환경변수가 아니라 파일(`GITHUB_APP_PRIVATE_KEY_FILE`)로 준다. 여러 줄 PEM이 환경변수 전달 중 깨지는 문제를 피하고, worker에만 마운트하기 위해서다.
- EC2 역할에는 관리형 정책 `AmazonSSMManagedInstanceCore`를 붙이지 않는다. 이 정책에는 `ssm:GetParameter(*)`가 있어 Lambda 전용인 `webhook-secret`까지 읽을 수 있게 된다. Session Manager/Run Command에 필요한 동작만 직접 허용하고, `webhook-secret`은 명시적으로 거부한다.

## 3. 비밀값 1개 추가: `admin-token`

**배경**: 명세 8장의 M1 `GET /api/installations`는 "임시 관리자 토큰(환경변수)"을 쓰는데, 운영에서 그 값을 둘 곳이 명세 4장의 SSM 6개 목록에 없다.

**결정**: SSM `/student-github-dashboard/admin-token`(SecureString, 무료 표준 티어)을 추가하고 `sgd`가 랜덤 생성한다. P0에서 ADMIN 로그인으로 바뀌면 삭제할 수 있다.

## 4. RDS 비밀번호는 state에 남기지 않는다

**결정**: Terraform 1.11의 write-only 속성(`password_wo`)과 ephemeral 변수로 넘긴다. 값은 SSM `db-password`에 있고 `sgd`가 `TF_VAR_db_password`로 주입한다. 그래서 처음 세팅은 2단계다: (1) cost/secrets/ingest 적용 → 비밀값 생성 → (2) 나머지 적용. `sgd up`(대상 aws)이 자동으로 처리한다.

`origin-verify`는 CloudFront 오리진 헤더 설정에 들어가므로 state에 남는 것을 피할 수 없다. state 버킷 접근은 A(와 백업 관리자)로 제한한다 (명세 13-7).
