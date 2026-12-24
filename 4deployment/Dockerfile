FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Dependencies first so this layer is cached between deploys
COPY requirements.txt .
RUN pip install -r requirements.txt

RUN useradd --create-home --uid 10001 appuser

# Only the bot source is copied (see .dockerignore)
COPY --chown=appuser:appuser bot/ ./bot/
USER appuser

# ASSUMPTION: the entry point is bot/main.py. Change if yours differs.
CMD ["python", "-m", "bot.main"]
