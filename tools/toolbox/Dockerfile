# sgd 실행 환경: 팀원 PC에는 Docker만 있으면 된다 (Python, Terraform, AWS CLI 설치 불필요)
FROM hashicorp/terraform:1.16.6 AS terraform
FROM docker:cli AS dockercli

FROM python:3.13-slim
COPY --from=terraform /bin/terraform /usr/local/bin/terraform
COPY --from=dockercli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=dockercli /usr/local/libexec/docker/cli-plugins /usr/local/libexec/docker/cli-plugins

RUN pip install --no-cache-dir boto3 pytest "psycopg[binary]" jsonschema pyyaml openapi-spec-validator PyJWT cryptography

ENV PYTHONPATH=/repo/tools \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TF_DATA_DIR=/tfdata \
    TF_IN_AUTOMATION=1 \
    TF_INPUT=0 \
    AWS_DEFAULT_REGION=ap-northeast-2

WORKDIR /repo
ENTRYPOINT ["python", "-m", "sgd"]
