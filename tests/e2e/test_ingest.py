"""수신부 E2E (명세 6-1, 점검조건 T1·T7). local과 aws에서 같은 테스트를 실행한다.

저장까지 가는 테스트는 등록되지 않은 repo의 push를 보낸다. 워커는 이것을 DB에 남기지 않아야 하므로
aws 대상에서 실행해도 운영 DB에 가짜 설치가 생기지 않는다 (M1: IGNORED, P0: 미등록 repo라 무시).
"""

import hashlib
import hmac
import uuid

from conftest import body_of, load_fixture, now_utc, raw_exists

from sgd.util import http


def test_T1_valid_webhook_is_accepted_and_raw_stored(target, s3):
    """T1: 정상 서명 → 10초 안에 2xx, S3 원본 1개.

    SQS 1건은 워커가 바로 소비하므로 여기서는 확인하지 않는다 (DB 테스트와 워커 로그로 확인).
    """
    started = now_utc()
    status, body, delivery, elapsed = target.send(body_of(load_fixture("push")), "push")
    assert 200 <= status < 300, body
    assert elapsed < 10, f"응답 {elapsed:.1f}s (기준 10초, Cold Start 포함)"
    assert len(raw_exists(s3, target.raw_bucket, delivery, started)) == 1


def test_T7_invalid_signature_is_401_and_nothing_stored(target, s3):
    """T7: 잘못된 서명 → 401, S3에 0건 (SQS도 S3 다음 단계라 기록되지 않음)."""
    started = now_utc()
    status, _, delivery, _ = target.send(body_of(load_fixture("installation.created")), "installation", secret="wrong-secret")
    assert status == 401
    assert raw_exists(s3, target.raw_bucket, delivery, started) == []


def test_tampered_body_is_401(target, s3):
    """원본에 대해 올바르게 서명한 뒤 본문만 바꾸면 401."""
    original = body_of(load_fixture("installation.created"))
    signature = "sha256=" + hmac.new(target.webhook_secret.encode(), original, hashlib.sha256).hexdigest()
    tampered = original.replace(b'"created"', b'"deleted"')
    delivery = str(uuid.uuid4())
    started = now_utc()
    status, _, _ = http("POST", target.webhook_url, body=tampered, headers={
        "Content-Type": "application/json", "X-GitHub-Event": "installation",
        "X-GitHub-Delivery": delivery, "X-Hub-Signature-256": signature})
    assert status == 401
    assert raw_exists(s3, target.raw_bucket, delivery, started) == []


def test_ping_is_acknowledged_without_storing(target, s3):
    started = now_utc()
    status, _, delivery, _ = target.send(b'{"zen":"Keep it logically awesome."}', "ping")
    assert status == 200
    assert raw_exists(s3, target.raw_bucket, delivery, started) == []


def test_redelivery_keeps_single_raw_object(target, s3):
    """재전송(같은 delivery_id)은 S3 원본을 덮어써 1개만 남는다. DB 중복 방지는 test_pipeline_db에서 확인."""
    body = body_of(load_fixture("push"))
    started = now_utc()
    s1, _, delivery, _ = target.send(body, "push")
    s2, _, _, _ = target.send(body, "push", delivery=delivery)
    assert (s1, s2) == (202, 202)
    assert len(raw_exists(s3, target.raw_bucket, delivery, started)) == 1


def test_dlq_is_empty(target, sqs):
    """T5 일부: DLQ 0건 (워커가 5회 실패한 메시지가 없어야 한다)."""
    attrs = sqs.get_queue_attributes(QueueUrl=target.dlq_url, AttributeNames=["ApproximateNumberOfMessages"])
    assert attrs["Attributes"]["ApproximateNumberOfMessages"] == "0"
