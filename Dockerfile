FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN pip install --no-cache-dir "mistralai-workflows[mistralai]>=4,<5" "httpx>=0.27"

COPY . .

RUN useradd --uid 1001 --create-home worker && chown -R 1001 /app
USER worker

CMD ["python", "-m", "entrypoints.worker"]
