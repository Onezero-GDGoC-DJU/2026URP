# 임시 api (C가 backend/api를 만들면 compose/local/.env의 API_DOCKERFILE로 교체)
FROM python:3.13-slim
WORKDIR /app
COPY compose/stubs/api/app.py .
ENV PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["python", "app.py"]
