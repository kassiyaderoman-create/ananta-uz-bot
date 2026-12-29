FROM python:3.13-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DB_PATH=/data/news.db \
    ANANTA_WORKER_ENABLED=0 \
    ANANTA_MIRROR_TO_SITE=1

COPY requirements-cloud.txt .
RUN pip install --no-cache-dir -r requirements-cloud.txt
COPY bot.py editor.py sources.py storage.py studio.py cloud.py settings.json ./

EXPOSE 8080
CMD ["python", "cloud.py"]
