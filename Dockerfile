FROM python:3.13-slim

# Debian's chromium + chromium-driver are built as a matched pair, so the
# driver can never drift out of sync with the browser (the old setup pinned
# chromedriver 131 against an unpinned google-chrome-stable).
RUN apt-get update \
    && apt-get install -y --no-install-recommends chromium chromium-driver ca-certificates \
    && rm -rf /var/lib/apt/lists/*

ENV CHROMEDRIVER=/usr/bin/chromedriver \
    CHROME_BIN=/usr/bin/chromium \
    NYT_CROSSWORDS_DAYS=all \
    RUNNING_IN_CONTAINER=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SE_OFFLINE=true

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY crosswords_download.py crosswords_config.py ./

# Don't run the browser as root
RUN useradd --create-home --uid 10001 app && mkdir -p /app/download && chown app /app/download
USER app

ENTRYPOINT ["python3", "crosswords_download.py", "--save_dir", "/app/download"]
