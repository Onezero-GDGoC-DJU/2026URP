# 0003. 팀·프로젝트 대신 저장소를 사업·프로그램에 바로 지정한다

- 날짜: 2026-11-11
- 작성: A (인프라/수신)
- 상태: 확정 (구현은 PR #13, #16에서 끝남. 이 기록은 계약과 화면을 그 결과에 맞춘다)

## 배경

명세 7-2, 8장은 학생이 사이트에서 팀을 만들고(관리자 승인), 프로젝트를 만들고, 팀장이 설치한 저장소를 프로젝트에 등록하는 흐름이었다. 실제 운영 목표는 다음과 같다.

- 사업단에 속한 모든 팀이 **설치 가이드만 보고 GitHub App을 설치하면 끝난다.** 사이트 가입이나 팀 등록을 요구하지 않는다.
- 설치한 뒤에는 팀이 GitHub에서 다시 할 일(권한 재승인, 재설치)이 없어야 한다.
- 운영자가 바뀌어도 그대로 이어서 쓸 수 있어야 한다.

팀 등록과 승인 단계가 있으면 팀마다 사이트 가입, 팀 생성, 승인 대기, 저장소 등록을 거쳐야 하고, 한 단계라도 빠지면 수집 대상에서 빠진다.

## 결정

- **수집 단위는 저장소다.** App을 설치한 저장소는 바로 LINKED가 되어 수집된다. 팀 이름은 따로 두지 않고 저장소 이름과 설치 계정으로 구분한다.
- **사업·프로그램 지정**은 다음 둘 중 하나로 한다. 지정하지 않아도 수집은 된다.
  - 운영자: 관리자 화면에서 지정한다 (`PATCH /api/admin/repos/{repo_id}`).
  - 학생: 원하면 가입한 뒤 '내 저장소'에서 모집 중인 프로그램을 고른다 (`PATCH /api/my/repos/{repo_id}`). GitHub 로그인 때 확인한, 본인이 접근할 수 있는 저장소만 고를 수 있다.
- 명세 8장의 다음 API는 만들지 않고 계약(openapi)에서 뺀다.
  - `POST /api/teams`, `GET /api/teams/{id}`, `POST /api/teams/{id}/invites`, `POST /api/invites/{token}/accept`
  - `GET /api/installations/mine`, `GET /api/installations/{id}/repos`
  - `POST /api/projects/{id}/repos`, `DELETE /api/projects/{id}/repos/{repoId}`
  - `GET /api/projects/{id}/activities`, `GET /api/projects/{id}/stats`, `PATCH /api/admin/teams/{id}`
- 웹에서 위 API를 부르던 화면(학생 팀 현황, 팀·프로젝트 만들기, 팀·프로젝트 상세, 팀명 승인, 배너 관리)과 계약에 없는 배너 API 호출을 지운다. 홈 배너는 설치 가이드 배너 하나로 고정한다.
- `GET /api/me`의 `teams`는 호환을 위해 남기며 늘 빈 배열이다.
- DB의 `teams`, `team_members`, `projects` 테이블과 `installations.team_id`, `repos.project_id` 열은 지우지 않는다. 쓰지 않을 뿐이고, 지우려면 마이그레이션과 계약 변경이 필요해 얻는 것이 없다.
- `GET /api/admin/inactive`, `GET /api/admin/pipeline`은 계약에 남기되 `x-implemented: false`로 표시한다. 무활동 저장소는 관리자 화면 저장소 표의 '최근 활동' 정렬로, 파이프라인 상태는 `sgd status`로 확인한다.

## 시험 항목 대응 (명세 11장)

| 명세 | 이 결정 뒤 |
| --- | --- |
| T9 다른 사람의 설치로 repo 등록 → 403 | 등록 단계가 없다. 학생은 본인이 접근할 수 있는 저장소만 프로그램에 지정할 수 있고, 아니면 404이며 바뀌지 않는다 (`test_owner_mapping_is_limited`) |
| T11 학생이 타 팀 프로젝트 조회 → 403 | 학생은 '내 저장소'만 본다 (`test_my_repos_lists_only_accessible_linked_repos`). 관리자 API는 학생에게 403 |

## 남는 일

- 공개 스냅샷(명세 7-3, B)의 `teams.json`은 "승인된 팀" 기준이었다. 팀 승인이 없으므로 만들 때 프로그램별 또는 저장소 합계 기준으로 다시 정한다.
