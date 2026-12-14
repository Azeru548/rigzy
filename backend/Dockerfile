# Rigzy API image — one image, two processes (api, scheduler); see fly.toml.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    PIP_NO_CACHE_DIR=1 \
    DB_PATH=/data/rigzy.db

WORKDIR /app

# Dependencies first so code changes do not rebuild the layer.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY backend ./backend
COPY scripts ./scripts

# Non-root, with the volume owned by the runtime user. /data must be a persistent volume:
# SQLite on an ephemeral root filesystem loses every observed launch on a redeploy.
RUN useradd --create-home --uid 10001 rigzy \
    && mkdir -p /data/backups \
    && chown -R rigzy:rigzy /data /app \
    && chmod +x /app/backend/start.sh
USER rigzy

RUN python -c "import backend.app, backend.jobs.schedule; print('imports ok')"

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"

# Both processes run in this one container: a Fly volume attaches to one Machine only, so the
# API and the scheduler cannot be separate process groups. See backend/start.sh.
CMD ["sh", "/app/backend/start.sh"]
