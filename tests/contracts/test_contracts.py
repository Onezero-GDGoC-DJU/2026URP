"""docs/contracts/ 문법 검사와, 수신 Lambda가 만드는 큐 메시지가 계약(7-1)을 지키는지 확인한다. AWS/네트워크 불필요."""

import base64
import hashlib
import hmac
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONTRACTS = ROOT / "docs" / "contracts"
SCHEMAS = sorted([CONTRACTS / "sqs-message.schema.json", *(CONTRACTS / "public").glob("*.schema.json")])

jsonschema = pytest.importorskip("jsonschema")
FORMAT_CHECKER = jsonschema.Draft202012Validator.FORMAT_CHECKER


def _validator(path):
    schema = json.loads(path.read_text(encoding="utf-8"))
    return jsonschema.Draft202012Validator(schema, format_checker=FORMAT_CHECKER)


@pytest.mark.parametrize("path", SCHEMAS, ids=lambda p: p.name)
def test_json_schema_is_valid(path):
    schema = json.loads(path.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    for example in schema.get("examples", []):
        _validator(path).validate(example)


def test_openapi_is_valid():
    yaml = pytest.importorskip("yaml")
    validator = pytest.importorskip("openapi_spec_validator")
    spec = yaml.safe_load((CONTRACTS / "openapi.yaml").read_text(encoding="utf-8"))
    validator.validate(spec)
    for path in ("/api/health", "/api/version", "/api/installations"):
        assert spec["paths"][path]["get"]["x-stage"] == "M1"


def test_public_schemas_reject_extra_fields():
    """T8: 허용 필드 외(로그인, repo 이름 등)가 들어가면 검증 실패해야 한다."""
    v = _validator(CONTRACTS / "public" / "summary.schema.json")
    doc = {"schema_version": 1, "generated_at": "2026-11-26T00:00:00Z", "approved_teams": 1,
           "linked_repos": 2, "participants": 3, "totals": {"commits": 1, "prs": 0, "issues": 0}}
    v.validate(doc)
    with pytest.raises(jsonschema.ValidationError):
        v.validate({**doc, "repos": ["example-student/private-repo"]})
    with pytest.raises(jsonschema.ValidationError):
        v.validate({**doc, "totals": {**doc["totals"], "top_committer": "example-student"}})


def test_ingest_lambda_message_matches_contract(monkeypatch):
    """수신 Lambda(handler.py)가 SQS에 넣는 메시지가 sqs-message.schema.json을 통과한다."""
    sys.path.insert(0, str(ROOT / "lambda" / "ingest" / "src"))
    import handler

    secret = "s" * 64
    sent, puts = [], []

    class FakeSSM:
        def get_parameter(self, **_):
            return {"Parameter": {"Value": secret}}

    class FakeS3:
        def put_object(self, **kw):
            puts.append(kw)

    class FakeSQS:
        def send_message(self, **kw):
            sent.append(kw)

    fakes = {"ssm": FakeSSM(), "s3": FakeS3(), "sqs": FakeSQS()}
    monkeypatch.setattr(handler, "_client", lambda name: fakes[name])
    monkeypatch.setitem(handler._secret_cache, "value", None)
    monkeypatch.setenv("WEBHOOK_SECRET_PARAM", "/student-github-dashboard/webhook-secret")
    monkeypatch.setenv("RAW_BUCKET", "raw")
    monkeypatch.setenv("QUEUE_URL", "https://sqs.example/q")

    body = json.dumps({"action": "created", "installation": {"id": 1}}).encode()
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    event = {
        "headers": {"x-hub-signature-256": sig, "x-github-event": "installation",
                    "x-github-delivery": "11111111-2222-3333-4444-555555555555"},
        "body": base64.b64encode(body).decode(), "isBase64Encoded": True,
        "requestContext": {"http": {"method": "POST"}},
    }
    resp = handler.handler(event, None)
    assert resp["statusCode"] == 202, resp
    assert len(sent) == 1
    message = json.loads(sent[0]["MessageBody"])
    _validator(CONTRACTS / "sqs-message.schema.json").validate(message)
    assert message["s3_key"] == puts[0]["Key"]
