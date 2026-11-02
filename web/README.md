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

## 화면 (명세 기준)

| 경로(예) | 내용 | 단계 |
| --- | --- | --- |
| `/` | 공개 요약 (승인된 팀명과 집계만, 9장) | P0 |
| `/install` | **참여 안내 페이지**: 설치 링크, 수집 항목, 공개 범위, 삭제 정책(30일), 조직 소유자만 설치 가능(일반 멤버는 요청) | **M1 (11/2~11/4)** |
| `/install/complete` | GitHub App **Setup URL** (설치 완료 안내) | M1 |
| `/projects/:id` | 프로젝트 활동, 통계 | P0 |
| `/admin` | 팀명 승인, 무활동, 파이프라인 상태 | P1 |

설치 링크: `https://github.com/apps/<app-slug>/installations/new` (App 생성 후 slug 확정)

## 로컬에서 보기

```bash
# 빌드 (예: npm run build → web/dist/)
./sgd web deploy          # web/dist를 로컬 S3에 올림
# 브라우저: http://localhost:8000  (CloudFront 대역, /api는 로컬 api로 연결됨)
```
개발 서버(vite 등)를 쓸 때는 `/api`, `/auth`를 `http://localhost:8000`으로 프록시하면 된다.

## 배포 (AWS)

A가 `./sgd web deploy --target aws` (S3 업로드 + CloudFront 캐시 무효화).

CloudFront가 생기기 전에는 명세 12장대로 안내 페이지를 GitHub Pages에 임시로 둘 수 있다. 다만 **이 저장소는 비공개이고 조직이 무료 플랜이라 이 저장소에서는 Pages를 켤 수 없다.** 안내 페이지만 담은 공개 저장소를 따로 만들거나, CloudFront 적용(A)을 기다린다.
