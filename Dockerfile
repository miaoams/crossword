FROM python:3.13-slim

# Debian's chromium + chromium-driver are built as a matched pair, so the
# driver can never drift out of sync with the browser.
RUN apt-get update \
    && apt-get install -y --no-install-recommends chromium chromium-driver ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# uv, pinned to a specific release
COPY --from=ghcr.io/astral-sh/uv:0.12.0 /uv /usr/local/bin/uv

ENV CHROMEDRIVER=/usr/bin/chromedriver \
    CHROME_BIN=/usr/bin/chromium \
    NYT_CROSSWORDS_DAYS=all \
    RUNNING_IN_CONTAINER=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SE_OFFLINE=true \
    UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Install locked dependencies first so code changes don't bust this layer
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-cache

COPY crosswords_download.py crosswords_config.py ./

# Don't run the browser as root
RUN useradd --create-home --uid 10001 app && mkdir -p /app/download && chown app /app/download
USER app

ENTRYPOINT ["python", "crosswords_download.py", "--save_dir", "/app/download"]
