-- PR 리뷰 수집과 PR 병합 시각 (11/9, 공통 명세 C-3·C-4, D-5): docs/contracts/db-schema.sql P0 section, unchanged.
ALTER TABLE activities DROP CONSTRAINT activities_kind_check;
ALTER TABLE activities ADD CONSTRAINT activities_kind_check CHECK (kind IN ('COMMIT', 'PR', 'ISSUE', 'REVIEW'));
ALTER TABLE activities ADD COLUMN merged_at timestamptz NULL;
ALTER TABLE activities ADD COLUMN parent_ref text NULL;

-- 이미 가져온 저장소도 과거 리뷰와 병합 시각을 다시 가져온다 (upsert라 다시 해도 중복이 생기지 않는다)
UPDATE backfill_jobs
SET status = 'PENDING', attempts = 0, next_attempt_at = now(), items = NULL, last_error = NULL,
    requested_at = now(), finished_at = NULL
WHERE status = 'DONE';
