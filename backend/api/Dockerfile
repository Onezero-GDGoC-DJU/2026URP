# 빌드 컨텍스트: 저장소 루트 (docs/contracts/runtime.md)
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY backend/api/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/api/ /app/backend/api/
USER 65532:65532
EXPOSE 8080
# SIGTERM → uvicorn이 진행 중 요청을 마치고 종료 (30초 안)
CMD ["uvicorn", "backend.api.app:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log", "--timeout-graceful-shutdown", "20"]
