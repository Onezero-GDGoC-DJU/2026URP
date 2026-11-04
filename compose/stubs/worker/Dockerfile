# 임시 worker (B가 backend/worker를 만들면 compose/local/.env의 WORKER_DOCKERFILE로 교체)
FROM python:3.13-slim
RUN pip install --no-cache-dir boto3
WORKDIR /app
COPY compose/stubs/worker/worker.py .
ENV PYTHONUNBUFFERED=1
CMD ["python", "worker.py"]
