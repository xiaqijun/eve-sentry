FROM node:22-bookworm-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim-bookworm AS server
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /opt/eve-sentry
COPY requirements-server.txt ./
RUN pip install --no-cache-dir -r requirements-server.txt \
    && groupadd --gid 10001 eve-sentry \
    && useradd --uid 10001 --gid eve-sentry --no-create-home eve-sentry \
    && install -d -o eve-sentry -g eve-sentry /var/lib/eve-sentry
COPY app/ ./app/
COPY bot/src/ ./bot/src/
COPY scripts/run_server.py scripts/sync_sde.py ./scripts/
COPY deploy/docker/start-server.sh ./deploy/docker/start-server.sh
USER eve-sentry
CMD ["bash", "deploy/docker/start-server.sh"]

FROM caddy:2-alpine AS web
COPY deploy/docker/Caddyfile /etc/caddy/Caddyfile
COPY --from=frontend /build/dist/ /srv/eve-sentry/
