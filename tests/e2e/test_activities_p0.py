"""활동 수집 P0 (T3 앞부분, T5). push/pull_request/issues → activities upsert. 컬럼은 명세 7-2 계약을 따른다.

skip 조건 → B의 P0 구현이 들어오면 자동으로 실행된다.
  - activities 테이블이 없음 (P0 마이그레이션 전)
  - 워커가 해당 이벤트를 아직 IGNORED로 기록 (M1 단계 동작)

T3의 뒷부분(활동 조회 API에 커밋이 보임)은 C의 API가 생긴 뒤 별도로 확인한다.
"""

import pytest
from conftest import body_of, load_fixture, unique_id, wait_until

DEADLINE = 60
FIXTURE_REPO = 30000001          # fixtures의 team-project (public)
COMMIT_1 = "f1e2d3c4b5a6f7e8d9c0b1a2f3e4d5c6b7a8f9e0"   # 메시지 여러 줄, 작성자 이메일 포함
COMMIT_2 = "a2c4e6a8b0d2f4a6c8e0b2d4f6a8c0e2b4d6f8a0"


@pytest.fixture
def repo(target, db):
    """새 설치를 등록해 LINKED 상태의 repo를 만든다. (installation_id, repo_id)"""
    if not db.execute("select 1 from information_schema.tables "
                      "where table_schema = 'public' and table_name = 'activities'").fetchone():
        pytest.skip("activities 테이블 없음 → P0 마이그레이션(B) 후 통과 대상")
    iid, rid = unique_id(), unique_id()
    data = load_fixture("installation.created", iid, {FIXTURE_REPO: rid, 30000002: unique_id()})
    status, body, _, _ = target.send(body_of(data), "installation")
    assert status == 202, body
    assert wait_until(lambda: db.execute(
        "select status from repos where repo_id = %s", (rid,)).fetchone() == ("LINKED",), DEADLINE)
    return iid, rid


def _send(target, db, repo, name, delivery=None):
    """fixture를 보내고 워커가 처리할 때까지 기다린다. M1 단계 워커(IGNORED)면 skip."""
    iid, rid = repo
    event = name.split(".")[0]
    data = load_fixture(name, iid, {FIXTURE_REPO: rid})
    status, body, delivery, _ = target.send(body_of(data), event, delivery=delivery)
    assert status == 202, body
    row = wait_until(lambda: db.execute(
        "select status from processed_deliveries where delivery_id = %s", (delivery,)).fetchone(), DEADLINE)
    assert row, f"{name}: 60초 안에 processed_deliveries에 기록되지 않음"
    if row == ("IGNORED",):
        pytest.skip(f"워커가 {event}를 아직 IGNORED로 처리 → P0 활동 수집(B) 후 통과 대상")
    assert row == ("PROCESSED",), f"{name}: {row}"
    return delivery


def _activities(db, rid, kind):
    rows = db.execute(
        "select ref, actor_login, title, state, occurred_at from activities "
        "where repo_id = %s and kind = %s order by ref", (rid, kind)).fetchall()
    return {r[0]: {"actor": r[1], "title": r[2], "state": r[3], "at": r[4]} for r in rows}


def test_push_records_each_commit(target, db, repo):
    """T3 앞부분: push 1건(커밋 2개) → COMMIT 2행. ref는 SHA, 제목은 첫 줄, 작성자는 GitHub 로그인."""
    _send(target, db, repo, "push")
    commits = _activities(db, repo[1], "COMMIT")
    assert set(commits) == {COMMIT_1, COMMIT_2}
    assert commits[COMMIT_1]["title"] == "로그인 화면 추가"
    assert commits[COMMIT_1]["actor"] == "example-student"
    assert commits[COMMIT_2]["actor"] == "example-teammate"
    assert all(c["at"] is not None for c in commits.values())


def test_push_redelivery_adds_nothing(target, db, repo):
    """T5: 같은 delivery 재전송, 같은 내용의 새 delivery 모두 행이 늘지 않는다."""
    delivery = _send(target, db, repo, "push")
    target.send(body_of(load_fixture("push", repo[0], {FIXTURE_REPO: repo[1]})), "push", delivery=delivery)
    _send(target, db, repo, "push")
    assert db.execute("select count(*) from processed_deliveries where delivery_id = %s", (delivery,)).fetchone() == (1,)
    assert db.execute("select count(*) from activities where repo_id = %s", (repo[1],)).fetchone() == (2,)


def test_pull_request_keeps_latest_state(target, db, repo):
    """같은 PR(#7)이 열리고 병합되면 1행이고 state는 merged."""
    _send(target, db, repo, "pull_request.opened")
    assert _activities(db, repo[1], "PR")["7"]["state"] == "open"
    _send(target, db, repo, "pull_request.closed")
    prs = _activities(db, repo[1], "PR")
    assert list(prs) == ["7"]
    assert prs["7"]["state"] == "merged"
    assert prs["7"]["title"] == "로그인 화면 추가"


def test_pull_request_review_is_stored_with_its_pull_request(target, db, repo):
    """PR 리뷰(공통 명세 C-3·C-4): 리뷰 ID가 ref, PR 번호가 parent_ref, 본문은 저장하지 않는다."""
    _send(target, db, repo, "pull_request.closed")
    _send(target, db, repo, "pull_request_review.submitted")
    row = db.execute("select ref, parent_ref, actor_login, title, state from activities "
                     "where repo_id = %s and kind = 'REVIEW'", (repo[1],)).fetchall()
    assert row == [("60000001", "7", "example-student", None, "approved")]
    assert db.execute("select merged_at is not null from activities where repo_id = %s and kind = 'PR'",
                      (repo[1],)).fetchone() == (True,)


def test_issue_keeps_latest_state(target, db, repo):
    """같은 이슈(#12)가 열리고 닫히면 1행이고 state는 closed."""
    _send(target, db, repo, "issues.opened")
    assert _activities(db, repo[1], "ISSUE")["12"]["state"] == "open"
    _send(target, db, repo, "issues.closed")
    issues = _activities(db, repo[1], "ISSUE")
    assert list(issues) == ["12"]
    assert issues["12"]["state"] == "closed"


def test_no_email_body_or_diff_stored(target, db, repo):
    """명세 7-2, 9장: 이메일, 커밋 메시지 본문(둘째 줄 이후), PR/이슈 본문은 DB에 남지 않는다."""
    for name in ("push", "pull_request.opened", "pull_request_review.submitted", "issues.opened"):
        _send(target, db, repo, name)
    dump = " ".join(str(v) for (v,) in db.execute(
        "select row_to_json(a)::text from activities a where repo_id = %s", (repo[1],)).fetchall())
    assert dump, "활동이 저장되지 않음"
    for forbidden in ("@", "example.com", "noreply", "폼 검증", "연락", "검증 로직"):
        assert forbidden not in dump, f"activities에 '{forbidden}' 포함"
