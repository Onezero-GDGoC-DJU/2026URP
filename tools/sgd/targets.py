"""테스트/전송 대상(local, aws)의 접속 정보. 테스트 코드는 대상이 무엇인지 몰라도 되게 한다."""

import hashlib
import hmac
import time
import uuid
from dataclasses import dataclass, field
from typing import Optional

from . import config
from .util import http


class TargetNotReady(Exception):
    pass


@dataclass
class Target:
    name: str
    webhook_url: str
    webhook_secret: str
    raw_bucket: str
    queue_url: str
    dlq_url: Optional[str] = None
    endpoint_url: Optional[str] = None      # local만 (moto)
    edge_url: Optional[str] = None          # CloudFront 또는 대역
    origin_url: Optional[str] = None        # EC2 Caddy 직접 (local만)
    origin_verify: Optional[str] = None
    db: Optional[dict] = None               # psycopg 접속 인자 (local만, RDS는 VPC 내부)
    admin_token: Optional[str] = None       # GET /api/installations (M1 임시 관리자 토큰)
    session_kwargs: dict = field(default_factory=dict)

    def client(self, service):
        import boto3

        session = boto3.Session(region_name=config.REGION, **self.session_kwargs)
        return session.client(service, endpoint_url=self.endpoint_url)

    def send(self, body: bytes, event: str, delivery: Optional[str] = None, secret: Optional[str] = None):
        """서명해서 webhook으로 보낸다. (status, response body, delivery_id, 소요 초)"""
        delivery = delivery or str(uuid.uuid4())
        key = (secret if secret is not None else self.webhook_secret).encode()
        signature = "sha256=" + hmac.new(key, body, hashlib.sha256).hexdigest()
        started = time.time()
        status, _, resp = http(
            "POST", self.webhook_url, body=body,
            headers={
                "Content-Type": "application/json",
                "X-GitHub-Event": event,
                "X-GitHub-Delivery": delivery,
                "X-Hub-Signature-256": signature,
                "User-Agent": "sgd-test-sender",
            },
        )
        return status, resp.decode(errors="replace"), delivery, time.time() - started


def local_target(host=config.DOCKER_HOST_ALIAS):
    p = config.LOCAL_PORTS
    moto = f"http://{host}:{p['moto']}"
    return Target(
        name="local",
        webhook_url=f"http://{host}:{p['ingest']}/webhook",
        webhook_secret=config.LOCAL_SECRETS["webhook-secret"],
        raw_bucket=f"{config.PREFIX}-raw-events",
        queue_url=f"{moto}/{config.LOCAL_ACCOUNT_ID}/{config.PREFIX}-events",
        dlq_url=f"{moto}/{config.LOCAL_ACCOUNT_ID}/{config.PREFIX}-events-dlq",
        endpoint_url=moto,
        edge_url=f"http://{host}:{p['edge']}",
        origin_url=f"http://{host}:{p['origin']}",
        origin_verify=config.LOCAL_SECRETS["origin-verify"],
        db={"host": host, "port": p["postgres"], **config.LOCAL_DB},
        admin_token=config.LOCAL_ADMIN_TOKEN,
        session_kwargs={"aws_access_key_id": "test", "aws_secret_access_key": "test"},
    )


def aws_target():
    """배포된 자원을 이름으로 찾는다 (Terraform state 접근 없이 IAM 권한만으로)."""
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

    s = boto3.Session(region_name=config.REGION)
    try:
        s.client("sts").get_caller_identity()
    except (NoCredentialsError, ClientError, BotoCoreError) as e:
        raise TargetNotReady(f"AWS 자격증명이 없거나 잘못됨 → 'sgd aws login' ({e.__class__.__name__})")

    try:
        fn = s.client("lambda").get_function_configuration(FunctionName=f"{config.PREFIX}-ingest")
        env = fn["Environment"]["Variables"]
        apis = s.client("apigatewayv2").get_apis()["Items"]
        api = next(a for a in apis if a["Name"] == f"{config.PREFIX}-webhook")
        secret = s.client("ssm").get_parameter(
            Name=config.ssm_name("webhook-secret"), WithDecryption=True
        )["Parameter"]["Value"]
        dlq_url = s.client("sqs").get_queue_url(QueueName=f"{config.PREFIX}-events-dlq")["QueueUrl"]
    except (ClientError, StopIteration, KeyError) as e:
        raise TargetNotReady(f"AWS 수신부가 아직 없음 → 'sgd up' (대상 aws)로 초기 세팅 ({e.__class__.__name__})")

    admin_token = None
    try:
        admin_token = s.client("ssm").get_parameter(
            Name=config.ssm_name("admin-token"), WithDecryption=True)["Parameter"]["Value"]
    except ClientError:
        pass

    edge_url = None
    try:
        for d in s.client("cloudfront").list_distributions().get("DistributionList", {}).get("Items", []):
            if d.get("Comment") == config.PREFIX:
                edge_url = f"https://{d['DomainName']}"
    except ClientError:
        pass

    return Target(
        name="aws",
        webhook_url=f"{api['ApiEndpoint']}/webhook",
        webhook_secret=secret,
        raw_bucket=env["RAW_BUCKET"],
        queue_url=env["QUEUE_URL"],
        dlq_url=dlq_url,
        edge_url=edge_url,
        admin_token=admin_token if admin_token != config.PLACEHOLDER else None,
    )


def load_target(name=None):
    name = name or config.get_target()
    if name == "local":
        return local_target()
    if name == "aws":
        return aws_target()
    raise ValueError(f"알 수 없는 대상: {name}")
