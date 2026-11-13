# GitHub App을 사업단 조직으로 옮기기

운영 GitHub App `student-github-dashboard`는 지금 `Onezero-GDGoC-DJU` 조직 소유다. 이 문서는 App을 사업단 조직(예: `DJU-SWCU`)으로 옮기고, GitHub Pages 설치 가이드의 링크를 맞추는 순서다.

- 처음 만드는 방법과 설정값: [github-app.md](github-app.md)
- 설치 가이드 Pages: https://dju-swcu.github.io/student-github-dashboard/ (저장소 `DJU-SWCU/student-github-dashboard`, 브랜치 `guide-pages`의 `docs/`)

## 0. 방법 고르기

| | A. 소유권 이전 (권장) | B. 새로 만들기 |
| --- | --- | --- |
| 팀의 기존 설치 | 그대로 남는다 | 모든 팀이 새 App을 다시 설치해야 한다 |
| App 이름, 설치 링크 | 그대로 (`apps/student-github-dashboard`) | 바뀐다. 같은 이름은 옛 App을 지우기 전에는 쓸 수 없다 |
| App ID, Client ID, 키 | 그대로 (같은 App이고 주인만 바뀐다) | 모두 새로 받아 SSM과 `terraform.tfvars`에 넣는다 |
| Pages 링크 | 바꿀 필요 없다 | 바꾼다 (4장) |
| 걸리는 시간 | 10분 | 1시간 + 팀마다 재설치 |

**A를 권장한다.** B는 이름을 바꾸고 싶거나, 이전이 막혔을 때만 쓴다.

어느 쪽이든 이전 결과를 바로 확인할 수 있도록, 운영이 닫혀 있는 지금(EC2·RDS 없음, Webhook Active 꺼짐) 하는 것이 가장 안전하다. 닫혀 있는 동안에는 webhook이 오지 않으니 놓치는 이벤트가 없다.

## 1. 교수님께 받을 권한

| 하는 일 | 필요한 권한 |
| --- | --- |
| A. 이전 받기 | 사업단 조직의 **Owner**. 이전하는 사람은 지금 App의 주인 조직(`Onezero-GDGoC-DJU`)에서도 Owner(또는 App manager)여야 한다 |
| B. 새 App 만들기 | 사업단 조직의 **Owner** |
| 만든 뒤 설정 관리만 | 사업단 조직의 **GitHub App manager** (Owner가 조직 Settings → Developer settings → GitHub Apps에서 지정. 설치·삭제 권한은 없다) |

- Owner 권한을 오래 두기 어렵다면: 이전·생성할 때만 Owner를 받고, 끝나면 App manager로 낮춰 달라고 부탁한다.
- 교수님이 직접 하실 수도 있다. A는 2장을 보여 드리고, B는 Owner용 생성 가이드 [github-app-create-org.md](github-app-create-org.md)를 드린다 (비밀값 없이 App만 만들고 담당 학생을 App manager로 지정하는 순서).
- 사업단 조직에 Owner가 2명 이상인지 확인한다 (명세 5장: 한 사람이 빠져도 관리할 수 있게).

요청 예시:

> 교수님, 학생 GitHub 활동 수집 App을 사업단 조직(DJU-SWCU)으로 옮기려고 합니다. 옮기는 동안만 조직 Owner 권한을 주시고, 끝나면 GitHub App manager로 바꿔 주시면 됩니다. App 권한은 저장소 읽기 전용이고, 이미 설치한 팀은 다시 설치할 필요가 없습니다.

## 2. A. 소유권 이전

1. 이전 전 기록 (나중에 같은지 비교한다)
   - App 공개 정보: `gh api apps/student-github-dashboard --jq '{id, slug, owner: .owner.login}'`
   - 설치 수: App 설정 → **Install App** 탭, 또는 운영 DB 백업 `.sgd/backup/*.json`의 `installations` 행 수
2. `Onezero-GDGoC-DJU` 조직 → Settings → Developer settings → GitHub Apps → `student-github-dashboard` → **Edit**
3. 왼쪽 **Advanced** → **Transfer ownership**
4. App 이름 `student-github-dashboard`를 입력하고, 새 주인에 사업단 조직 이름을 입력한다.
   - 목록에서 고를 때 **Organization**인지 확인한다 (같은 이름의 Enterprise가 있을 수 있다).
   - 설치가 지워진다는 경고가 나오면 **멈추고** 어떤 설치인지 확인한다 (보통 옛 조직에 App을 설치해 둔 경우다).
5. **Transfer this GitHub App**
6. 이전 뒤 확인
   - `gh api apps/student-github-dashboard --jq '{id, slug, owner: .owner.login}'` → `id`, `slug`는 1번과 같고 `owner`만 사업단 조직
   - 사업단 조직 → Settings → Developer settings → GitHub Apps에 App이 보인다
   - **General**: Homepage URL, Callback URL, Setup URL, Webhook URL이 그대로다
   - **Permissions & events**: 읽기 권한 4개와 이벤트 4개(Issues, Pull request, Pull request review, Push)가 그대로다
   - **Install App**: 설치 수가 1번과 같다
7. 바꿀 것
   - **Homepage URL**: Pages 가이드 주소로 바꾸는 것을 권한다 (선택)
   - `docs/runbook/github-app.md`, `docs/runbook/handover.md`의 조직 이름 `Onezero-GDGoC-DJU` → 사업단 조직
   - 설치 가이드 STEP 1 화면 예시(`install-1-app.png`)의 "Developer" 줄에 옛 조직 이름이 보인다. 다시 찍을지는 선택이다 (설치에는 영향 없음)

App ID, 키, 설치 링크가 그대로이므로 AWS(SSM, `terraform.tfvars`)와 Pages 링크는 바꿀 필요가 없다.

## 3. B. 새로 만들기

### 3-1. 이름 정하기

App 이름은 GitHub 전체에서 하나뿐이다. `student-github-dashboard`는 옛 App이 쓰고 있다.

- **새 이름을 쓰는 경우** (예: `dju-swcu-github-dashboard`): 옛 App과 잠시 함께 둘 수 있다. 팀이 새 App을 설치한 뒤 옛 App을 지운다.
- **같은 이름을 쓰는 경우**: 옛 App을 먼저 지워야 한다. 지우는 순간 모든 팀의 설치가 사라진다. 권하지 않는다.

이름이 설치 링크의 slug가 된다: `https://github.com/apps/<새 slug>`.

### 3-2. 만들기

사업단 조직 → Settings → Developer settings → GitHub Apps → **New GitHub App**

교수님이 만드신다면 [github-app-create-org.md](github-app-create-org.md)대로 Webhook을 끈 채 만들고 App manager로 지정받은 뒤, 아래 표의 주소와 secret, 이벤트 4개를 직접 넣는다.

입력값은 [github-app.md](github-app.md) 1장과 같다. 다른 점만 적는다.

| 항목 | 값 |
| --- | --- |
| GitHub App name | 3-1에서 정한 이름 |
| Homepage URL | Pages 가이드 주소 `https://dju-swcu.github.io/student-github-dashboard/` |
| Callback URL, Setup URL | `sgd aws show github` 출력값 (CloudFront 주소는 그대로다) |
| Webhook → Active | 운영이 닫혀 있으면 ☐. 다시 열 때 켠다 |
| Webhook URL | `sgd aws show github`의 Webhook URL |
| Webhook secret | `sgd aws show webhook-secret` (화면에만 붙여넣는다) |
| 권한, 이벤트, 설치 대상 | github-app.md와 같다 (읽기 4개, 이벤트 4개, Any account) |

### 3-3. 값 넣기

| 값 | 넣는 곳 |
| --- | --- |
| App ID | `infra/envs/prod/terraform.tfvars`의 `github_app_id` |
| Client ID | `terraform.tfvars`의 `github_client_id` |
| Client secret | `sgd aws secret github-client-secret` (Generate 직후 한 번만 보인다) |
| Private key | .pem을 `.sgd/secrets/`에 두고 `sgd aws secret github-app-key .sgd/secrets/<파일>.pem` → pem 삭제 |

- `sgd aws secret`은 SSM에만 쓰므로 운영이 닫혀 있어도 된다.
- `terraform.tfvars`의 ID는 닫혀 있는 동안 쓰이지 않는다. `sgd aws open` 때 app.env에 들어간다.
- 운영이 열려 있으면 `sgd up` → `sgd aws deploy`로 반영한다.

### 3-4. 링크와 코드 바꾸기

옛 slug `student-github-dashboard`가 들어간 곳:

| 곳 | 바꿀 내용 |
| --- | --- |
| Pages `docs/index.html` (`DJU-SWCU/student-github-dashboard`, `guide-pages`) | 설치 버튼 링크 2개, STEP 1·6 본문의 App 이름. 4장 |
| `web/src/api.js`의 `INSTALL_URL` | `https://github.com/apps/<새 slug>/installations/new` |
| `web/README.md` 설치 링크 | 같은 값 |
| 노션 설치 가이드 | 설치 링크와 본문의 App 이름 |
| 설치 가이드 화면 예시 6장 | STEP 1~5 화면에 App 이름이 보인다. 새 App으로 다시 찍는다 |

`web` 변경은 브랜치 + PR로 올리고, merge 뒤 `sgd web deploy --target aws`로 배포한다.

### 3-5. 팀 재설치와 옛 App 정리

1. 팀에게 새 설치 링크로 다시 설치해 달라고 알린다 (설치 가이드 주소를 같이 보낸다).
2. 팀이 새 App을 설치한 것을 새 App 설정 → **Install App**에서 확인한다.
3. 팀이 옛 App을 지우도록 안내한다: GitHub Settings → Applications (조직은 조직 Settings → GitHub Apps) → 옛 App → Configure → Uninstall.
4. 모든 팀이 옮긴 뒤 옛 App을 지운다: 옛 조직 → GitHub Apps → 옛 App → Advanced → **Delete GitHub App**. 되돌릴 수 없으니 마지막에 한다.
5. 운영을 다시 열 때는 DB의 옛 설치 기록이 새 App의 설치와 다르다. 다시 열기 전에 설치 목록 대조 기능이 필요하다 ([deploy.md](deploy.md) "닫기와 다시 열기").

## 4. Pages 링크 교체 (B를 골랐을 때)

A를 골랐다면 링크가 그대로라 이 장은 건너뛴다. Homepage URL만 바꾸고 싶다면 2장 7번을 따른다.

```bash
git clone https://github.com/DJU-SWCU/student-github-dashboard.git
cd student-github-dashboard
git switch guide-pages

# 바꿀 곳 확인: 설명문(meta), 설치 버튼 링크 2개, STEP 1·6 본문의 App 이름. 모두 App 이름이다
grep -n "student-github-dashboard" docs/index.html

# 새 slug로 한 번에 바꾼다 (예: dju-swcu-github-dashboard)
sed -i 's#student-github-dashboard#<새 slug>#g' docs/index.html
grep -n "<새 slug>" docs/index.html                          # 5곳이 바뀌었는지 확인

# 화면 예시를 새로 찍었다면 같은 파일 이름으로 덮어쓴다
#   docs/images/install-1-app.png ... install-6-done.png

git add docs
git commit -m "설치 가이드: 새 GitHub App 링크로 교체"
git push
```

- Pages는 `guide-pages` 브랜치의 `docs/`를 바로 내보낸다. push하고 1~2분 뒤 반영된다.
- 반영 확인: 저장소 → **Actions**의 `pages build and deployment`가 초록색 → 주소를 열어 설치 버튼을 눌러 새 App 페이지가 뜨는지 본다.
- 브라우저 캐시 때문에 옛 화면이 보이면 강력 새로고침(Ctrl+F5)을 한다.

## 5. 끝난 뒤 확인

- [ ] App 설정 화면이 사업단 조직 아래에 있다
- [ ] 사업단 조직 Owner가 2명 이상이다
- [ ] Pages의 설치 버튼이 올바른 App 페이지를 연다
- [ ] (B) SSM에 새 키와 client secret이 들어갔다: `sgd status --target aws`
- [ ] (B) `terraform.tfvars`의 App ID, Client ID가 새 값이다
- [ ] 문서의 조직 이름을 바꿨다 (`github-app.md`, `handover.md`, 이 문서)
- [ ] 다시 열 때 할 일을 기억한다: Webhook Active 켜기 → `sgd aws open` → `sgd test e2e`(대상 aws)
