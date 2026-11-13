# 사업단 조직에 GitHub App 만들기 (조직 Owner용)

학생 팀 저장소의 GitHub 활동(커밋, PR, 이슈, 리뷰)을 수집하는 GitHub App을 사업단 조직에 새로 만드는 순서입니다. 조직 Owner 계정으로 한 번만 하면 되고, 10분쯤 걸립니다.

- 이 화면에서는 **비밀값(키, secret)을 만들지 않습니다.** 서버 주소와 비밀값은 운영 담당 학생이 App 관리자 권한으로 직접 넣습니다 (3장).
- 만든 뒤 담당 학생에게 알려 주실 것은 **App 이름** 하나입니다.
- 어려우시면 담당 학생에게 조직 Owner 권한을 잠시 주시고, 끝나면 App manager로 낮춰 주셔도 됩니다.

## 1. App 만들기

1. GitHub 오른쪽 위 프로필 사진 → **Your organizations** → 사업단 조직 오른쪽의 **Settings**
2. 왼쪽 메뉴 맨 아래 **Developer settings** → **GitHub Apps** → **New GitHub App**
3. 아래 표대로 입력합니다. 표에 없는 항목은 기본값 그대로 둡니다.

| 항목 | 입력값 |
| --- | --- |
| GitHub App name | 담당 학생과 정한 이름 (예: `dju-swcu-github-dashboard`). GitHub 전체에서 하나뿐이어야 해서, 이미 쓰는 이름이면 오류가 납니다. 그때는 뒤에 `-app` 등을 붙입니다 |
| Description | `SW중심대학 학생 팀 프로젝트의 GitHub 활동을 수집합니다. 저장소 읽기 전용이며 코드는 저장하지 않습니다.` |
| Homepage URL | `https://dju-swcu.github.io/student-github-dashboard/` |
| Callback URL | 비워 둡니다 |
| Expire user authorization tokens | ✔ (기본값) |
| Request user authorization (OAuth) during installation | ☐ 체크하지 않습니다 |
| Enable Device Flow | ☐ |
| Setup URL | 비워 둡니다 |
| Webhook → **Active** | ☐ **체크를 풉니다.** 기본으로 체크되어 있습니다. 풀면 Webhook URL과 secret 칸이 사라집니다 |

4. **Permissions** → **Repository permissions**에서 아래 4개만 바꿉니다. 나머지는 모두 `No access`입니다.

| 권한 | 값 |
| --- | --- |
| Contents | Read-only |
| Issues | Read-only |
| Metadata | Read-only (자동으로 정해집니다) |
| Pull requests | Read-only |

   - **Organization permissions**, **Account permissions**는 손대지 않습니다 (모두 `No access`).
   - **Subscribe to events**는 Webhook을 끄면 고를 수 없습니다. 담당 학생이 나중에 켭니다.

5. **Where can this GitHub App be installed?** → **Any account**
   - 학생 팀 저장소는 학생 개인 계정이나 학생이 만든 조직에 있어서, 사업단 조직에만 설치할 수 있게 하면 쓸 수 없습니다.
6. **Create GitHub App**

만들고 나면 App 설정 화면(General)이 열립니다. 이 화면에서 **Generate a private key**, **Generate a new client secret**은 누르지 않습니다. 담당 학생이 서버에 바로 넣을 수 있을 때 만듭니다.

## 2. 담당 학생을 App 관리자로 지정

담당 학생이 이 App의 설정만 바꿀 수 있게 합니다. App 관리자는 조직의 다른 설정, 저장소, 구성원은 건드릴 수 없고, App을 설치하거나 지울 수도 없습니다.

1. 사업단 조직 **Settings** → **Developer settings** → **GitHub Apps**
2. 방금 만든 App의 아이콘을 누릅니다.
3. 왼쪽 메뉴 **App managers**
4. 아래 검색칸에 담당 학생의 GitHub 아이디를 입력하고 **Grant**

그다음 담당 학생에게 **App 이름**을 알려 주시면 됩니다. 설치 주소는 `https://github.com/apps/<App 이름>`입니다.

## 3. 담당 학생이 이어서 하는 일 (참고)

교수님이 하실 일은 아닙니다. 무엇이 바뀌는지 알고 계시도록 적어 둡니다.

- App 설정에 서버 주소(Setup URL, Callback URL, Webhook URL)와 Webhook secret을 넣고, Webhook과 이벤트 4개(Push, Pull request, Pull request review, Issues)를 켭니다. 권한은 1장과 같아서 이미 설치한 팀에게 다시 승인받을 일이 없습니다.
- App 키와 client secret을 만들어 서버(AWS)에 바로 저장합니다. 메일이나 메신저로 주고받지 않습니다.
- 설치 가이드 페이지(`https://dju-swcu.github.io/student-github-dashboard/`)와 서비스 화면의 설치 링크, App 이름을 새 App으로 바꿉니다.
- 기존 App(`student-github-dashboard`, 일영 동아리 조직 소유)을 설치한 팀이 있으면 새 App으로 다시 설치하도록 안내하고, 모두 옮긴 뒤 기존 App을 지웁니다.

자세한 순서: [github-app-move.md](github-app-move.md) 3~4장.

## 이 App이 하는 일과 하지 않는 일

- 학생 팀이 직접 고른 저장소에만 설치됩니다. 사업단 조직의 저장소에는 설치하지 않습니다.
- 커밋, PR, 이슈의 제목·상태·시각·링크, PR 리뷰의 상태·시각, 작성자의 GitHub 아이디를 저장합니다.
- 코드 내용, diff, 리뷰 본문, 이메일 주소는 저장하지 않습니다. 저장소에 쓰는 권한도 없습니다.
- GitHub이 보내는 원본 이벤트는 90일 동안 보관한 뒤 지웁니다.

## 확인

- [ ] App 이름 아래에 사업단 조직 이름이 보인다 (App 공개 페이지 `https://github.com/apps/<App 이름>`의 Developer 항목)
- [ ] Repository permissions가 읽기 4개뿐이다
- [ ] Any account로 되어 있다
- [ ] App managers에 담당 학생이 있다
- [ ] 사업단 조직 Owner가 2명 이상이다 (한 분이 자리를 비워도 App을 관리할 수 있게)
