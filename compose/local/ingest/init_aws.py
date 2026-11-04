"""moto에 운영과 같은 이름/설정으로 S3·SQS·SSM을 만든다 (infra/modules/ingest, secrets와 동일). 여러 번 실행해도 안전."""

import json
import os
import time

import boto3
from botocore.exceptions import ClientError, EndpointConnectionError

PREFIX = "student-github-dashboard"
REGION = os.environ.get("AWS_DEFAULT_REGION", "ap-northeast-2")

s3 = boto3.client("s3")
sqs = boto3.client("sqs")
ssm = boto3.client("ssm")


def wait_for_moto():
    for _ in range(60):
        try:
            s3.list_buckets()
            return
        except (EndpointConnectionError, ClientError):
            time.sleep(1)
    raise SystemExit("moto에 연결하지 못했다")


def create_bucket(name):
    try:
        s3.create_bucket(Bucket=name, CreateBucketConfiguration={"LocationConstraint": REGION})
    except ClientError as e:
        if e.response["Error"]["Code"] not in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
            raise


def create_queues():
    dlq_url = sqs.create_queue(
        QueueName=f"{PREFIX}-events-dlq",
        Attributes={"MessageRetentionPeriod": "1209600"},
    )["QueueUrl"]
    dlq_arn = sqs.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    sqs.create_queue(
        QueueName=f"{PREFIX}-events",
        Attributes={
            "VisibilityTimeout": "60",
            "ReceiveMessageWaitTimeSeconds": "20",
            "MessageRetentionPeriod": "345600",
            "RedrivePolicy": json.dumps({"deadLetterTargetArn": dlq_arn, "maxReceiveCount": "5"}),
        },
    )


def put_params():
    # 로컬 전용 값. 운영 값과 절대 같게 쓰지 않는다.
    values = {
        "webhook-secret": os.environ["LOCAL_WEBHOOK_SECRET"],
        "db-password": os.environ["LOCAL_DB_PASSWORD"],
        "github-app-key": "CHANGE_ME",
        "github-client-secret": "CHANGE_ME",
        "session-secret": "local-session-secret-not-for-production",
        "origin-verify": os.environ.get("LOCAL_ORIGIN_VERIFY", "local-origin-verify-not-for-production"),
        "admin-token": "local-admin-token",
    }
    for name, value in values.items():
        ssm.put_parameter(Name=f"/{PREFIX}/{name}", Value=value, Type="SecureString", Overwrite=True)


if __name__ == "__main__":
    wait_for_moto()
    create_bucket(f"{PREFIX}-raw-events")
    create_bucket(f"{PREFIX}-web")
    create_queues()
    put_params()
    print("local AWS ready: S3 raw/web, SQS events(+DLQ), SSM 7개")
