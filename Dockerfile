FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*

# RDS CA bundle, baked in so the connection actually verifies the server cert
# rather than just encrypting. Refresh by rebuilding when AWS rotates it.
RUN curl -fsSL https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem \
      -o /etc/ssl/certs/rds-global-bundle.pem \
 && chmod 0444 /etc/ssl/certs/rds-global-bundle.pem

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# Non-root. /var/run/unfreeze-bot holds the heartbeat file.
RUN useradd --system --create-home --uid 10001 botuser \
 && mkdir -p /var/run/unfreeze-bot \
 && chown botuser:botuser /var/run/unfreeze-bot
USER botuser

ENV HEARTBEAT_PATH=/var/run/unfreeze-bot/heartbeat \
    HEARTBEAT_MAX_AGE=90 \
    DB_SSL_CA=/etc/ssl/certs/rds-global-bundle.pem

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD ["python", "-m", "app.healthcheck"]

# No EXPOSE: long polling is outbound-only, the container listens on nothing.
CMD ["python", "-m", "app"]
