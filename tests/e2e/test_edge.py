"""사용자 경로: CloudFront → EC2(Caddy) → api (명세 4장 경로 규칙, X-Origin-Verify)."""

import pytest

from sgd.util import http


@pytest.fixture(scope="module")
def edge(target):
    if not target.edge_url:
        pytest.skip(f"{target.name}: CloudFront 없음 (web 모듈 적용 전)")
    return target.edge_url


def test_api_health_through_edge(edge):
    """M1: GET /api/health 200 (CloudFront → Caddy → api)."""
    status, _, body = http("GET", f"{edge}/api/health")
    assert status == 200, body


def test_api_version_through_edge(edge):
    status, _, body = http("GET", f"{edge}/api/version")
    assert status == 200, body


def test_spa_route_falls_back_to_html(edge):
    """SPA: 없는 경로도 index.html(또는 안내 페이지)로 200."""
    status, headers, _ = http("GET", f"{edge}/projects/1/activities")
    assert status == 200
    assert "text/html" in {k.lower(): v for k, v in headers.items()}.get("content-type", "")


def test_origin_rejects_requests_without_verify_header(target):
    """EC2 직접 접근 차단: X-Origin-Verify 없으면 403, 맞으면 통과."""
    if not target.origin_url:
        pytest.skip(f"{target.name}: EC2 직접 접근은 보안그룹이 막음 (로컬에서만 시험)")
    assert http("GET", f"{target.origin_url}/api/health")[0] == 403
    assert http("GET", f"{target.origin_url}/api/health", headers={"X-Origin-Verify": "wrong"})[0] == 403
    assert http("GET", f"{target.origin_url}/api/health", headers={"X-Origin-Verify": target.origin_verify})[0] == 200
