"""이름, 경로, 로컬 고정값. 자원 이름은 infra/ 및 compose/local/과 같아야 한다."""

import os
from pathlib import Path

PREFIX = "student-github-dashboard"
REGION = "ap-northeast-2"

REPO = Path(os.environ.get("SGD_REPO", "/repo"))
STATE_DIR = REPO / ".sgd"
TARGET_FILE = STATE_DIR / "target"
SECRETS_DROP_DIR = STATE_DIR / "secrets"
LOCAL_GITHUB_DIR = STATE_DIR / "local"          # 개발용 GitHub App 값 (github.env, github-app-key.pem)
ENV_ACTIVE_FILE = REPO / ".env.active"
LOCAL_COMPOSE = REPO / "compose" / "local" / "compose.yml"
TF_DIR = REPO / "infra" / "envs" / "prod"
CONTRACTS = REPO / "docs" / "contracts"
WEB_DIST = REPO / "web" / "dist"
TF_PLAN = Path(os.environ.get("TF_DATA_DIR", "/tfdata")) / "tfplan"
FIXTURES = REPO / "fixtures" / "github"

TARGETS = ("local", "aws")

# toolbox 컨테이너에서 호스트에 게시된 포트로 접근할 때 쓰는 이름
DOCKER_HOST_ALIAS = os.environ.get("SGD_DOCKER_HOST_ALIAS", "host.docker.internal")

LOCAL_PORTS = {
    "edge": 8000,      # CloudFront 대역
    "origin": 8088,    # EC2의 Caddy (X-Origin-Verify 검사)
    "ingest": 9000,    # API Gateway + Lambda
    "moto": 4566,      # S3, SQS, SSM
    "postgres": 5432,  # RDS
}
LOCAL_SECRETS = {
    "webhook-secret": "local-dev-webhook-secret-not-for-production",
    "origin-verify": "local-origin-verify-not-for-production",
    "db-password": "local-db-password",
}
LOCAL_DB = {"dbname": "dashboard", "user": "dashboard", "password": LOCAL_SECRETS["db-password"]}
LOCAL_ACCOUNT_ID = "123456789012"  # moto 기본 계정

SSM_PARAMS = (
    "webhook-secret",
    "github-app-key",
    "github-client-secret",
    "session-secret",
    "db-password",
    "origin-verify",
    "admin-token",
)
# sgd가 랜덤으로 만들어 넣는 값. 나머지(App 키, client secret)는 GitHub에서 받아 넣어야 한다.
GENERATED_SECRETS = ("webhook-secret", "session-secret", "origin-verify", "db-password", "admin-token")
# 이 값들이 생겨야 network/data/app/web을 만들 수 있다 (RDS 비밀번호, CloudFront 헤더)
PREREQ_SECRETS = ("db-password", "origin-verify")
# 비밀값이 생기기 전 1단계 apply 대상 (명세 13-4 순서 1, 2)
PHASE1_MODULES = ("module.cost", "module.secrets", "module.ingest")
LOCAL_ADMIN_TOKEN = "local-admin-token"
PLACEHOLDER = "CHANGE_ME"


def ssm_name(short):
    return f"/{PREFIX}/{short}"


def get_target():
    try:
        value = TARGET_FILE.read_text().strip()
        return value if value in TARGETS else "local"
    except FileNotFoundError:
        return "local"


def set_target(name):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    TARGET_FILE.write_text(name + "\n")
