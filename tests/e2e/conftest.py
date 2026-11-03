"""E2E 공통 도구. 대상은 SGD_TARGET(local|aws)로 정해지고, 테스트는 대상과 무관하게 같은 코드다."""

import json
import os
import random
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from sgd.targets import TargetNotReady, load_target

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "github"


@pytest.fixture(scope="session")
def target():
    try:
        return load_target(os.environ.get("SGD_TARGET", "local"))
    except TargetNotReady as e:
        pytest.skip(str(e))


@pytest.fixture(scope="session")
def s3(target):
    return target.client("s3")


@pytest.fixture(scope="session")
def sqs(target):
    return target.client("sqs")


@pytest.fixture(scope="session")
def db(target):
    """M1 테이블이 있을 때만 DB 연결을 준다. 없으면 skip (워커 미구현 또는 RDS 직접 접속 불가)."""
    if not target.db:
        pytest.skip(f"{target.name}: DB 직접 접속 불가 (RDS는 VPC 내부)")
    import psycopg

    try:
        conn = psycopg.connect(connect_timeout=3, autocommit=True, **target.db)
    except psycopg.OperationalError as e:
        pytest.skip(f"DB 접속 실패: {e}")
    tables = {t for (t,) in conn.execute(
        "select table_name from information_schema.tables where table_schema = 'public'")}
    missing = {"installations", "repos", "processed_deliveries"} - tables
    if missing:
        conn.close()
        pytest.skip(f"M1 테이블 없음 {sorted(missing)} → 워커/마이그레이션(B) 구현 후 통과 대상")
    yield conn
    conn.close()


def load_fixture(name, installation_id=None, repo_ids=None):
    """fixture를 읽어 ID를 테스트마다 고유하게 바꾼다 (다른 테스트, 재실행과 섞이지 않게)."""
    data = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    if installation_id is not None and "installation" in data:
        data["installation"]["id"] = installation_id
    if repo_ids:
        for key in ("repositories", "repositories_added", "repositories_removed"):
            for repo in data.get(key, []):
                if repo["id"] in repo_ids:
                    repo["id"] = repo_ids[repo["id"]]
        if data.get("repository", {}).get("id") in repo_ids:   # push, pull_request, issues
            data["repository"]["id"] = repo_ids[data["repository"]["id"]]
    return data


def unique_id():
    return random.randint(900_000_000, 999_999_999)


def body_of(data):
    return json.dumps(data).encode()


def raw_key_candidates(delivery, started):
    """수신 시각(UTC) 기준 날짜 키. 자정 경계를 고려해 전후 날짜도 후보로 둔다."""
    days = {(started + timedelta(seconds=d)).strftime("%Y-%m-%d") for d in (-5, 0, 60)}
    return [f"{day}/{delivery}.json" for day in sorted(days)]


def now_utc():
    return datetime.now(timezone.utc)


def raw_exists(s3, bucket, delivery, started):
    from botocore.exceptions import ClientError

    found = []
    for key in raw_key_candidates(delivery, started):
        try:
            s3.head_object(Bucket=bucket, Key=key)
            found.append(key)
        except ClientError:
            pass
    return found


def wait_until(fn, timeout=60, interval=1.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(interval)
    return last
