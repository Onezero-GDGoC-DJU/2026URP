# fixtures

워커와 API를 AWS·GitHub 없이 개발하기 위한 GitHub webhook 샘플 payload.

| 파일 | 이벤트(`X-GitHub-Event`) | 시나리오 |
| --- | --- | --- |
| `github/installation.created.json` | `installation` | 설치(선택 repo 2개: public 1, private 1) |
| `github/installation_repositories.added.json` | `installation_repositories` | repo 1개 추가 |
| `github/installation_repositories.removed.json` | `installation_repositories` | private repo 제거 |
| `github/installation.suspend.json` | `installation` | 일시 중지 |
| `github/installation.unsuspend.json` | `installation` | 재개 |
| `github/installation.deleted.json` | `installation` | 설치 삭제 |
| `github/push.json` | `push` | `team-project`(public)에 커밋 2개 push. 첫 커밋 메시지는 여러 줄, 작성자 이메일 포함 |
| `github/pull_request.opened.json` | `pull_request` | PR #7 열림 (작성자 `example-teammate`) |
| `github/pull_request.closed.json` | `pull_request` | 같은 PR #7 병합 (`merged: true`) |
| `github/issues.opened.json` | `issues` | 이슈 #12 열림 |
| `github/issues.closed.json` | `issues` | 같은 이슈 #12 닫힘 |

- 현재 파일은 GitHub 문서 형식을 따라 만든 **합성 데이터**이고, ID는 가짜다(installation `10000001`, 계정 `20000001`, repo `3000000x`).
- GitHub App이 생기면 App 설정 → Advanced → Recent Deliveries에서 실제 payload를 받아 교체/추가한다. 이때 **이메일 등 개인정보는 지우고** 커밋한다.
- push/pull_request/issues 샘플도 합성 데이터다. P0 개발은 이것으로 시작하고, App이 생기면 실제 delivery로 교체한다.
- 활동 fixture에는 **일부러 이메일과 여러 줄 커밋 메시지를 넣었다.** 워커가 이메일을 버리고 커밋 제목은 첫 줄만 저장하는지 시험하기 위해서다 (명세 7-2, 9장).

## 보내기

```bash
./sgd send installation.created                    # 현재 대상(local 또는 aws)으로 전송
./sgd send installation.created --bad-signature    # 잘못된 서명 → 401
./sgd send installation.created --delivery 11111111-2222-3333-4444-555555555555   # 같은 id로 두 번 → 재전송 시험
```
이벤트 종류(`X-GitHub-Event`)는 파일 이름 앞부분에서 정해진다 (`installation_repositories.added` → `installation_repositories`).
