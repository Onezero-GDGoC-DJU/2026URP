# web (C: SPA, 안내 페이지)

정적 파일만 만든다. 프레임워크는 C가 정한다 (빌드 결과가 정적 파일이면 무엇이든 된다). 서버 렌더링은 없다.

## 규칙

| 항목 | 값 |
| --- | --- |
| 빌드 결과 폴더 | `web/dist/` (`index.html` 필수). 커밋하지 않는다 |
| 해시 붙은 파일 | `web/dist/assets/` 아래 → 1년 캐시. `*.html`은 캐시 안 함 |
| API 주소 | **상대경로** `/api/...`, `/auth/...`. 웹과 API가 같은 도메인이라 CORS, 절대 URL 불필요 |
| 라우팅 | history 모드 가능. 확장자 없는 경로는 CloudFront가 `index.html`을 준다 |
| 공개 데이터 | `/data/public/{summary,weekly,teams}.json` (B가 생성, 5분 캐시, 스키마: `docs/contracts/public/`) |
| 쓰면 안 되는 경로 | `web/dist/data/` (공개 JSON 자리), `/api`, `/auth` |
| 상태 변경 요청 | `X-CSRF-Token` 헤더 (값은 `GET /api/me`의 `csrf_token`) |

## 화면 (11/11 기준, 팀·프로젝트 화면은 없음: 결정 0003)

| 경로 | 내용 | 누가 |
| --- | --- | --- |
| `/` | 홈: 설치 버튼, 설치 3단계 요약, 모으는 정보·모으지 않는 정보 | 누구나 |
| `/guide/install` | **설치 가이드**: 팀이 보는 유일한 안내. 단계별 설치 방법, 수집 항목, Request(조직 승인) | 누구나 |
| `/install/complete` | GitHub App **Setup URL** (설치 완료·요청 안내) | 누구나 |
| `/teams/public` | 다른 팀 현황 (공개 스냅샷 `teams.json`). **1차 배포에서는 숨김**: `App.jsx`의 `PUBLIC_TEAMS_ENABLED`를 true로 바꾸면 메뉴와 화면이 다시 나온다 | 누구나 |
| `/my/repos` | 내 저장소: 모집 중인 사업·프로그램 지정 | 학생 (GitHub 로그인 + 가입) |
| `/oz-7k2m9x` | 운영자 로그인 (메뉴에 없음) | 운영자 |
| `/admin`, `/admin/users`, `/admin/programs`, `/admin/operators`, `/admin/audit` | 저장소 통계, 참여자, 사업·프로그램, 운영자 계정, 감사 기록 | 운영자 (직위별, `ADMIN_PAGE_ROLES`) |

서버(EC2)를 꺼 둔 동안(`sgd aws pause`)에도 `/`, `/guide/install`, `/install/complete`는 로그인 확인(`/api/me`)을 기다리지 않고 바로 뜬다 (`App.jsx`의 `OPEN_PATHS`). `/api/me`가 8초 안에 답하지 않거나 5xx면 로그인 버튼을 숨기고, `/my/repos`와 운영자 로그인 화면에는 '쉬고 있습니다' 안내를 보여 준다.

설치 링크: `https://github.com/apps/student-github-dashboard/installations/new` (`src/api.js`의 `INSTALL_URL`. App 이름을 바꾸면 함께 바꾼다)

## 로컬에서 보기

`/activity/monthly`의 **월별 활동**은 로컬 개발 서버에서 `report/monthly.json`을 자동으로 읽어 저장소·GitHub 계정·연도별 그래프와 건수 표를 보여 준다. 파일 선택은 필요 없다. 집계 JSON은 Git에 올리지 않으며, 일반 웹 배포에 포함되지 않는다.

프로젝트 루트에서 워커 의존성(`backend/worker/requirements.txt`)이 설치된 Python으로 집계한다. 기존 backfill과 같은 기준으로 활성 설치에서 개별 선택한 저장소의 기록을 읽고 한국시간 기준으로 묶는다. 비공개 저장소 이름과 계정이 포함되므로 결과물은 로컬에 보관한다.

```sh
python -m tools.monthly_report --app-id <APP_ID> --key <PEM_PATH> --output .sgd/reports/monthly.json
cd web
npm ci
node scripts/monthly-html.mjs ../.sgd/reports/monthly.json ../.sgd/reports/monthly.html
```

`monthly.html`은 같은 그래프를 집계 파일과 함께 담아 브라우저에서 바로 열 수 있다. GitHub Actions의 비공개 `monthly-activity` 아티팩트에도 최신 HTML과 JSON이 들어간다.

```bash
# 빌드 (예: npm run build → web/dist/)
./sgd web deploy          # web/dist를 로컬 S3에 올림
# 브라우저: http://localhost:8000  (CloudFront 대역, /api는 로컬 api로 연결됨)
```
개발 서버(vite 등)를 쓸 때는 `/api`, `/auth`를 `http://localhost:8000`으로 프록시하면 된다.

## 배포 (AWS)

A가 `./sgd web deploy --target aws` (S3 업로드 + CloudFront 캐시 무효화).

CloudFront가 생기기 전에는 명세 12장대로 안내 페이지를 GitHub Pages에 임시로 둘 수 있다. 다만 **이 저장소는 비공개이고 조직이 무료 플랜이라 이 저장소에서는 Pages를 켤 수 없다.** 안내 페이지만 담은 공개 저장소를 따로 만들거나, CloudFront 적용(A)을 기다린다.
