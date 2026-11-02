-- DB 스키마 계약 (명세 7-2). PostgreSQL 17 (RDS, 로컬은 postgres:17-alpine)
--
-- 이 파일은 "계약"이다. 실제 적용은 B의 마이그레이션(backend/migrations/)이 하고, 그 결과가 이 파일과 같아야 한다.
--   - 테이블/컬럼 이름과 의미, 허용 값(CHECK), 키는 명세 7-2 그대로다. 바꾸려면 3인 승인 PR (CONTRIBUTING.md).
--   - 명세에 없던 세부(타입, NOT NULL, processed_deliveries.status 값, 인덱스)는 이 파일에서 처음 정했다.
--     B가 첫 마이그레이션 PR에서 확인하고, 다르게 하려면 이 파일도 같은 PR에서 고친다.
--   - C는 B의 마이그레이션 전에도 `sgd db contract`로 이 스키마를 로컬 DB에 만들어 API를 개발할 수 있다.
--
-- 공통 규칙 (명세 6-1, 7-2, 9장)
--   - repo는 이름이 아니라 숫자 repo_id(GitHub repository.id)로 식별한다. full_name은 바뀔 수 있다.
--   - 커밋 이메일, 코드, diff는 저장하지 않는다. activities.title은 커밋 메시지 첫 줄만.
--   - 이벤트 처리는 멱등: delivery_id 중복 방지 + 자연키 upsert. SQS는 중복/순서 뒤바뀜이 있으므로
--     installation_repositories가 installation.created보다 먼저 와도 처리되게 installations를 먼저 upsert한다.
--   - 시각은 모두 timestamptz(UTC).

-- ============================================================================ M1 (11/5)

CREATE TABLE installations (
    installation_id bigint      PRIMARY KEY,                       -- payload.installation.id
    account_login   text        NOT NULL,                          -- installation.account.login
    account_id      bigint      NOT NULL,                          -- installation.account.id
    account_type    text        NOT NULL CHECK (account_type IN ('User', 'Organization')),
    repo_selection  text        NOT NULL CHECK (repo_selection IN ('all', 'selected')),  -- installation.repository_selection
    status          text        NOT NULL CHECK (status IN ('ACTIVE', 'SUSPENDED', 'REMOVED')),
    team_id         bigint      NULL,                              -- P0에서 teams(id) FK 추가
    installed_at    timestamptz NOT NULL,                          -- installation.created_at
    removed_at      timestamptz NULL                               -- installation.deleted 처리 시각
);

CREATE TABLE repos (
    repo_id         bigint      PRIMARY KEY,                       -- repository.id
    installation_id bigint      NOT NULL REFERENCES installations (installation_id),
    full_name       text        NOT NULL,                          -- owner/name (표시용, 키 아님)
    is_private      boolean     NOT NULL,
    status          text        NOT NULL CHECK (status IN ('LINKED', 'UNLINKED')),
    project_id      bigint      NULL,                              -- P0에서 projects(id) FK 추가. repo 하나는 프로젝트 하나에만
    last_synced_at  timestamptz NULL
);
CREATE INDEX repos_installation_id_idx ON repos (installation_id);

CREATE TABLE processed_deliveries (
    delivery_id  text        PRIMARY KEY,                          -- SQS 메시지 delivery_id (X-GitHub-Delivery)
    event        text        NOT NULL,
    received_at  timestamptz NOT NULL,                             -- SQS 메시지 received_at
    processed_at timestamptz NULL,
    status       text        NOT NULL CHECK (status IN ('PROCESSED', 'IGNORED', 'FAILED'))
    -- PROCESSED: 반영 완료 / IGNORED: 처리 대상 아닌 이벤트(M1의 push 등), 보관만 / FAILED: 재시도 한도 초과 기록용
);

-- ============================================================================ P0 (11/19)

CREATE TABLE users (
    id           bigserial   PRIMARY KEY,
    github_id    bigint      NOT NULL UNIQUE,
    login        text        NOT NULL,
    role         text        NOT NULL DEFAULT 'STUDENT' CHECK (role IN ('ADMIN', 'PROFESSOR', 'STUDENT')),
    consented_at timestamptz NULL                                  -- 수집/공개 범위 안내 동의 시각
);

CREATE TABLE teams (
    id         bigserial PRIMARY KEY,
    name       text      NOT NULL UNIQUE,                          -- 공개 화면에는 APPROVED만 노출 (9장)
    status     text      NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED')),
    created_by bigint    NOT NULL REFERENCES users (id)
);

CREATE TABLE team_members (
    team_id bigint NOT NULL REFERENCES teams (id),
    user_id bigint NOT NULL REFERENCES users (id),
    role    text   NOT NULL CHECK (role IN ('LEADER', 'MEMBER')),
    PRIMARY KEY (team_id, user_id)
);

CREATE TABLE projects (
    id        bigserial PRIMARY KEY,
    team_id   bigint    NOT NULL REFERENCES teams (id),
    title     text      NOT NULL,
    status    text      NOT NULL,                                  -- 값 목록은 C가 P0에서 확정
    starts_on date      NULL,
    ends_on   date      NULL
);

ALTER TABLE installations ADD CONSTRAINT installations_team_id_fkey FOREIGN KEY (team_id) REFERENCES teams (id);
ALTER TABLE repos ADD CONSTRAINT repos_project_id_fkey FOREIGN KEY (project_id) REFERENCES projects (id);

CREATE TABLE activities (
    id              bigserial   PRIMARY KEY,
    repo_id         bigint      NOT NULL REFERENCES repos (repo_id),
    kind            text        NOT NULL CHECK (kind IN ('COMMIT', 'PR', 'ISSUE')),
    ref             text        NOT NULL,                          -- COMMIT: SHA, PR/ISSUE: 번호
    actor_github_id bigint      NULL,
    actor_login     text        NULL,
    title           text        NULL,                              -- 커밋은 메시지 첫 줄만
    state           text        NULL,                              -- PR: open/closed/merged, ISSUE: open/closed
    occurred_at     timestamptz NOT NULL,
    url             text        NULL,
    UNIQUE (repo_id, kind, ref)                                    -- 같은 키는 최신 상태로 upsert
);
CREATE INDEX activities_repo_occurred_idx ON activities (repo_id, occurred_at);

CREATE TABLE audit_logs (
    id            bigserial   PRIMARY KEY,
    actor_user_id bigint      NULL REFERENCES users (id),
    action        text        NOT NULL,                            -- 예: TEAM_APPROVE, TEAM_REJECT, DATA_DELETE, VIEW_PROJECT
    target        text        NOT NULL,                            -- 예: team:12, project:3
    at            timestamptz NOT NULL DEFAULT now()
);
