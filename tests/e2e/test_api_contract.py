"""API(C)와 공개 JSON(B)이 계약을 지키는지 (명세 6-2 #6, 8장, 7-3, T8). 구현 전(stub)에는 skip된다."""

import json
import re

import pytest
from conftest import body_of, load_fixture, unique_id, wait_until

from sgd.util import http

CONTRACTS = __import__("pathlib").Path(__file__).resolve().parents[2] / "docs" / "contracts"
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


@pytest.fixture(scope="module")
def edge(target):
    if not target.edge_url:
        pytest.skip(f"{target.name}: CloudFront 없음 (web 모듈 적용 전)")
    return target.edge_url


@pytest.fixture(scope="module")
def real_api(edge):
    status, _, body = http("GET", f"{edge}/api/installations")
    if status == 501:
        pytest.skip("api가 아직 stub → backend/api(C) 구현 후 통과 대상")
    return edge


def _get(url, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    status, _, body = http("GET", url, headers=headers)
    return status, (json.loads(body) if body and status < 500 else body)


def test_version_matches_contract(edge):
    """GET /api/version → {"version": APP_VERSION}"""
    status, body = _get(f"{edge}/api/version")
    assert status == 200
    assert isinstance(body.get("version"), str) and body["version"]


def test_installations_requires_admin_token(real_api, target):
    """#6: 토큰 없거나 틀리면 401/403."""
    assert _get(f"{real_api}/api/installations")[0] in (401, 403)
    assert _get(f"{real_api}/api/installations", "wrong-token")[0] in (401, 403)


def test_installations_lists_registered_installation(real_api, target, request):
    """#6: 설치 이벤트 → 워커 저장 → GET /api/installations에 설치와 repo가 보인다."""
    if target.name == "aws":
        # 지우는 단계가 없어 가짜 설치·repo가 운영 DB에 남고 /admin 통계에 보인다
        pytest.skip("aws: 운영에 가짜 설치가 남음 → 'sgd check m1 --target aws'(확인 후 fixture 삭제)로 확인")
    if target.db:
        request.getfixturevalue("db")  # 로컬: M1 테이블이 없으면(워커 미구현) skip
    if not target.admin_token:
        pytest.skip("관리자 토큰 없음")
    iid = unique_id()
    ids = {30000001: unique_id(), 30000002: unique_id(), 30000003: unique_id()}
    assert target.send(body_of(load_fixture("installation.created", iid, ids)), "installation")[0] == 202

    def listed():
        status, body = _get(f"{real_api}/api/installations", target.admin_token)
        assert status == 200, body
        return next((i for i in body["items"] if i["installation_id"] == iid), None)

    item = wait_until(listed, 60)
    assert item, "60초 안에 /api/installations에 나타나지 않음"
    assert item["status"] == "ACTIVE"
    assert {r["repo_id"] for r in item["repos"]} == {ids[30000001], ids[30000002]}


PUBLIC_FILES = ["summary", "weekly", "teams"]


@pytest.mark.parametrize("name", PUBLIC_FILES)
def test_public_json_matches_schema_and_has_no_personal_data(target, s3, name):
    """T8: data/public/*.json이 있으면 스키마 통과 + 이메일 문자열 0건. 없으면 skip (P1 공개 스냅샷 전)."""
    jsonschema = pytest.importorskip("jsonschema")
    from botocore.exceptions import ClientError

    try:
        raw = s3.get_object(Bucket="student-github-dashboard-web", Key=f"data/public/{name}.json")["Body"].read()
    except ClientError:
        pytest.skip(f"data/public/{name}.json 없음 → 공개 스냅샷(B, P1) 구현 후 통과 대상")
    schema = json.loads((CONTRACTS / "public" / f"{name}.schema.json").read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(
        schema, format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER).validate(json.loads(raw))
    assert not EMAIL_RE.search(raw.decode("utf-8")), "공개 JSON에 이메일 형태 문자열이 있음"
