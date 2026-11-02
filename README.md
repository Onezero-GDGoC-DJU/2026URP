# student-github-dashboard

참여자가 GitHub App을 설치하면 repo 활동(commit, PR, issue)을 자동 수집해 공개/관리 대시보드로 보여주는 서비스.

```
GitHub ──webhook──▶ API Gateway ─▶ Lambda(서명 검증) ─▶ S3 raw + SQS(+DLQ) ─▶ EC2 워커 ─▶ RDS(PostgreSQL)
사용자 ──▶ CloudFront ─┬─ /api/*, /auth/* ─▶ EC2(API)
                       └─ 그 외 ───────────▶ S3 web (SPA, 공개 JSON)
```

## 먼저 읽을 것

| 문서 | 내용 |
| --- | --- |
| [개발 명세서 v1.0 (확정본)](docs/spec/student-github-dashboard-spec-v1.0.md) | 아키텍처, 자원 설정값, 데이터 계약, 일정, 점검조건 (**기준 문서**) |
| [작업 지침](CONTRIBUTING.md) | 브랜치/PR 규칙, 금지 사항, 역할별 담당 디렉터리 |
| [CLAUDE.md](CLAUDE.md) | AI 코딩 도구(Claude Code 등) 사용 시 지켜야 할 규칙 요약 |

## 일정

| 날짜 | 완료 기준 |
| --- | --- |
| 11/5 (목) | **M1**: App 설치 → 설치자와 repo 목록이 DB에 등록 |
| 11/19 | **P0**: push/PR/issue 수집, 로그인, 팀/프로젝트, 활동 조회 |
| 11/26 | **P1**: backfill/reconcile, 공개 스냅샷, 관리자 화면 |
| 11/30 | RUNBOOK, 최종 `pg_dump`, 삭제/인계 결정, 제출 |

## 역할

| 역할 | 담당 |
| --- | --- |
| A 인프라/수신 | 비용 통제, Terraform 전체, Lambda/API GW/SQS/S3/CloudFront/EC2, Compose, 시험 증빙 |
| B 수집 백엔드 | 워커, DB 스키마/마이그레이션, 멱등 upsert, backfill/reconcile, 공개 스냅샷 |
| C 웹 API/프런트 | OAuth, 팀/프로젝트/repo API, 관리자 API, SPA, 안내 페이지, RUNBOOK |

## 디렉터리

```
infra/            Terraform (bootstrap, modules, envs/prod)      — A
lambda/ingest/    수신 함수                                     — A
backend/{api,worker,common}/                                    — B, C
web/              SPA, 안내 페이지                               — C
compose/          local: postgres + localstack, deploy: 운영     — A
fixtures/         GitHub 샘플 payload                           — A
docs/{spec,contracts,runbook,decisions}/
```
