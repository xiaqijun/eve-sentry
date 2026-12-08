# Operations runbook

## 快速接入

在网关主机按[网关快装](../README.md#快速部署)选择 Docker Compose 或 Python。两种方式均启动 Relay，并在 `esi-gateway/gateway.env` 保存服务令牌。使用脚本输出的私网地址，并允许 Sentry 连接时使用的来源地址。

### 配置 Sentry

将网关地址和令牌填入 **Sentry 服务端**的启动环境。以下以私网 `10.0.0.10` 为例。

```dotenv
EVE_SENTRY_SERVER_ENABLE_ESI=1
EVE_SENTRY_ESI_TRANSPORT=relay
EVE_SENTRY_SERVER_ESI_GATEWAY_URL=http://10.0.0.10:8787
EVE_SENTRY_SERVER_ESI_GATEWAY_TOKEN=REPLACE_WITH_GATEWAY_TOKEN
```

启动配置中的地址会自动进入允许列表。需要在网页切换到其他地址时，启动前用 `EVE_SENTRY_SERVER_ESI_GATEWAY_ALLOWED_URLS` 追加允许的地址，多个地址用逗号分隔。

- **Linux 二进制**。写入 `/etc/eve-sentry-binary/server.env`，重启 `eve-sentry-binary`。
- **源码 systemd**。写入 `/etc/eve-sentry/eve-sentry.env`，重启 `eve-sentry`。
- **Docker 快装**。将上方配置保存为快装配置目录下权限为 `0600` 的 `relay.env`，从仓库根目录执行下列命令。

```bash
config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/eve-sentry"
env SENTRY_RELAY_ENV_FILE="$config_dir/relay.env" \
  docker compose -p eve-sentry-quickstart --env-file "$config_dir/quickstart.env" \
  -f deploy/docker/compose.yaml -f - up -d --wait --wait-timeout 600 server <<'YAML'
services:
  server:
    env_file:
      - ${SENTRY_RELAY_ENV_FILE:?Set the absolute path to relay.env}
YAML
```

若 Docker 需要 sudo，在 `env` 前加 `sudo`。之后重建服务端容器时沿用这份 Compose 配置。

重启后打开「设置 → ESI 网关观测」，用「测试连接」确认链路。更改地址或令牌后用「测试并保存」。

重复执行网关快装会保留令牌。停止网关容器时，从仓库根目录运行 `docker compose -f esi-gateway/deploy/docker/compose.yaml down`。Python 方式按 Ctrl+C 停止。

## Prerequisites

For the systemd installation, provide:

- Python 3.10 or newer and a virtual environment at
  `/opt/eve-sentry-esi-gateway/.venv`;
- PostgreSQL and Redis reachable when the optional legacy/dual ID cache is configured;
- the service environment file at
  `/etc/eve-sentry-esi/gateway.env`;
- the `eve-sentry-esi-gateway` systemd unit and a service account;
- outbound HTTPS access to `esi.evetech.net`.

Install storage drivers when using the optional ID cache:

```bash
/opt/eve-sentry-esi-gateway/.venv/bin/pip install '.[storage]'
```

When PostgreSQL storage is configured, the gateway creates its table during startup. Operators can inspect
or pre-apply the equivalent migration in
[`deploy/postgres/001_esi_id_cache.sql`](../deploy/postgres/001_esi_id_cache.sql).

## Recommended 4C4G configuration

Start with the checked-in example and set real secrets locally:

```ini
EVE_SENTRY_ESI_GATEWAY_REFRESH_INTERVAL=5
EVE_SENTRY_ESI_GATEWAY_REFRESH_BATCH_SIZE=1000
EVE_SENTRY_ESI_GATEWAY_ID_CACHE_TTL=2592000
EVE_SENTRY_ESI_GATEWAY_CHARACTER_CACHE_TTL=172800
EVE_SENTRY_ESI_GATEWAY_AFFILIATION_CACHE_TTL=3600
EVE_SENTRY_ESI_GATEWAY_CORPORATION_CACHE_TTL=604800
EVE_SENTRY_ESI_GATEWAY_ALLIANCE_CACHE_TTL=604800
EVE_SENTRY_ESI_GATEWAY_SYSTEM_CACHE_TTL=2592000
EVE_SENTRY_ESI_GATEWAY_CACHE_RETRY_BASE=5
EVE_SENTRY_ESI_GATEWAY_CACHE_RETRY_MAX=300
```

`EVE_SENTRY_ESI_GATEWAY_RATE` is a single gateway-wide upstream limiter shared
by foreground requests and background refreshes. The current default is
2 requests/second; reduce it to `1` or lower if the host's traffic budget
requires more headroom. Separate foreground/background limiters are not
currently implemented in this gateway.

## Startup and health verification

Run locally or under systemd with:

```bash
/opt/eve-sentry-esi-gateway/.venv/bin/python \
  /opt/eve-sentry-esi-gateway/current/scripts/esi_gateway.py
```

Verify the service and health endpoint:

```bash
systemctl status eve-sentry-esi-gateway --no-pager
curl --fail http://10.0.0.10:8787/health
journalctl -u eve-sentry-esi-gateway -n 100 --no-pager
```

Replace the URL with the configured private listening address and port. The health endpoint is unauthenticated and should stay on the private network.

## CI/CD and rollback

### Personnel freshness recovery

A healthy HTTP response is not sufficient to verify personnel classification.
After deploying a freshness fix through the protected workflow, use an authorized
affiliation lookup for a currently observed character and verify that
`freshness[character_id].fetched_at` is positive. Repeat the same lookup: a cache
hit must retain the original timestamp, not the second request time. Verify this
even when the optional PostgreSQL/Redis ID cache is disabled. Also verify that
affiliation `expires_at - fetched_at` is 3600 seconds and that an expired
response can be refreshed. A positive but hours-old timestamp is not enough.

Deploy the gateway TTL fix before the server scheduling fix using their protected
workflows. Set `EVE_SENTRY_ESI_GATEWAY_AFFILIATION_CACHE_TTL=3600`; other legacy
values are normalized with a startup warning, including when ID caching is disabled.
Keep server personnel profiles whose affiliation timestamp is zero or over an hour old.
The server repairs distant deadlines at every activity tier, even existing same-priority
jobs, without stealing leases or canceling failure backoff. All expired affiliations
remain eligible for the continuously running priority queues; activity changes order,
not cache validity. Successful jobs schedule their next expiry without a new sighting.
If a still-old gateway
response arrives during rollout, retry is scheduled after 60 seconds, not tomorrow.
Normal active-priority refresh should replace the unknown/old timestamp, reclassify valid
current observations and emit `alert.updated` when the roster changes. Confirm
the resulting bot delivery separately; cleared observations must not return.
Do not clear the personnel database, stamp old profiles with the current time,
or disable the untrusted-affiliation guard. Visual presence/clear must not wait
for personnel refresh. A rollback to missing metadata or day-long affiliation
caching can make confirmation unavailable again; `/health` alone will not reveal it.

### Protected release process

The workflow in [`.github/workflows/deploy-esi-gateway.yml`](../../.github/workflows/deploy-esi-gateway.yml)
validates Python 3.10–3.13, dependency consistency, Ruff, byte-code
compilation, tests, Bash syntax, and ShellCheck. A push to `main` that matches
the workflow's path filters, or a manual run on `main`, can build the deployment
artifact and deploy to the protected `production` environment.

Deployment creates a deterministic archive, verifies its SHA-256 checksum,
uploads it over SSH, installs an immutable release, switches the `current`
symlink atomically, restarts systemd, and checks `/health`. A failed restart or
health check restores the previous release. Production deployment,
verification, and operator-triggered rollback must use the protected workflow
and the documented operating procedures.

Never commit the service environment file, PostgreSQL password, Redis password,
SSH keys, bearer tokens, or generated archives. Use GitHub environment secrets
and the host-local environment file instead.
