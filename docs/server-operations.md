# 开发与运维

[首次安装](server-deployment.md) · [API](api-reference.md) · [第三方预警接入](alert-api.md) · [CI/CD 与回滚](ci-cd.md)

## 安装实例

| 内容 | Docker Compose | Linux 二进制 |
| --- | --- | --- |
| 配置 | `${XDG_CONFIG_HOME:-$HOME/.config}/eve-sentry/quickstart.env` | `/etc/eve-sentry-binary/` |
| 程序 | Compose 镜像 | `/opt/eve-sentry-binary/` |
| 备份 | 安装配置及数据库、运行数据、证书卷 | `eve_sentry_binary` 数据库、配置、`/var/lib/eve-sentry-binary/`、`/var/lib/eve-sentry-binary-web/` |

Docker 状态和日志，在仓库根目录执行。Docker 套接字需要管理员权限时，在 Docker 命令前加 `sudo`。

```bash
config="${XDG_CONFIG_HOME:-$HOME/.config}/eve-sentry/quickstart.env"
docker compose -p eve-sentry-quickstart --env-file "$config" -f deploy/docker/compose.yaml ps
docker compose -p eve-sentry-quickstart --env-file "$config" -f deploy/docker/compose.yaml logs --tail 50
```

### 变更域名

先将新域名解析到服务器，确认 TCP 80、443 可用并备份原配置。

| 安装方式 | 配置与生效方式 |
| --- | --- |
| Docker Compose | 在 `quickstart.env` 更新 `SENTRY_DOMAIN=sentry.example.com`、`SENTRY_WEB_BIND=0.0.0.0`、`SENTRY_HTTP_PORT=80`、`SENTRY_HTTPS_PORT=443`。从仓库根目录运行 `bash scripts/install-server.sh`。 |
| Linux 二进制 | 在 `/etc/eve-sentry-binary/web.env` 设置 `SENTRY_SITE_ADDRESS=sentry.example.com`、`SENTRY_SITE_BIND=`，运行 `sudo systemctl restart eve-sentry-binary-web`。 |

打开 `https://sentry.example.com/api/readyz` 验证。若失败，恢复原配置，再用表中的命令重新应用。

## 源码部署

准备 Git、curl、Python 3.13（含 venv）、PostgreSQL、Node.js 22.12 或更新的 22.x，以及 Nginx。先启动 PostgreSQL。其他可用的 Node.js 版本见[前端配置](../frontend/package.json)。

```bash
sudo useradd --system --home /opt/eve-sentry --shell /usr/sbin/nologin eve-sentry
sudo install -d -o eve-sentry -g eve-sentry /opt/eve-sentry /var/lib/eve-sentry
sudo install -d -o root -g eve-sentry -m 0750 /etc/eve-sentry
sudo -u eve-sentry git clone https://github.com/xiaqijun/eve-sentry.git /opt/eve-sentry
cd /opt/eve-sentry
sudo -u eve-sentry python3.13 -m venv .venv-server
sudo -u eve-sentry .venv-server/bin/python -m pip install -r requirements-server.txt
sudo -u postgres createuser --pwprompt eve_sentry
sudo -u postgres createdb --owner eve_sentry eve_sentry
sudo install -o root -g eve-sentry -m 0640 deploy/linux/eve-sentry.env.example /etc/eve-sentry/eve-sentry.env
sudo -u eve-sentry .venv-server/bin/python scripts/sync_sde.py --target /var/lib/eve-sentry/sde
```

在 `/etc/eve-sentry/eve-sentry.env` 设置以下各项。完整配置见[环境变量示例](../deploy/linux/eve-sentry.env.example)。

| 配置 | 值 |
| --- | --- |
| `EVE_SENTRY_SERVER_EDITION` | `standalone` 或 `seat` |
| `EVE_SENTRY_SERVER_POSTGRES_DSN` | 上面创建的数据库账号、密码和库名。密码含 URI 保留字符时需编码 |
| `EVE_SENTRY_SERVER_MAP_SDE_PATH` | `sync_sde.py` 输出的版本目录 |
| `EVE_SENTRY_SERVER_AUTH_BOOTSTRAP_ADMIN` | 初始管理员用户名，例如 `admin` |
| `EVE_SENTRY_SERVER_AUTH_BOOTSTRAP_PASSWORD_FILE` | 保留默认路径 `/var/lib/eve-sentry/bootstrap-admin-password` |

首次启动前，在仓库根目录为管理员生成密码文件。

```bash
sudo -u eve-sentry sh -c 'umask 077; set -C; .venv-server/bin/python -c "import secrets; print(secrets.token_hex(24))" > /var/lib/eve-sentry/bootstrap-admin-password'
sudo install -m 0644 deploy/linux/eve-sentry.service /etc/systemd/system/eve-sentry.service
sudo systemctl daemon-reload
sudo systemctl enable --now eve-sentry
curl --fail --retry 30 --retry-connrefused --retry-delay 2 --max-time 5 http://127.0.0.1:8765/api/readyz
sudo journalctl -u eve-sentry -n 50
```

在 `frontend/` 执行 `npm ci`、`npm test` 和 `npm run build`。把 `dist/` 部署到站点静态目录。在 [Nginx 模板](../deploy/linux/eve-sentry.nginx.conf) 中换成自己的域名、证书路径和静态目录，再启用反代。访问日志与代理日志可用 `X-Request-ID` 关联。

在私密终端运行 `sudo cat /var/lib/eve-sentry/bootstrap-admin-password` 读取初始密码，使用上面设置的用户名登录 Web 管理台。

### 升级和迁移

- **Docker 更新**。备份安装配置和命名卷，更新源码后重跑安装脚本。
- **二进制安装**。脚本仅重装相同版本。不同版本会在修改安装目录前停止。
- **迁移备份**。保留 PostgreSQL、运行目录及服务端配置。与 `EVE_SENTRY_SERVER_CONFIG` 指定文件同目录的 `*.device-keys.key`、`*.seat-token.key`、`*.bot-plugins.key` 和 `*.esi-gateway.json` 一并恢复。独立版复制设备密钥需要原 `*.device-keys.key`。
- 组织联系人声望由服务端使用 EVE OAuth2 读取。配置见[环境变量示例](../deploy/linux/eve-sentry.env.example)，首次授权执行 `sudo -u eve-sentry .venv-server/bin/python scripts/run_server.py --esi-login-only`。
- 生产部署和回滚使用[受保护的 CI/CD 工作流](ci-cd.md)。旧 Redis ACL 故障使用 [Repair QQ Redis account](../.github/workflows/repair-qq-redis.yml) 从 `main` 运行，并检查重启后 `/api/readyz` 和机器人状态。

## ESI 网关

| 配置 | 位置 |
| --- | --- |
| 地址与令牌 | 「设置 → ESI 网关观测」。「测试连接」验证当前连接，「测试并保存」应用新配置。 |
| 允许地址 | 部署侧 `EVE_SENTRY_SERVER_ESI_GATEWAY_ALLOWED_URLS`，多个地址以逗号分隔 |
| 传输模式 | 部署侧 `EVE_SENTRY_ESI_TRANSPORT=legacy\|direct\|relay` |
| 网关监听与来源 | [Gateway 运维](../esi-gateway/docs/operations.md) |

Relay 需要私网地址和受认证、加密的网络链路。Sentry 校验官方 ESI TLS，Relay 转发隧道。直连须显式配置。人员、军团和联盟缓存的刷新策略见[人员档案](personnel-cache-plan.md)。

### 受保护的 ESI 转发切换

确认服务端和 Gateway 均已部署对应版本、档案和刷新队列正常，且网页保存的地址与部署目标一致。从 `main` 运行 [ESI Transport Rollout](../.github/workflows/configure-esi-transport.yml)。

```bash
gh workflow run configure-esi-transport.yml --ref main -f mode=relay
```

切换顺序为 Gateway `dual` → Sentry `relay` → Gateway `relay`。工作流验证 Jita 查询和 TLS，保存原配置，就绪失败时恢复。回滚时用 `mode=legacy`，顺序为 Gateway `dual` → Sentry `legacy` → Gateway `legacy`。

网关健康检查使用 `production` 环境 Secret `EVE_SENTRY_ESI_GATEWAY_HEALTH_URL`。临时路由的启用与恢复使用同一份 `EVE_SENTRY_ESI_RECOVERY_TOPOLOGY_JSON`，包含 `source_ip`、`gateway_ip`、`rescue_peer`、`rescue_interface`、`baseline_source` 和 `server_health_url`。

验收查看真实名单、主节点切换、重连和 QQ 投递。人员档案的组织分类应先以影子模式比对，再启用。保留原缓存和数据用于回滚。

## 开发与接口

[单体仓库开发流程](monorepo-development.md) · [Web UI 规范](frontend-ui.md) · [API 参考](api-reference.md) · [预警接入示例](alert-api.md)

```bash
cd frontend
npm ci
npm run dev
```

前端开发地址为 `http://127.0.0.1:5173`。星图和工作台从 `/api/v1/bootstrap` 初始化，再接收 `/api/v1/events`。工作台正常时每 60 秒校对，断流时每 15 秒轮询。部署时为 SSE 关闭代理缓冲和缓存，前端路由回退到 `index.html`。

[客户端开发与发布](../client/docs/README.md) · [机器人开发](../bot/docs/README.md) · [ESI 网关开发](../esi-gateway/docs/README.md) · [下载站](download-site.md)

## 检查接口

```bash
curl --fail http://127.0.0.1:8765/api/livez
curl --fail http://127.0.0.1:8765/api/readyz
curl --fail http://127.0.0.1:8765/api/health
```

登录、设备心跳及实时流验证见[认证](authentication.md)和[预警消息 API](alert-api.md)。

## 角色分析中文索引

每次 Deploy Server 打包时，GitHub Actions 从 CCP 官方 Tranquility JSONL 包生成
`app/combat_analysis/data/combat-sde.sqlite3`。打包前检查构建号、舰船类别、舰船和星系中文名。
下载或校验失败会阻止发布。归档的 SHA-256 覆盖索引，生产部署以服务用户再次离线校验，
通过后才重启并检查 `/api/readyz`。校验或本机就绪检查失败时，原有部署脚本会连同
`app/` 恢复上一版索引。可在打包及部署日志中核对 `Verified Chinese combat SDE build`。

需要更新时，从 `main` 手动运行 Deploy Server，或随下一次服务端发布更新。
systemd 默认从 `/opt/eve-sentry/app/combat_analysis/data/combat-sde.sqlite3` 读取。
设置 `EVE_SENTRY_SERVER_COMBAT_SDE_INDEX` 可指定自管索引，此时自行维护该文件。
星图使用的 YAML 数据与战报索引独立。开发环境可在仓库根目录执行以下命令。

```sh
python -m scripts.sync_combat_sde data/combat-sde.sqlite3
python -m scripts.sync_combat_sde data/combat-sde.sqlite3 --check-only
```
