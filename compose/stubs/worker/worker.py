"""임시 worker stub: 큐에서 메시지를 꺼내 S3 원본을 확인하고 로그만 남긴 뒤 삭제한다. DB에는 쓰지 않는다.

실제 워커(B)가 할 일: delivery_id 중복 제거 → 이벤트별 upsert(명세 6-1) → 성공 시 메시지 삭제.
"""

import json
import os
import time

import boto3
from botocore.exceptions import ClientError

sqs = boto3.client("sqs")
s3 = boto3.client("s3")
QUEUE_URL = os.environ["QUEUE_URL"]
RAW_BUCKET = os.environ["RAW_BUCKET"]


def main():
    print(json.dumps({"stub": "worker", "status": "polling", "queue": QUEUE_URL}))
    while True:
        try:
            resp = sqs.receive_message(QueueUrl=QUEUE_URL, MaxNumberOfMessages=10, WaitTimeSeconds=20)
        except ClientError as e:
            print(json.dumps({"stub": "worker", "error": str(e)}))
            time.sleep(3)
            continue
        for m in resp.get("Messages", []):
            msg = json.loads(m["Body"])
            raw = json.loads(s3.get_object(Bucket=RAW_BUCKET, Key=msg["s3_key"])["Body"].read())
            print(json.dumps({
                "stub": "worker", "delivery_id": msg["delivery_id"], "event": msg["event"],
                "action": raw.get("action"), "installation_id": (raw.get("installation") or {}).get("id"),
            }))
            sqs.delete_message(QueueUrl=QUEUE_URL, ReceiptHandle=m["ReceiptHandle"])


if __name__ == "__main__":
    main()
