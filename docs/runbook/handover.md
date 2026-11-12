# 운영 인수인계

이 서비스를 넘겨받아 운영할 사람이 처음 읽는 문서다. 자세한 절차는 각 링크를 따라간다.

## 1. 하는 일

- 사업단 팀 프로젝트의 GitHub 저장소 활동(커밋, PR, 이슈, PR 리뷰)을 모아 사업·프로그램별 참여 현황을 보여 준다.
- **팀이 할 일은 설치 가이드(사이트의 `/guide/install`)를 보고 팀 저장소에 GitHub App `student-github-dashboard`를 설치하는 것 하나뿐이다.**
  - 사이트 가입이나 팀 등록은 필요 없다.
  - 설치하면 설치 전 기록까지 자동으로 들어온다 ([결정 0003](../decisions/0003-programs-instead-of-teams.md)).
- 운영자는 관리자 화면에서 저장소를 사업·프로그램에 지정하고 통계를 본다.

```
GitHub ──webhook──▶ API Gateway ─▶ Lambda(서명 검증) ─▶ S3 원본(90일) + SQS ─▶ EC2 worker ─▶ RDS
                                     빠진 이벤트는 worker가 6시간마다 GitHub API로 다시 맞춘다 (reconcile)
사용자 ──▶ CloudFront ─┬─ /api/*, /auth/* ─▶ EC2 api
                       └─ 그 외 ───────────▶ S3 web (화면)
```

## 2. 넘겨받을 것

담당자 이름과 연락처는 이 저장소에 적지 않는다. 사업단 내부 문서로 주고받는다.

| 항목 | 어디 | 넘기는 방법 |
| --- | --- | --- |
| GitHub 조직 `Onezero-GDGoC-DJU` Owner | 조직 Settings → People | 새 담당자를 Owner로 추가한다. Owner는 늘 2명 이상 유지한다. GitHub App, 이미지(GHCR), 이 저장소가 모두 조직 소유라 따로 옮길 것은 없다 |
| AWS 계정 | 리전 ap-northeast-2 | 새 담당자용 IAM 사용자를 만들고 `sgd aws login`으로 키를 넣는다. 루트 키는 쓰지 않는다. 떠나는 사람의 키는 비활성화한다 |
| 비용 알림 이메일 | `infra/envs/prod/terraform.tfvars`의 `alert_email` (커밋 안 됨) | 값을 바꾸고 `sgd up`. 새 주소로 온 SNS 확인 메일에서 Confirm을 누른다 |
| `terraform.tfvars` 파일 전체 | `infra/envs/prod/terraform.tfvars` (커밋 안 됨, 비밀값 없음) | 파일을 그대로 넘긴다. 배포 버전, App ID, Client ID, `collect_enabled`가 들어 있다. 이 파일 없이 `sgd up`을 하면 기본값(v0.1.0, App ID 없음)으로 plan이 나온다 |
| DB 백업 파일 (닫아 둔 경우) | `.sgd/backup/` (커밋 안 됨, 개인정보 있음) | 암호화해서 직접 넘긴다. 받은 사람은 같은 위치에 두고 `sgd aws open` |
| 비밀값 | SSM `/student-github-dashboard/*` | 계정에 그대로 있으므로 옮기지 않는다. 떠나는 사람이 값을 알았다면 9절대로 교체한다 |
| 최고관리자 ID 계정 | 사이트 운영자 로그인 | 지금 최고관리자가 '운영자 계정' 화면에서 새 담당자 계정을 만들거나 `sgd admin bootstrap <id> --target aws`로 만든다. 떠나는 사람의 계정은 비활성화 또는 삭제 |
| 개발 도구 | 새 담당자 PC | Docker Desktop을 설치하고 이 저장소를 clone한 뒤 `sgd`(Windows는 `sgd.cmd`). 나머지 도구는 컨테이너 안에 있다 |

## 3. GitHub App: 바꾸면 모든 팀이 다시 해야 하는 것

설치한 팀이 나중에 다시 할 일이 없도록, 아래 항목은 바꾸지 않는다.

| 하지 말 것 | 이유 |
| --- | --- |
| **권한(Permissions) 추가·변경** | 모든 설치자에게 재승인 요청이 가고, 승인하기 전까지 새 권한을 쓸 수 없다. 지금 권한: Contents, Issues, Metadata, Pull requests (모두 Read-only) |
| **App 삭제** | 모든 설치가 사라진다. 모든 팀이 다시 설치해야 한다 |
| **App 이름 변경** | 설치 주소(`github.com/apps/<이름>`)가 바뀐다. 기존 설치는 유지되지만 가이드의 설치 버튼이 깨진다. 바꿔야 한다면 `web/src/api.js`의 `INSTALL_URL`을 함께 고친다 |
| **"Any account" 설치 허용 끄기** | 조직 밖 계정(학생 개인 계정)에 새로 설치할 수 없게 된다 |

아래는 바꿔도 팀이 할 일이 없다.
- Webhook URL·secret, Callback URL, Setup URL, Homepage URL
- App 키(.pem)·client secret 재발급
- 이벤트(Subscribe to events) 추가: 지금 권한 안의 이벤트만 추가할 수 있다

자세한 설정값은 [github-app.md](github-app.md)에 있다.

## 4. 학기(프로그램)마다 하는 일

1. **사업·프로그램 만들기**: 관리자 화면 → 사업·프로그램 관리에서 연도, 사업, 프로그램 이름을 넣고 모집 중으로 둔다.
2. **팀에 안내**: 사이트 주소의 `/guide/install` 링크를 보낸다. 팀에 전할 것:
   - 저장소 주인이 설치한다.
   - Only select repositories로 팀 저장소만 고른다.
   - 프로젝트가 끝날 때까지 App을 지우지 않는다.
3. **설치 확인**: 관리자 화면 → 저장소 통계에서 팀 명단과 저장소·설치 계정을 맞춰 본다. 빠진 팀이 있으면 다시 안내한다.
4. **프로그램 지정**: 저장소를 눌러 프로그램을 지정한다. 학생이 가입했다면 '내 저장소'에서 직접 지정할 수도 있다.
5. **끝나면**: 프로그램의 모집을 닫는다. 기록은 그대로 남는다. 수집을 멈추려면 팀이 App을 지우거나, 운영자가 `sgd app list`, `sgd app uninstall <번호>`로 설치를 지운다.

## 5. 매주 하는 일

- **비용 확인**: [deploy.md](deploy.md)의 "비용 확인". Budgets 알림 메일이 오면 바로 확인한다.
  - 지금 AWS 계정은 무료 크레딧이 없는 유료 플랜이다 (2026-11-12 확인). EC2와 RDS를 켜 두면 한 달 45~50달러쯤 나온다 (추정).
  - 수집을 쉬는 동안에는 `sgd aws pause`로 EC2와 RDS를 끄고, 다시 열 때 `sgd aws resume`으로 켠다. 꺼 둔 동안에도 팀은 App을 설치할 수 있다. 조건과 주의할 점은 [deploy.md](deploy.md)의 "일시 중지와 재가동"에 있다.
  - 오래 쉴 때는 `sgd aws close`로 EC2, 퍼블릭 IP, RDS를 지운다 (DB는 `.sgd/backup/`에 백업된다). 다시 열 때는 `sgd aws open`이다. [deploy.md](deploy.md)의 "닫기와 다시 열기"에 있다.
- **상태 확인**: `sgd status` (대상 aws)로 EC2·RDS 상태를 보고, 컨테이너는 [deploy.md](deploy.md) "EC2 들여다보기"의 `docker compose -p sgd ps`, `logs worker`로 본다.
- **reconcile 확인**: 관리자 화면 → 저장소 통계 위쪽에서 마지막 reconcile 결과를 본다.

## 6. 문제가 생기면

| 증상 | 확인 | 조치 |
| --- | --- | --- |
| 팀 활동이 안 보임 | 관리자 화면에 그 저장소가 있는지, 상태가 '수집 중'인지 확인한다 | 저장소가 없으면 팀이 그 저장소를 선택하지 않은 것이다. GitHub 설정 → Applications → Configure에서 추가하게 한다 |
| 최근 활동만 빠짐 | GitHub App 설정 → Advanced → Recent Deliveries에서 실패한 전달이 있는지 본다 | 관리자 화면의 **GitHub과 다시 맞추기**를 누른다. 누르지 않아도 6시간 안에 자동으로 채워진다 |
| 팀 화면에 Install 대신 Request만 보임 | 조직 저장소인데 설치하는 사람이 Owner가 아니다 | 조직 Owner가 조직 Settings → GitHub Apps에서 요청을 승인한다 |
| worker가 멈춤 | [deploy.md](deploy.md) "EC2 들여다보기"의 worker 로그 | `sudo sgd-deploy` 또는 `sgd aws deploy`. 큐가 4일 동안 보관하고, reconcile이 최대 30일을 다시 읽으므로 그 안에 살리면 빠지는 것이 없다 |
| 운영자가 잠김, OTP 기기를 잃음 | 감사 기록 | 다른 최고관리자가 OTP를 초기화하거나 `sgd admin reset <id> --target aws` |
| 화면에 '지금은 로그인과 활동 조회를 쉬고 있습니다'가 나옴, 로그인 버튼이 없음 | `sgd status` (대상 aws)에서 EC2·RDS가 stopped인지, 닫힌 상태인지 본다 | 일부러 꺼 둔 것이면 정상이다. 다시 열려면 꺼 둔 경우 `sgd aws resume`, 닫은 경우 `sgd aws open` |
| 배포 뒤 이상 | `sgd test e2e` (대상 aws) | 이전 버전으로 `sgd aws deploy --version vX`를 실행한다. 단, 새 DB 마이그레이션이 들어간 버전은 이전 이미지로 되돌릴 수 없다. 그때는 고친 새 버전을 배포한다 |

## 7. 배포

- **api·worker 배포**:
  1. main에 merge한다.
  2. `git tag -a vX.Y.Z -m ...`, `git push origin vX.Y.Z`
  3. Actions의 images가 성공했는지 확인한다.
  4. `sgd aws deploy --version vX.Y.Z`
- **화면(web) 배포**: `web`에서 `npm run build`를 한 뒤 `sgd web deploy --target aws`. 화면은 이미지와 따로 배포하므로, 화면을 고쳤으면 이 단계도 한다.
- 인프라는 `infra/`의 Terraform으로만 바꾼다. 콘솔에서 자원을 만들지 않는다. 과금 자원 금지 목록은 [CLAUDE.md](../../CLAUDE.md)와 [CONTRIBUTING.md](../../CONTRIBUTING.md)에 있다.

## 8. 서비스를 옮기거나 끝낼 때

- **다른 AWS 계정으로 옮김**:
  1. `sgd up`으로 새로 만든다.
  2. DB를 옮긴다 ([deploy.md](deploy.md) "종료"의 `pg_dump`).
  3. GitHub App 설정에서 Webhook URL·secret, Callback URL, Setup URL, Homepage URL을 새 주소로 바꾼다.
  - 팀은 할 일이 없다. 사이트 주소(CloudFront)가 바뀌므로 가이드 링크만 다시 알린다.
- **종료**:
  1. [deploy.md](deploy.md) "종료" 순서를 따른다 (최종 `pg_dump` → destroy → 다음 달 Billing 확인).
  2. GitHub App은 지우기 전에 팀들에게 알린다. 지우면 모든 설치가 사라진다.

## 9. 비밀값 교체

[github-app.md](github-app.md) "유출이 의심되면"과 [deploy.md](deploy.md) "자주 하는 일"을 따른다 (`sgd aws secret <이름>` → `sgd aws deploy`).
- `session-secret`을 바꾸면 모든 로그인이 끊긴다. 운영자는 OTP도 다시 등록해야 한다 ([backend/api/README.md](../../backend/api/README.md)).

## 10. 문서 지도

| 알고 싶은 것 | 문서 |
| --- | --- |
| 설계 기준, 시험 항목 | [명세서](../spec/student-github-dashboard-spec-v1.0.md), [결정 기록](../decisions/) |
| 데이터·API 계약 | [docs/contracts](../contracts/README.md) |
| 배포, 비용, EC2 접속, 종료 | [deploy.md](deploy.md) |
| GitHub App 설정 | [github-app.md](github-app.md) |
| GitHub App을 다른 조직으로 옮기기, 설치 가이드 Pages 링크 | [github-app-move.md](github-app-move.md) |
| 운영자 계정, 직위, 로그인 | [backend/api/README.md](../../backend/api/README.md) |
| 수집, backfill, reconcile | [backend/worker/README.md](../../backend/worker/README.md) |
| 로컬 개발 환경 | [compose/local/README.md](../../compose/local/README.md) |
