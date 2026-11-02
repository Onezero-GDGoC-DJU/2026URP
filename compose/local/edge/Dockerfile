FROM python:3.13-slim
WORKDIR /app
RUN pip install --no-cache-dir boto3
COPY edge.py .
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["python", "edge.py"]
