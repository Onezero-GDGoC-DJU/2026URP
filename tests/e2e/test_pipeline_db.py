"""수신 → 큐 → 워커 → DB (명세 6-2 시연 기준 #3~#5, T2, T5). 컬럼명은 명세 7-2 계약을 따른다.

M1 테이블(installations, repos, processed_deliveries)이 없으면 skip → B의 워커가 들어오면 자동으로 실행된다.
"""

from conftest import body_of, load_fixture, unique_id, wait_until

DEADLINE = 60  # T2: 60초 안에 저장


def _installation(db, iid):
    return db.execute("select status from installations where installation_id = %s", (iid,)).fetchone()


def _repos(db, iid):
    rows = db.execute("select repo_id, status from repos where installation_id = %s order by repo_id", (iid,)).fetchall()
    return {repo_id: status for repo_id, status in rows}


def _install(target, db):
    iid = unique_id()
    r1, r2, r3 = unique_id(), unique_id(), unique_id()
    ids = {30000001: r1, 30000002: r2, 30000003: r3}
    status, body, delivery, _ = target.send(body_of(load_fixture("installation.created", iid, ids)), "installation")
    assert status == 202, body
    assert wait_until(lambda: _installation(db, iid), DEADLINE), "60초 안에 installations 행이 생기지 않음 (T2)"
    return iid, ids, delivery


def test_installation_created_registers_installation_and_repos(target, db):
    """#3: 설치 후 installations 1행 ACTIVE, 선택한 repo 수만큼 repos LINKED."""
    iid, ids, _ = _install(target, db)
    assert _installation(db, iid) == ("ACTIVE",)
    assert wait_until(lambda: len(_repos(db, iid)) == 2, DEADLINE)
    assert set(_repos(db, iid).values()) == {"LINKED"}


def test_redelivery_does_not_duplicate_rows(target, db):
    """#5, T5: 같은 이벤트를 재전송해도 행이 늘지 않는다."""
    iid, ids, delivery = _install(target, db)
    wait_until(lambda: len(_repos(db, iid)) == 2, DEADLINE)
    body = body_of(load_fixture("installation.created", iid, ids))
    for _ in range(2):
        assert target.send(body, "installation", delivery=delivery)[0] == 202
    assert wait_until(lambda: db.execute(
        "select count(*) from processed_deliveries where delivery_id = %s", (delivery,)).fetchone() == (1,), DEADLINE)
    assert db.execute("select count(*) from installations where installation_id = %s", (iid,)).fetchone() == (1,)
    assert len(_repos(db, iid)) == 2


def test_repositories_added_and_removed_are_reflected(target, db):
    """#4: repo 추가/제거가 DB에 반영된다."""
    iid, ids, _ = _install(target, db)
    wait_until(lambda: len(_repos(db, iid)) == 2, DEADLINE)

    target.send(body_of(load_fixture("installation_repositories.added", iid, ids)), "installation_repositories")
    assert wait_until(lambda: _repos(db, iid).get(ids[30000003]) == "LINKED", DEADLINE)

    target.send(body_of(load_fixture("installation_repositories.removed", iid, ids)), "installation_repositories")
    assert wait_until(lambda: _repos(db, iid).get(ids[30000002]) == "UNLINKED", DEADLINE)


def test_suspend_unsuspend_and_delete_update_status(target, db):
    """installation.suspend/unsuspend/deleted → SUSPENDED / ACTIVE / REMOVED."""
    iid, ids, _ = _install(target, db)
    for fixture, expected in (("installation.suspend", "SUSPENDED"),
                              ("installation.unsuspend", "ACTIVE"),
                              ("installation.deleted", "REMOVED")):
        target.send(body_of(load_fixture(fixture, iid, ids)), "installation")
        assert wait_until(lambda: _installation(db, iid) == (expected,), DEADLINE), f"{fixture} → {expected}"
