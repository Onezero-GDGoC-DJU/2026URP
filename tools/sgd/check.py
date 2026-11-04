"""M1 시연 점검 (명세 6-2, 점검조건 T1·T2·T5·T7). 'sgd check m1'

자동으로 판정할 수 있는 항목은 실제로 보내고 조회해서 판정한다. 사람이 봐야 하는 항목(설치 링크, Billing)은 확인 방법을 안내한다.
결과는 화면과 .sgd/evidence/m1-<시각>-<대상>.md에 남는다 (증빙 PDF 13·16번에 붙일 표, 커밋 안 됨).

  sgd check m1                      fixture로 전체 흐름 점검 (가짜 설치 ID라 실제 데이터와 섞이지 않음)
  sgd check m1 --installation <id>  위에 더해 실제 설치(시연)가 DB와 API에 들어왔는지 확인

aws 대상에서는 fixture로 만든 가짜 설치 행을 끝에 지운다 (--keep이면 남김). RDS 조회는 EC2에서 SSM으로 실행한다.
"""

import json
import random
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from . import config
from .targets import TargetNotReady, load_target
from .util import Abort, fail, http, info, ok, title, warn

PASS, FAIL, WAIT, MANUAL, NA = "통과", "실패", "구현 대기", "수동 확인", "해당 없음"
DEADLINE = 60                     # T2: 큐 메시지 → 60초 안에 DB 저장
M1_TABLES = {"installations", "repos", "processed_deliveries"}
FIXTURE_REPOS = (30000001, 30000002, 30000003)
KST = timezone(timedelta(hours=9))


@dataclass
class Result:
    no: str
    item: str
    status: str
    detail: str


# ---------------------------------------------------------------- DB (local: 직접, aws: EC2 경유)

class Db:
    def __init__(self, target):
        self.target = target
        self._conn = None
        self.interval = 5 if target.name == "aws" else 1   # aws는 조회 1번이 SSM 명령 1번

    def rows(self, sql):
        if self.target.name == "aws":
            from . import aws
            return aws.rds_query(sql)
        if self._conn is None:
            import psycopg
            self._conn = psycopg.connect(connect_timeout=3, autocommit=True, **self.target.db)
        return [tuple("" if v is None else str(v) for v in r) for r in self._conn.execute(sql).fetchall()]

    def value(self, sql):
        rows = self.rows(sql)
        return rows[0][0] if rows else None

    def wait(self, sql, expected, timeout=DEADLINE, since=None):
        """sql의 첫 값이 expected가 될 때까지 기다린다. (성공 여부, since부터 걸린 초, 마지막 값)"""
        started = since or time.time()
        last = None
        while time.time() - started < timeout:
            last = self.value(sql)
            if last == expected:
                return True, time.time() - started, last
            time.sleep(self.interval)
        return False, time.time() - started, last

    def close(self):
        if self._conn is not None:
            self._conn.close()


def open_db(target):
    """(Db, None) 또는 (None, 대기 이유)."""
    if target.name == "local":
        import psycopg
        try:
            db = Db(target)
            tables = {r[0] for r in db.rows(
                "select table_name from information_schema.tables where table_schema = 'public'")}
        except psycopg.OperationalError as e:
            return None, f"로컬 DB 접속 실패 ({e.__class__.__name__}) → 'sgd up'"
    else:
        db = Db(target)
        try:
            tables = {r[0] for r in db.rows(
                "select table_name from information_schema.tables where table_schema = current_schema()")}
        except Abort as e:
            return None, f"RDS 조회 불가: {str(e).splitlines()[0]}"
    missing = M1_TABLES - tables
    if missing:
        db.close()
        return None, f"M1 테이블 없음 {sorted(missing)} → 워커/마이그레이션(B)"
    return db, None


# ---------------------------------------------------------------- 보조

def _fixture(name, iid, repo_ids):
    data = json.loads((config.FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    data["installation"]["id"] = iid
    for key in ("repositories", "repositories_added", "repositories_removed"):
        for repo in data.get(key, []):
            repo["id"] = repo_ids.get(repo["id"], repo["id"])
    return json.dumps(data).encode()


def _raw_keys(s3, bucket, delivery, started):
    from botocore.exceptions import ClientError

    days = sorted({(started + timedelta(seconds=d)).strftime("%Y-%m-%d") for d in (-5, 0, 60)})
    found = []
    for day in days:
        try:
            s3.head_object(Bucket=bucket, Key=f"{day}/{delivery}.json")
            found.append(f"{day}/{delivery}.json")
        except ClientError:
            pass
    return found


def _queue_idle(sqs, url, timeout=DEADLINE):
    """큐에 대기/처리 중인 메시지가 없어질 때까지 기다린다."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        a = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=[
            "ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"])["Attributes"]
        if a["ApproximateNumberOfMessages"] == "0" and a["ApproximateNumberOfMessagesNotVisible"] == "0":
            return True
        time.sleep(2)
    return False


def _get_json(url, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    status, _, body = http("GET", url, headers=headers)
    try:
        return status, json.loads(body)
    except ValueError:
        return status, None


# ---------------------------------------------------------------- 점검

def m1(target_name, installation=None, keep=False):
    try:
        t = load_target(target_name)
    except TargetNotReady as e:
        raise Abort(str(e))
    title(f"M1 시연 점검 (대상 {t.name})")
    s3, sqs = t.client("s3"), t.client("sqs")
    results = []

    def add(no, item, status, detail):
        results.append(Result(no, item, status, detail))
        {PASS: ok, FAIL: fail}.get(status, warn)(f"#{no} {item}: {status} — {detail}")

    add("1", "설치 링크", MANUAL,
        f"팀 외부 계정으로 https://github.com/apps/{config.PREFIX}/installations/new 에서 설치 (App 이름이 다르면 주소도 다름)")

    # #2, T7: 잘못된 서명
    iid = random.randint(900_000_000, 999_999_999)
    repo_ids = {r: random.randint(900_000_000, 999_999_999) for r in FIXTURE_REPOS}
    created = _fixture("installation.created", iid, repo_ids)
    started = datetime.now(timezone.utc)
    status, _, delivery, _ = t.send(created, "installation", secret="wrong-secret")
    stored = _raw_keys(s3, t.raw_bucket, delivery, started)
    add("2/T7", "서명 검증", PASS if status == 401 and not stored else FAIL,
        f"잘못된 서명 → HTTP {status}, S3 원본 {len(stored)}건 (SQS 적재는 S3 저장 다음 단계라 함께 0건)")

    # T1: 정상 서명 → 2xx, 10초, S3 원본
    started = datetime.now(timezone.utc)
    sent_at = time.time()
    status, body, delivery, elapsed = t.send(created, "installation")
    stored = _raw_keys(s3, t.raw_bucket, delivery, started)
    add("T1", "수신", PASS if 200 <= status < 300 and elapsed < 10 and len(stored) == 1 else FAIL,
        f"HTTP {status}, {elapsed:.2f}초, S3 {stored[0] if stored else '없음'}")

    db, why = open_db(t)
    if db is None:
        for no, item in (("3/T2", "등록 (fixture)"), ("5/T5", "재전송"), ("4", "repo 변경")):
            add(no, item, WAIT, why)
        if installation:
            add("3", f"실제 설치 {installation}", WAIT, why)
        _check_api(t, add, None, repo_ids, installation)
    else:
        try:
            _check_db(t, db, sqs, add, iid, repo_ids, created, delivery, sent_at, installation)
            # aws는 아래 finally에서 fixture 행을 지우므로, 조회 API(#6)는 지우기 전에 확인한다
            _check_api(t, add, iid, repo_ids, installation)
        finally:
            if t.name == "aws" and not keep:
                # P0부터 activities가 repos를 참조한다 (가짜 repo에는 보통 활동이 없지만 FK 때문에 먼저 지운다)
                db.rows("do $$ begin if to_regclass('public.activities') is not null then "
                        f"delete from activities where repo_id in (select repo_id from repos where installation_id = {int(iid)}); "
                        "end if; end $$")
                db.rows(f"delete from repos where installation_id = {int(iid)}")
                db.rows(f"delete from installations where installation_id = {int(iid)}")
                info(f"fixture 설치 {iid} 행 삭제 (aws, --keep이면 남김)")
            db.close()

    dlq =sqs.get_queue_attributes(QueueUrl=t.dlq_url, AttributeNames=["ApproximateNumberOfMessages"])
    n = dlq["Attributes"]["ApproximateNumberOfMessages"]
    add("T5", "DLQ", PASS if n == "0" else FAIL, f"DLQ {n}건")

    _check_cost(t, add)
    path = write_report(t, results, installation)
    ok(f"증빙 표: {path.relative_to(config.REPO)}")
    failed = [r for r in results if r.status == FAIL]
    if failed:
        raise Abort(f"실패 {len(failed)}건: " + ", ".join(f"#{r.no}" for r in failed))
    return results


def _check_db(t, db, sqs, add, iid, repo_ids, created, delivery, sent_at, installation):
    _, r2, r3 = (repo_ids[r] for r in FIXTURE_REPOS)
    count_repos = f"select count(*) from repos where installation_id = {iid} and status = 'LINKED'"

    # #3, T2: 설치(T1에서 보낸 것) → 전송부터 60초 안에 installations 1행(ACTIVE), repos 2행
    done, secs, last = db.wait(
        f"select status from installations where installation_id = {iid}", "ACTIVE", since=sent_at)
    done = done and secs <= DEADLINE
    repos_ok = done and db.wait(count_repos, "2", 10)[0]
    add("3/T2", "등록 (fixture)", PASS if done and repos_ok else FAIL,
        f"installations {iid} → {last or '없음'} ({secs:.1f}초), LINKED repo {db.value(count_repos)}개 (기대 2)")

    # #5, T5: 같은 delivery 2회 재전송 → 처리 1회, 행 그대로
    for _ in range(2):
        t.send(created, "installation", delivery=delivery)
    idle = _queue_idle(sqs, t.queue_url)
    time.sleep(2)
    # delivery는 이 함수가 만든 UUID (target.send) → SQL에 넣어도 안전
    processed = db.value(f"select count(*) from processed_deliveries where delivery_id = '{delivery}'")
    inst_rows = db.value(f"select count(*) from installations where installation_id = {iid}")
    add("5/T5", "재전송", PASS if idle and processed == "1" and inst_rows == "1" and db.value(count_repos) == "2" else FAIL,
        f"같은 delivery 2회 재전송 → processed_deliveries {processed}행, installations {inst_rows}행, "
        f"LINKED repo {db.value(count_repos)}개" + ("" if idle else " (큐가 60초 안에 비지 않음)"))

    # #4: repo 추가/제거
    since = time.time()
    t.send(_fixture("installation_repositories.added", iid, repo_ids), "installation_repositories")
    added = db.wait(f"select status from repos where repo_id = {r3}", "LINKED", since=since)
    since = time.time()
    t.send(_fixture("installation_repositories.removed", iid, repo_ids), "installation_repositories")
    removed = db.wait(f"select status from repos where repo_id = {r2}", "UNLINKED", since=since)
    add("4", "repo 변경", PASS if added[0] and removed[0] else FAIL,
        f"추가 {r3} → {added[2] or '없음'} ({added[1]:.1f}초), 제거 {r2} → {removed[2] or '없음'} ({removed[1]:.1f}초)")

    # 실제 설치 (시연)
    if installation:
        row = db.rows(f"select account_login, account_type, repo_selection, status, installed_at "
                      f"from installations where installation_id = {int(installation)}")
        if not row:
            add("3", f"실제 설치 {installation}", FAIL, "installations에 없음 (App 설치 후 1분 기다렸는지, worker 로그 확인)")
        else:
            login, atype, selection, status, installed_at = row[0]
            linked = db.value(f"select count(*) from repos where installation_id = {int(installation)} "
                              f"and status = 'LINKED'")
            add("3", f"실제 설치 {installation}", PASS if status == "ACTIVE" and linked != "0" else FAIL,
                f"{login}({atype}) {selection} {status}, 설치 {installed_at}, LINKED repo {linked}개")


def _check_api(t, add, fixture_iid, repo_ids, installation):
    if not t.edge_url:
        add("6", "조회 API", WAIT, "CloudFront 없음 (web 모듈 적용 전)")
        return
    url = f"{t.edge_url}/api/installations"
    status, _ = _get_json(url)
    if status in (404, 501):
        add("6", "조회 API", WAIT, f"GET /api/installations → {status} (api 구현(C) 대기)")
        return
    if status not in (401, 403):
        add("6", "조회 API", FAIL, f"토큰 없이 호출했는데 {status} (401/403이어야 함)")
        return
    if not t.admin_token:
        add("6", "조회 API", WAIT, "관리자 토큰 없음 (SSM admin-token)")
        return
    status, body = _get_json(url, t.admin_token)
    items = (body or {}).get("items") if isinstance(body, dict) else None
    if status != 200 or not isinstance(items, list):
        add("6", "조회 API", FAIL, f"관리자 토큰으로 {status}, items 없음")
        return
    ids = {i.get("installation_id") for i in items}
    want = [i for i in (fixture_iid, int(installation) if installation else None) if i]
    missing = [i for i in want if i not in ids]
    add("6", "조회 API", PASS if not missing else FAIL,
        f"토큰 없음 401/403, 관리자 토큰 200, 설치 {len(items)}개"
        + (f", 없음: {missing}" if missing else (f", 확인: {want}" if want else "")))


def _check_cost(t, add):
    if t.name != "aws":
        add("7", "비용", NA, "로컬. AWS 대상에서 Budgets 확인 + Billing 화면 캡처")
        return
    from botocore.exceptions import ClientError

    try:
        account = t.client("sts").get_caller_identity()["Account"]
        budgets = t.client("budgets").describe_budgets(AccountId=account).get("Budgets", [])
    except ClientError as e:
        add("7", "비용", MANUAL, f"Budgets 조회 불가 ({e.response['Error']['Code']}) → 콘솔에서 확인")
        return
    names = ", ".join(f"{b['BudgetName']}({b['BudgetLimit']['Amount']} {b['BudgetLimit']['Unit']})" for b in budgets)
    add("7", "비용 (Budgets)", PASS if budgets else FAIL, f"예산 {len(budgets)}개: {names or '없음'}")
    add("7", "비용 (Billing)", MANUAL, "Billing → 청구서에서 당일 과금 0원 화면 캡처")


# ---------------------------------------------------------------- 증빙 표

def write_report(t, results, installation=None):
    now = datetime.now(KST)
    lines = [
        f"# M1 시연 점검 ({t.name})",
        "",
        f"- 시각: {now:%Y-%m-%d %H:%M:%S} KST",
        f"- Webhook: {t.webhook_url}",
        f"- 웹/API: {t.edge_url or '없음'}",
    ]
    if installation:
        lines.append(f"- 실제 설치 ID: {installation}")
    lines += ["", "| # | 항목 | 결과 | 내용 |", "| --- | --- | --- | --- |"]
    lines += [f"| {r.no} | {r.item} | {r.status} | {r.detail.replace('|', '/')} |" for r in results]
    lines += [
        "",
        "## 함께 캡처할 화면 (명세 6-2)",
        "- S3 raw 버킷: 위 T1의 원본 객체",
        "- SQS: 메시지 0건, DLQ 0건",
        "- DB: installations, repos 조회 결과",
        "- Billing: 당일 과금 0원, Budgets 알림 설정",
        "",
    ]
    out = config.STATE_DIR / "evidence"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"m1-{now:%Y%m%d-%H%M%S}-{t.name}.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
