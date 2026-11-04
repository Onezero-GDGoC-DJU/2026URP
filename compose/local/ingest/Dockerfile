# 빌드 컨텍스트: 저장소 루트 (compose/local/compose.yml 참고)
FROM python:3.13-slim

# Lambda 런타임에 내장된 boto3 역할
RUN pip install --no-cache-dir boto3

WORKDIR /app
COPY lambda/ingest/src/ /app/lambda/src/
COPY lambda/ingest/tools/ /app/lambda/tools/
COPY compose/local/ingest/init_aws.py compose/local/ingest/server.py compose/local/ingest/peek.py ./

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8080
CMD ["sh", "-c", "python init_aws.py && python server.py"]
