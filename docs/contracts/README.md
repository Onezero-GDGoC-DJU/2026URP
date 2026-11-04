# 데이터 계약 (docs/contracts/)

A, B, C 사이의 인터페이스. 명세 7장(데이터 계약)과 8장(API)을 기계가 읽을 수 있는 형식으로 옮긴 것이다.

| 파일 | 내용 | 만드는 쪽 → 쓰는 쪽 | 명세 |
| --- | --- | --- | --- |
| [sqs-message.schema.json](sqs-message.schema.json) | 큐 메시지 | 수신 Lambda(A), reconcile/backfill(B) → worker(B) | 7-1 |
| [db-schema.sql](db-schema.sql) | DB 스키마 (M1 + P0) | 마이그레이션(B) → worker(B), api(C) | 7-2 |
| [public/*.schema.json](public/) | 공개 JSON 3종 | 공개 스냅샷(B) → SPA(C) | 7-3 |
| [openapi.yaml](openapi.yaml) | HTTP API | api(C) → SPA(C), 시연/테스트 | 8 |
| [runtime.md](runtime.md) | 컨테이너 실행 계약 (포트, 환경변수, 권한) | 인프라(A) ↔ api, worker 이미지(B, C) | 4, 9 |

## 규칙

- 여기 있는 파일을 바꾸는 PR은 **3인 모두 승인**해야 merge한다 (명세 10장). PR 설명에 바꾸는 이유와 영향받는 쪽을 적는다.
- 명세 본문과 다르면 명세가 기준이다. 이 폴더는 명세에 없던 세부(타입, 응답 모양)를 정한 것이고, 그 부분은 각 파일 머리말에 "초안"으로 표시했다.
- 계약 검사:
  - CI에서 JSON Schema와 OpenAPI 문법을 검사한다 (`ci.yml`의 `contracts`).
  - E2E 테스트(`tests/e2e/`)가 DB 컬럼(7-2), 큐 메시지(7-1), 공개 JSON(7-3), M1 API를 계약 기준으로 확인한다. 구현 전에는 skip된다.

## 확인이 필요한 항목 (명세에 없음)

| 항목 | 현재 초안 | 정할 사람 | 기한 |
| --- | --- | --- | --- |
| `processed_deliveries.status` 값 | `PROCESSED`, `IGNORED`, `FAILED` | B | 첫 마이그레이션 PR |
| `projects.status` 값 | 미정 | C | P0 |
| **프로젝트 생성 API** | 명세 8장에 없음 → 예: `POST /api/teams/{id}/projects` | C 제안, 3인 승인 | P0 시작 전 |
| 팀명 규칙 | 2~30자, 한글/영문/숫자/공백/`_.-` | C | 11/19 |
| 세션 쿠키 이름, CSRF 헤더 | `session`, `X-CSRF-Token` | C | P0 |
| 큐 상태를 DB에 남기는 테이블 (관리자 파이프라인 화면) | 미정 | B, C | P1 |
