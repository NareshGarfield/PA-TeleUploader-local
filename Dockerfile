FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates build-essential \
    && pip install --no-cache-dir -r requirements.txt \
    && apt-get purge -y --auto-remove build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY bot.py config.py downloader.py utils.py ./

RUN useradd --create-home --uid 10001 bot \
    && mkdir -p /data/downloads \
    && chown -R bot:bot /data /app

USER bot
ENV DOWNLOAD_DIR=/data/downloads

CMD ["python", "bot.py"]
