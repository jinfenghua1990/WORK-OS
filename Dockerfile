# Cloud Run source deployments look for a Dockerfile at the source root.
# Keep this aligned with docker/Dockerfile used by local Docker Compose.
# Stage 1: Build React frontend
FROM node:22-alpine AS frontend-builder
RUN apk add --no-cache python3
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 1b: Official Tailscale userspace binaries for private tailnet DB bridging on Cloud Run
FROM docker.io/tailscale/tailscale:stable AS tailscale-bin

# Stage 2: Production runtime (Python 3.12 + FastAPI + static dist)
FROM python:3.12-slim AS runtime
WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_HOST=0.0.0.0 \
    APP_PORT=8086

COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r ./backend/requirements.txt
# LemonAuth helper (bundled with the runtime) exchanges the API Key via curl.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=tailscale-bin /usr/local/bin/tailscaled /usr/local/bin/tailscaled
COPY --from=tailscale-bin /usr/local/bin/tailscale /usr/local/bin/tailscale

RUN addgroup --system appuser && adduser --system --ingroup appuser --home /home/appuser appuser

COPY backend/app/ ./backend/app/
COPY vendor/lemonclaw/launcher/ ./vendor/lemonclaw/launcher/
# Pre-bake the verified Linux LemonClaw runtime: Cloud Run (Tokyo) cannot reach the runtime download host.
COPY vendor/lemonclaw/runtime/lemonclaw-runtime-20261218.1-linux-x64.tar.gz /tmp/lemonclaw-runtime.tar.gz
RUN mkdir -p /opt/lemonclaw/runtimes/20261218.1/linux-x64 \
    && tar -xzf /tmp/lemonclaw-runtime.tar.gz --strip-components=1 -C /opt/lemonclaw/runtimes/20261218.1/linux-x64 \
    && rm -f /tmp/lemonclaw-runtime.tar.gz
# Pin LemonCloud finance API DNS (overseas GeoDNS node rejects cloud TLS handshakes).
COPY vendor/lemonclaw/runtime-pin/sitecustomize.py /opt/lemonclaw/runtimes/20261218.1/linux-x64/app/sitecustomize.py
RUN chown -R appuser:appuser /opt/lemonclaw
ENV HOME=/home/appuser LEMONCLAW_CLI_HOME=/opt/lemonclaw LEMONCLAW_NO_AUTO_UPDATE=1 LEMONCLAW_NO_SKILL_UPDATE_CHECK=1
COPY --from=frontend-builder /build/frontend/dist ./frontend/dist

USER appuser
# Validate the pinned runtime offline before accepting any account traffic.
RUN test -w "$HOME" && python /app/vendor/lemonclaw/launcher/lemonclaw_launcher.py runtime install && test -s /opt/lemonclaw/current.json

EXPOSE 8086

WORKDIR /app/backend
CMD ["python", "-m", "app.ops.cloudrun_tailnet"]
