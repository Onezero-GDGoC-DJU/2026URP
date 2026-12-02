# GitHub App 만들기 (명세 5장)

**권한은 처음에 전부 넣는다.** 나중에 권한을 늘리면 모든 설치자가 다시 승인해야 한다. 주소(Webhook, Callback, Setup URL)는 언제든 바꿔도 재승인이 필요 없다.

## 0. 준비

- 조직 `Onezero-GDGoC-DJU`의 Owner 계정으로 로그인 (Owner 2명 이상: 명세 5장 충족)
- AWS가 아직 없으면 **Webhook을 끈 상태로 먼저 만들고**, 나중에 주소와 secret을 넣고 켠다.
- 비밀값(App 키 .pem, client secret)은 **SSM에 넣을 수 있을 때 생성**한다. 둘 다 언제든 새로 만들 수 있으니 미리 만들어 PC에 보관하지 않는다.

## 1. 생성 화면 입력값

조직 → Settings → Developer settings → GitHub Apps → **New GitHub App**

| 항목 | 값 |
| --- | --- |
| GitHub App name | `student-github-dashboard` (전 세계에서 고유해야 함. 이미 있으면 접미사. 이름이 설치 링크의 slug가 됨) |
| Homepage URL | 지금: `https://github.com/Onezero-GDGoC-DJU` → CloudFront 생성 후 `sgd aws show github`의 Homepage URL |
| Callback URL | CloudFront 생성 후 `https://<CloudFront>/auth/github/callback` 하나만 둔다 (11/3 적용). 로컬 로그인 개발은 아래 개인 개발용 App 사용 |
| Expire user authorization tokens | ✔ (기본값 유지. 사용자 토큰 8시간 만료, 명세 8장) |
| Request user authorization (OAuth) during installation | ☐ (11/4: 꺼 둔다. 켜면 Setup URL을 쓸 수 없고 설치 직후 GitHub 권한 승인 화면이 한 번 더 나와 설치 가이드와 달라짐. 켜도 api는 설치 완료 화면으로 보냄. 켤지는 명세 5장 기준으로 3인이 정함) |
| Enable Device Flow | ☐ |
| Setup URL | CloudFront 생성 후 `https://<CloudFront>/install/complete`. 지금은 비움 |
| Redirect on update | ✔ (Setup URL을 넣을 때) |
| Webhook → Active | AWS 수신부가 있으면 ✔, 없으면 ☐ |
| Webhook URL | `sgd aws show github`의 Webhook URL (`https://xxxx.execute-api.ap-northeast-2.amazonaws.com/webhook`) |
| Webhook secret | `sgd aws show webhook-secret` 값 (화면에만 붙여넣기) |
| SSL verification | Enable |

**Permissions → Repository permissions** (나머지는 No access)

| 권한 | 값 |
| --- | --- |
| Contents | Read-only |
| Issues | Read-only |
| Metadata | Read-only (자동 필수) |
| Pull requests | Read-only |

Organization permissions, Account permissions: 모두 No access (이메일 권한 불필요: 이메일을 저장하지 않는다).

**Subscribe to events**: ✔ Push, ✔ Pull request, ✔ Pull request review, ✔ Issues (권한을 먼저 고르면 나타난다. installation 계열은 자동 수신).
이미 만든 App은 Settings → Permissions & events에서 Pull request review만 켜면 된다 (11/9 추가. 권한이 그대로라 설치자 재승인이 필요 없다)

**Where can this GitHub App be installed?**: **Any account** (다른 계정/조직 참여자 설치, 명세 5장)

→ **Create GitHub App**

## 2. 만든 뒤

| 값 | 어디서 | 넣는 곳 |
| --- | --- | --- |
| App ID (숫자) | General 상단 | `infra/envs/prod/terraform.tfvars`의 `github_app_id` (비밀 아님) |
| Client ID | General 상단 | `terraform.tfvars`의 `github_client_id` (비밀 아님) |
| Client secret | General → Generate a new client secret | `sgd aws secret github-client-secret` (화면에 한 번만 보임) |
| Private key | General → Private keys → Generate a private key (.pem 다운로드) | `.sgd/secrets/`에 옮긴 뒤 `sgd aws secret github-app-key .sgd/secrets/<파일>.pem` → pem 삭제 |
| 설치 링크 | `https://github.com/apps/<slug>/installations/new` | 안내 페이지(C) |

그다음 `sgd up`(대상 aws, app.env에 ID 반영) → `sgd aws deploy`.

## 3. CloudFront가 생긴 뒤 (11/12 전후)

`sgd aws show github`로 주소를 확인해 App 설정에서 Homepage URL, Callback URL(추가), Setup URL을 수정한다. 재승인 불필요.

## 4. 확인 (시연 기준 #1, #2)

1. 팀 외부 계정으로 설치 링크 접속 → repo 선택 → Install
2. App 설정 → Advanced → **Recent Deliveries**: `installation` 이벤트가 202
3. `sgd send installation.created --bad-signature` → 401 (T7)
4. `sgd check m1 --installation <id>` → 실제 설치가 DB와 `/api/installations`에 들어왔는지 확인 ([m1-demo.md](m1-demo.md))
5. 실제 payload를 `fixtures/github/`에 추가할 때는 이메일 등 개인정보를 지운다 ([fixtures/README.md](../../fixtures/README.md))

## 개발용 App (선택, 팀원 각자)

운영 App의 client secret과 App 키를 팀원에게 나눠주지 않기 위해, 로그인/App JWT를 로컬에서 시험할 사람은 **개인 계정에 개발용 App**을 따로 만든다.

- 이름 예: `sgd-dev-<github-id>`, Callback URL `http://localhost:8000/auth/github/callback`, 권한은 위와 같음, Webhook은 끄거나 터널 주소(`compose/local/README.md`의 터널) 사용
- 값은 `.sgd/local/github.env`(App ID, Client ID, Client secret)와 `.sgd/local/github-app-key.pem`에 넣고 `sgd up` (둘 다 커밋 안 됨)

## 유출이 의심되면

GitHub에서 해당 키/secret을 새로 만들고 이전 것을 삭제 → `sgd aws secret ...`로 교체 → `sgd aws deploy`. 팀 채널에 공유 (명세 9장).

## 다른 조직으로 옮기기

소유권 이전과 새로 만들기, 설치 가이드 링크 교체: [github-app-move.md](github-app-move.md)
