# DB 마이그레이션 (B)

- 파일은 이 폴더에 둔다. 도구는 B가 정한다 (Flyway, Alembic, golang-migrate, 순수 SQL 등). 예: `V1__m1_init.sql`, `V2__p0_tables.sql`
- **worker가 기동할 때 적용**한다. api는 적용하지 않는다 ([runtime.md](../../docs/contracts/runtime.md)).
- 적용 결과는 [docs/contracts/db-schema.sql](../../docs/contracts/db-schema.sql)과 같아야 한다. 계약과 다르게 하려면 같은 PR에서 계약 파일도 고치고 3인 승인을 받는다.
- 이미 적용된(merge된) 마이그레이션 파일은 고치지 않고 새 파일을 추가한다. 운영 RDS에는 되돌리기가 없다.

현재 `V1__m1_init.sql`이 M1 테이블 3개를 만든다. Python worker의 `db.migrate()`가 PostgreSQL advisory lock을 잡고 파일 순서대로 트랜잭션 안에서 적용한다.
`worker_schema_migrations`는 버전/체크섬/적용 시각을 기록하는 내부 관리 테이블이다. 이미 적용한 파일을 수정하거나 지우면 기동을 중단한다. 줄바꿈은 정규화하므로 Windows/Linux 간 체크섬은 같다.

## 로컬에서

```bash
./sgd db reset      # 로컬 DB를 비운다 → 다음 'sgd up'에서 worker가 처음부터 적용
./sgd db psql       # 접속해서 확인
./sgd db contract   # (C용) 마이그레이션 없이 계약 스키마로 테이블 생성. worker를 띄우기 전에는 reset
```
