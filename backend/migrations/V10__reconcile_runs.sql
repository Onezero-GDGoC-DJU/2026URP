-- reconcile 실행 기록 (11/10, 공통 명세 C-3·D-4, T10): docs/contracts/db-schema.sql P1 section, unchanged.
CREATE TABLE reconcile_runs (
    id           bigserial   PRIMARY KEY,
    trigger      text        NOT NULL CHECK (trigger IN ('SCHEDULE', 'MANUAL')),
    requested_by bigint      NULL REFERENCES users (id) ON DELETE SET NULL,
    requested_at timestamptz NOT NULL DEFAULT now(),
    status       text        NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'RUNNING', 'DONE', 'FAILED')),
    since        timestamptz NULL,
    started_at   timestamptz NULL,
    lease_until  timestamptz NULL,
    finished_at  timestamptz NULL,
    repos        integer     NULL,
    items        integer     NULL,
    added        integer     NULL,
    failed_repos integer     NULL,
    last_error   text        NULL
);
CREATE UNIQUE INDEX reconcile_runs_one_open_idx ON reconcile_runs ((true)) WHERE status IN ('PENDING', 'RUNNING');
CREATE INDEX reconcile_runs_requested_at_idx ON reconcile_runs (requested_at);
