# student-github-dashboard

사업단 팀이 저장소에 GitHub App을 설치하면 활동(commit, PR, issue, PR 리뷰)을 자동 수집해 사업·프로그램별 관리 대시보드로 보여주는 서비스. 팀은 설치만 하면 되고 사이트 가입은 필요 없다 ([결정 0003](docs/decisions/0003-programs-instead-of-teams.md)).

```
GitHub ──webhook──▶ API Gateway ─▶ Lambda(서명 검증) ─▶ S3 raw + SQS(+DLQ) ─▶ EC2 워커 ─▶ RDS(PostgreSQL)
사용자 ──▶ CloudFront ─┬─ /api/*, /auth/* ─▶ EC2(API)
                       └─ 그 외 ───────────▶ S3 web (SPA, 공개 JSON)
```

## 먼저 읽을 것

| 문서 | 내용 |
| --- | --- |
| [운영 인수인계](docs/runbook/handover.md) | **운영을 넘겨받는 사람은 여기부터.** 넘겨받을 계정, 바꾸면 안 되는 App 설정, 학기·주간 할 일, 장애 대응 |
| [개발 명세서 v1.0 (확정본)](docs/spec/student-github-dashboard-spec-v1.0.md) | 아키텍처, 자원 설정값, 데이터 계약, 일정, 점검조건 (**기준 문서**) |
| [작업 지침](CONTRIBUTING.md) | 브랜치/PR 규칙, 금지 사항, 역할별 담당 디렉터리 |
| [개발 환경](compose/local/README.md) | 로컬(Docker) ↔ AWS 전환, 테스트, 운영과 다른 점 |
| [데이터 계약](docs/contracts/README.md) | SQS 메시지, DB 스키마, 공개 JSON, API(openapi), 컨테이너 환경변수 |

## 역할별 시작점

| 역할 | 시작 문서 | 완료 확인 |
| --- | --- | --- |
| B 수집 백엔드 | [backend/worker/README.md](backend/worker/README.md), [backend/migrations/](backend/migrations/README.md) | `./sgd test`의 `test_pipeline_db`가 통과 |
| C 웹 API | [backend/api/README.md](backend/api/README.md) | `./sgd test`의 `test_api_contract`가 통과 |
| C 프런트 | [web/README.md](web/README.md) | `./sgd web deploy` 후 http://localhost:8000 |
| A 인프라 | [docs/runbook/deploy.md](docs/runbook/deploy.md), [docs/runbook/github-app.md](docs/runbook/github-app.md), [docs/runbook/m1-demo.md](docs/runbook/m1-demo.md) | `sgd test`, `sgd check m1` (대상 aws) |

## 빠른 시작

필요한 것은 **Docker Desktop**뿐이다.

```bash
./sgd            # 메뉴 (Windows: sgd 또는 sgd.cmd 더블클릭)
./sgd up         # 로컬에 AWS 구성 전체 기동 (CloudFront, API GW+Lambda, S3·SQS·SSM, EC2 api/worker, RDS)
./sgd test       # 단위 + E2E 테스트
./sgd check m1   # M1 시연 기준(명세 6-2) 점검 + 증빙 표
./sgd use aws    # 대상 전환 → 이후 up/test/send/status가 AWS로 동작 (up은 초기 세팅 자동)
```

api/worker 코드는 각 폴더의 `Dockerfile`로 로컬 스택과 AWS(EC2)에 같은 이미지가 올라간다. worker는 설치·push·PR·PR 리뷰·이슈 이벤트를 DB에 저장하고, api는 로그인·가입·관리자 화면 API를 제공한다.

## 일정

| 날짜 | 완료 기준 |
| --- | --- |
| 11/5 (목) | **M1**: App 설치 → 설치자와 repo 목록이 DB에 등록 |
| 11/19 | **P0**: push/PR/issue 수집, 로그인, 활동 조회 (팀/프로젝트는 사업·프로그램 지정으로 대체, 결정 0003) |
| 11/26 | **P1**: backfill/reconcile, 공개 스냅샷, 관리자 화면 |
| 11/30 | RUNBOOK, 최종 `pg_dump`, 삭제/인계 결정, 제출 |

## 역할

| 역할 | 담당 |
| --- | --- |
| A 인프라/수신 | 비용 통제, Terraform 전체, Lambda/API GW/SQS/S3/CloudFront/EC2, Compose, 시험 증빙 |
| B 수집 백엔드 | 워커, DB 스키마/마이그레이션, 멱등 upsert, backfill/reconcile, 공개 스냅샷 |
| C 웹 API/프런트 | OAuth, 내 저장소·사업·프로그램 API, 관리자 API, SPA, 안내 페이지, RUNBOOK |

## 디렉터리

```
infra/            Terraform (bootstrap, modules, envs/prod)      — A
lambda/ingest/    수신 함수                                     — A
backend/worker/   워커                                          — B
backend/migrations/ DB 마이그레이션 (worker가 기동 시 적용)        — B
backend/api/      API                                           — C
backend/common/   (필요하면) api, worker 공통 코드               — B, C
web/              SPA, 안내 페이지 (빌드 → web/dist)              — C
compose/          local: 로컬 AWS 대역 전체, deploy: 운영 EC2     — A
fixtures/         GitHub 샘플 payload                           — A
tests/            e2e(로컬/AWS 공통), contracts(계약 검사)        — A, B, C
tools/            sgd 개발 도구                                  — A
docs/spec/        명세서 (기준)
docs/contracts/   데이터 계약 (3인 승인)
docs/runbook/     배포, GitHub App, 운영 절차
docs/decisions/   결정 기록
```
