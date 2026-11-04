"""로컬 S3 raw와 큐 상태를 본다 (메시지를 꺼내지 않으므로 워커에 영향 없음).

docker compose -f compose/local/compose.yml exec ingest python peek.py
"""

import os

import boto3

PREFIX = "student-github-dashboard"
s3 = boto3.client("s3")
sqs = boto3.client("sqs")

objs = s3.list_objects_v2(Bucket=f"{PREFIX}-raw-events").get("Contents", [])
print(f"S3 raw 객체: {len(objs)}개")
for o in sorted(objs, key=lambda o: o["LastModified"])[-10:]:
    print(f"  {o['Key']}  ({o['Size']} bytes)")

for name in (f"{PREFIX}-events", f"{PREFIX}-events-dlq"):
    url = sqs.get_queue_url(QueueName=name)["QueueUrl"]
    a = sqs.get_queue_attributes(
        QueueUrl=url,
        AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"],
    )["Attributes"]
    print(f"SQS {name}: 대기 {a['ApproximateNumberOfMessages']}, 처리 중 {a['ApproximateNumberOfMessagesNotVisible']}")
