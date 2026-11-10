"""fixtures/github/*.json 형식 검사. sgd send와 e2e 테스트가 기대하는 구조를 지키는지 확인한다 (AWS 불필요)."""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = sorted((ROOT / "fixtures" / "github").glob("*.json"))
SCHEMA = json.loads((ROOT / "docs" / "contracts" / "sqs-message.schema.json").read_text(encoding="utf-8"))
CONTRACT_EVENTS = set(SCHEMA["properties"]["event"]["enum"])
ACTIVITY_EVENTS = {"push", "pull_request", "pull_request_review", "issues"}
FIXTURE_REPO_IDS = {30000001, 30000002, 30000003}


def _event(path):
    return path.stem.split(".")[0]          # sgd send와 같은 규칙


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.stem)
def test_fixture_event_and_ids(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    assert _event(path) in CONTRACT_EVENTS, "파일 이름 앞부분이 계약(7-1) event가 아님"
    assert isinstance(data["installation"]["id"], int)
    if _event(path) in ACTIVITY_EVENTS:
        assert data["repository"]["id"] in FIXTURE_REPO_IDS, "e2e가 repo id를 바꿔 끼우려면 fixture repo id여야 함"


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.stem)
def test_fixture_has_no_real_email(path):
    """합성 데이터만: 이메일은 example.com, GitHub noreply 형식만 허용 (실제 delivery로 교체할 때도 지운다)."""
    text = path.read_text(encoding="utf-8")
    for email in re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text):
        assert email.endswith(("@example.com", "@users.noreply.github.com", "noreply@github.com")), email


def test_all_contract_events_have_a_fixture():
    assert {_event(p) for p in FIXTURES} == CONTRACT_EVENTS
