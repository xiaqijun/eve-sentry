# 服务端部署

## Docker Compose 快装

先下载或克隆本仓库，再从仓库根目录执行。使用 systemd 的 Debian 或 Ubuntu 主机可以由脚本安装 Docker Engine、Compose 和 Buildx。脚本使用 Docker 官方 APT 软件源，并按需安装 curl 和 util-linux。[Docker 官方安装文档](https://docs.docker.com/engine/install/)

安装系统软件包需 sudo 或 root 权限。已有 Docker 和 Compose 的 Linux 主机可直接运行。当前用户没有本机 Docker 套接字权限时，脚本会通过 sudo 调用本机 Docker，安装配置仍保存在当前用户目录。

```bash
# 公网部署：域名已解析到本机，TCP 80 和 443 已开放且未被占用
bash scripts/install-server.sh --domain sentry.example.com

# 本机试用：使用 http://127.0.0.1:8080
bash scripts/install-server.sh
```

脚本启动 PostgreSQL、情报服务和 Caddy 管理台，初始化数据库及 EVE 星图，并检查反代后的 `/api/readyz`。首次安装会构建镜像和下载 SDE，需要访问镜像仓库、软件包源和 EVE 官方数据源。有域名时，Caddy 申请并续签 TLS 证书。

管理员为 `admin`。运行 `bash scripts/install-server.sh --password` 查看初始密码。重复执行安装命令会使用现有配置和数据。初始密码在后台修改后，以修改后的密码为准。

安装配置位于 `${XDG_CONFIG_HOME:-$HOME/.config}/eve-sentry/quickstart.env`，首次创建时权限为 `0600`。数据库、运行数据和证书存放在 Docker 命名卷中，迁移时一起备份。查看容器状态和日志。需要 sudo 访问 Docker 时，可以在命令前加上 sudo。

```bash
config="${XDG_CONFIG_HOME:-$HOME/.config}/eve-sentry/quickstart.env"
docker compose --env-file "$config" -f deploy/docker/compose.yaml ps
docker compose --env-file "$config" -f deploy/docker/compose.yaml logs --tail 50
```

更换访问域名时，在 `quickstart.env` 更新 `SENTRY_DOMAIN`，同时将 `SENTRY_WEB_BIND`、`SENTRY_HTTP_PORT`、`SENTRY_HTTPS_PORT` 分别设为 `0.0.0.0`、`80`、`443`，然后重新运行脚本。QQ、飞书、SeAT 和 ESI Gateway 可在管理台按需接入。QQ 所需的专用 Redis 与数据库配置见[上线顺序](#上线顺序)。

## Linux 二进制快装

适用于运行 systemd 的 Debian 12+ 或 Ubuntu 22.04+。从[服务器发行包](https://github.com/xiaqijun/eve-sentry/releases?q=server-v)下载 amd64 或 arm64 压缩包及其 `.sha256` 文件。目标机无需安装 Docker、Python 或 Node.js。安装脚本会按需从系统软件源安装 PostgreSQL、curl 和 CA 证书。

```bash
sha256sum -c eve-sentry-server-linux-amd64.tar.gz.sha256
tar -xzf eve-sentry-server-linux-amd64.tar.gz
sudo bash eve-sentry-server/install.sh --domain sentry.example.com
```

省略 `--domain` 时，管理台只监听 `http://127.0.0.1:8080`。公网部署需先配置 DNS，并确保 TCP 80 和 443 可用。安装支持重复运行同一发行包，已有管理员和数据库会继续使用。

- 读取初始密码：`sudo bash /opt/eve-sentry-binary/install.sh --password`
- 查看日志：`sudo journalctl -u eve-sentry-binary -u eve-sentry-binary-web -f`
- 应用和管理台位于 `/opt/eve-sentry-binary`，配置位于 `/etc/eve-sentry-binary`，运行数据与证书分别位于 `/var/lib/eve-sentry-binary`、`/var/lib/eve-sentry-binary-web`。PostgreSQL 数据库为 `eve_sentry_binary`。

[Server Quickstart 工作流](../.github/workflows/server-quickstart.yml)生成两种架构的二进制包，并在 Linux 上运行安装、重复安装和管理员登录检查。通过检查的 `server-vX.Y.Z` 标签会发布独立的服务器发行包。手动运行工作流可获取构建产物。

## 2026-10-09 当前生产基线

截至 2026-10-09，受保护工作流已部署包含 `512ee7e` 的服务端并完成健康检查；本地后续的
`3e5bd0d`（删除退役 zKillboard 解析器）和 `548cc80`（文档整理）尚未随生产部署。
生产状态仍以最新 Deploy Server 工作流和 `/api/readyz` 为准。

## 2026-10-04 历史生产记录

根目录 `Deploy Server` 工作流已将提交 `ee44af37b7623f7244b4a865cae3d1a74f84871d` 部署至 114；生产 `eve-sentry` 为 active，`/api/readyz` 返回 `ok=true`。Seat 合同已收敛为按认证客户端在线时长计费、按星系主节点发放监控奖励，旧事件/投递/ACK/授权释放/退款接口已移除。

星图监控范围配置见[监控区域](monitoring-regions.md)。运行时配置保存在
地图配置旁的 `.monitoring.json`，部署不能覆盖，备份时须一并保留；完整功能需要配套新客户端。

受保护的 PostgreSQL 集成任务会在测试前初始化数据库，并在连接池每个连接上固定请求的
`search_path`，确保隔离 schema 与运行时连接行为一致。

## 受保护的 ESI 转发切换

网络默认 legacy，不随档案开关改变。确认 114 PostgreSQL 档案、组织资料及刷新队列可用后，使用 main 分支、production 保护的工作流：

```powershell
gh workflow run configure-esi-transport.yml --ref main -f mode=relay
```

工作流核对 114/47 均已部署当前提交，依次执行 47 dual → 114 relay → 47 relay-only。
114 切换前通过新路线正常查询一次 Jita，验证 CONNECT 鉴权及官方 TLS；不绕过缓存、不自动重试或换出口。
每台机器修改配置前保存原文件及权限，重启/就绪检查失败恢复原配置；中途失败保留兼容的 47 dual 状态。
切换短暂重启服务，SSE 自动重连。回滚运行同一工作流 `-f mode=legacy`，顺序为 47 dual → 114 legacy → 47 legacy。

固定生产文件为 `/etc/eve-sentry/eve-sentry.env`、`/etc/eve-sentry-esi/gateway.env`；仅写 transport mode，
不更换 SSH/SSO/Gateway 凭据。部署布局若偏离仓库默认值，先调整受保护脚本及验证，不临时改成公网监听。
服务器预检使用切换后会生效的网关配置。网页设置的目标与工作流指定的网关不同时，
先在部署配置中对齐切换目标，再运行工作流。

旧 ZeroTier 网不可达且备用路由使 ESI Gateway 拒绝来源时，可在同一受保护工作流
运行 `-f mode=prefer-old-source`。此操作仅让本机发往 Gateway TCP 8787 的连接
从已有的 `10.233.53.204` 发起，仍使用加密的备用链路。仅在备用路由符合预期时
添加规则，真实 ESI 查询失败则移除规则。规则不跨主机重启；旧网验证恢复后运行
`-f mode=restore-route` 移除临时规则，再验证 ESI 后停用备用网。
114 已有长期档案继续使用，缺失记录正常入队补齐；47 临时成功缓存不冒充持久档案，不导入缺失期限的数据并标为新鲜。
关闭 47 缓存/队列后仍保留原存储用于回滚，不执行删除。

ESI status `config.transport` 提供进程内请求/尝试/失败数和最近 5 分钟时延分位；47 `/health.relay` 仅统计隧道连接，
不解密私有 HTTP。单主状态行为见[星系当前状态](system-current-state.md)。组织模式在 Web 管理界面单独设置：
先档案 on，再 organization_mode=shadow 比较，确认授权/关系来源完整后 on。
必须检查真实截图、双节点切换、服务重启和 QQ 实际投递；readiness 成功不等于端到端业务验收。

人员缓存实现和验收见[全量人员档案与分级刷新](personnel-cache-plan.md)。

### 2026-09-13 历史发布记录

2026-09-13 已发布，生产开关分开验收：人员档案支持独立组织关系开关，
不使用个人声望例外；相同目标的己方军团联系人设置优先于己方联盟设置。
`shadow/on` 初始化时增量创建 `personnel_relation_snapshots` 和 `personnel_relation_entries`，
不删除旧表。`organization_mode` 默认 off：已启用档案 `on` 的实例不会自动切换分类规则。
发布时须先通过受保护工作流更新机器人和前端的 `esi_organization_pending` 兼容处理，
再更新服务端；档案 on + 组织 shadow 比较后，受控切换组织 on 验收。
组织 shadow 计数仅比较声望符号，不改变旧分类/预警，不等于去重人数或完整分类器误差率。
组织 off 只恢复旧分类；档案 off 恢复旧解析链路，两者均保留新增表，不需要手工删除数据。
当时服务端与 Gateway 已部署 `bb5790f`，客户端为 1.0.72，114/47 已切换 relay；
档案 on、组织关系分类仍 off。部署证据、检查范围及未完成的真实业务验收见[发布台账](release-1.0.72.md#2026-09-13-实际发布结果)。

### 人员档案灰度发布

管理员可在 **系统管理 → ESI 网关观测 → 全量人员档案** 保存五项配置：

| 配置 | 默认值 | 生效方式 |
| --- | --- | --- |
| 人员档案模式 | off | 保存后安全在线切换，无需手动重启 |
| 组织关系分类 | off | off/shadow/on；档案 on 时执行，保存后在线生效 |
| 闲时资料刷新 | 开启 | 当前实例下个调度周期采用；在途任务自然完成 |
| 历史回填 | 开启 | 当前实例下个调度周期采用；暂停保留进度 |
| 后台并发上限 | 4 | 1～4；按负载自适应，不改变两个实时槽 |

网页保存到 PostgreSQL `auth_settings` 的 `personnel_settings`，与审计记录同事务提交。
保存的配置优先于环境默认值；只有尚未保存时才使用 `EVE_SENTRY_PERSONNEL_CACHE`（默认 `off`）。
页面分别显示“当前运行”和“已保存”，保存模式不重启服务或中断 SSE。初始化资源成功、配置与
审计事务提交后才切换当前实例；重新读取页面可核对两者一致，不一致时可“重试应用”。
默认 off 不创建人员档案表或启动档案线程；配置仍可管理。

本轮增量迁移还增加 `personnel_profiles.affiliation_expires_at`，不回填虚构获取时间；旧版服务端回滚
可以忽略该可空字段。联系人在进程启动/授权上下文切换后先重新验证权限，再用于确认友军。

### 从 Web 管理台配置 ESI 网关

在「系统管理 → ESI 网关观测 → ESI 网关接入」查看当前地址和令牌状态，
可测试当前连接，或编辑地址和令牌后选择「测试并保存」。Relay 模式会验证网关鉴权及官方
ESI TLS，旧 JSON 网关模式验证一次受鉴权的公共星系查询。验证通过后新请求即时使用新配置，
在途请求自然完成，共用限流和业务缓存继续工作。

首次部署沿用服务端启动参数中的网关地址和令牌。额外允许的地址可由部署侧通过
`EVE_SENTRY_SERVER_ESI_GATEWAY_ALLOWED_URLS` 设置，多个入口用逗号分隔。
保存的覆盖配置保存在 `--config` 同目录的 `*.esi-gateway.json` 私有设置文件中，
Linux 权限为 0600，随服务状态备份。重启后使用已保存且仍在允许列表内的配置。
传输模式和网关本身的监听、来源白名单与令牌仍由部署配置管理。

### ESI 固定目标转发（已生产切换，继续业务验收）

Gateway `EVE_SENTRY_ESI_GATEWAY_TRANSPORT_MODE` 默认 legacy；dual 同端口兼容旧 JSON 查询与
固定目标 CONNECT；relay 禁用旧 JSON 查询及 ID 缓存后台线程，不删除历史缓存数据。
必须绑定明确的私有 IP（禁止 0.0.0.0）并设置准确来源白名单；114 和 47 之间的链路须受认证并加密
（生产使用已有 ZeroTier）。CONNECT 使用 Gateway 凭据；114 验证 ESI 官方 TLS 证书和主机名，
47 不持有 ESI 登录/刷新令牌，不解密 ESI 请求。

114 `EVE_SENTRY_ESI_TRANSPORT=legacy|direct|relay` 默认 legacy；relay 使用已有 gateway URL/token，
地址必须是私有 IP 的 `http://IP:port`；HTTP 只在受保护内网承载 CONNECT，业务仍是端到端 HTTPS。
direct 是显式应急直连，不按错误自动回退。新路线仅承载公共 ESI，共用 6 连接/2 请求每秒预算；
420/429 共享至少 300 秒退避且尊重更长 Retry-After。

切换顺序：受保护 Gateway 部署 dual → 验证 114 档案和队列 → 受保护服务端部署 relay 配置并灰度
→ 确認旧 JSON 路由已无消费者 → 受保护 Gateway 部署 relay。禁止提前清除 47 缓存；现有已确认
历史资料按原回填能力迁移，成功快照年龄不能重置。回滚先恢复 Gateway dual，再恢复 114 legacy。
本轮单主方案代码已发布，增量当前状态表已建立，受保护转发切换已完成；
组织模式启用和真实截图/QQ 的端到端时效仍需独立验收，不能以服务健康替代。

### 人员档案模式与验收

模式含义：

| 值 | 行为 |
| --- | --- |
| off | 原解析链路；不创建人员表、不启动档案线程；回滚选项 |
| shadow | PostgreSQL 档案写入、后台刷新和回填；消费者仍使用原解析器 |
| on | OCR 缓存优先读取档案、冷 miss 同步 ESI、过期档案异步刷新、有效观察重分类、敌对事件更新 |

`shadow/on` 要求 PostgreSQL 和启用 ESI，否则启动报错，不能静默宣称启用成功。
启动或首次在线启用时幂等创建新增人员表及索引，不删除或改写旧上报历史；使用独立 1～8 连接池，
保留 DSN 的 search_path 等选项，连接等待 2 秒、SQL 超时 5 秒、锁等待 2 秒。
归档数据库暂时失败时保留内存成功资料并重试，观测状态显示 degraded；冷 miss 会同步尝试一次 ESI，
但不阻塞视觉状态提交；同步失败才进入后台重试队列。

发布顺序：受保护工作流发布 Gateway（两种缓存模式归属 TTL 统一官方 3600 秒）→ 更新机器人空名单敌对事件支持
→ 服务端 `shadow` 验证 → 同一受控服务实例 `on` 灰度。当前开关是服务实例级，不提供逐节点开关。
检查管理员 Gateway 页的档案量、积压、失败/迟到计数；实测缓存命中、首次识别、敌我改判、清空和
重连重放的端到端延迟。未经这些生产验收，不把本地测试称为上线完成。

空闲调度器自动按 100 条分页导入旧缓存中已确认姓名和持久上报中的可信人员资料，进度保存在
`personnel_backfill_progress`。只导入身份及真实出现时间，不伪造归属获取时间；旧缓存已清除的数据
只能从可信历史恢复。也可在受控运维环境使用 `python -m scripts.backfill_personnel --help`，
通过 `--dsn-env EVE_SENTRY_POSTGRES_DSN` 指定保存 DSN 的环境变量名，并用 `--max-batches` 限量。
命令行和日志不要放生产密码。模式回滚时在后台保存 `off` 即可，无需重启；有持久配置时仅修改环境变量
不会覆盖它。保留档案表、任务和回填进度，禁止删表回滚。

“闲时资料刷新”只暂停非实时公共资料刷新，不停止当前人员解析、归属刷新或联系人校验；历史
回填另有独立开关。关闭档案模式时这些调度设置仅保存，不运行。开启档案模式前仍需要 PostgreSQL
和 ESI。当前采用单个服务实例部署，调度热应用只作用于接收保存请求的实例，不承诺多实例广播。
多实例部署必须先设计配置分发；不要将此接口接入未提供分发能力的随机负载均衡管理入口。

shadow/on 切换复用连接池和热缓存；off 立即停止给旧运行时分配后续工作，已有请求完成后回收
线程和连接池。最多容纳两个收尾资源组，频繁开关且旧请求尚未结束时会明确返回忙碌，请稍后
重试启用，而不是无限创建连接池。服务关闭会等待档案任务退出后才关闭它们使用的连接池。
初始化或保存事务失败不改变原模式；HTTP 超时/提交结果不确定时先重新读取，不重复盲目操作。

当前生产结构：

```text
OpenResty/Nginx :80/:443
  -> frontend/dist
  -> /api/ -> Python 127.0.0.1:8765
Python app.server (114.132.167.239)
  -> PostgreSQL
  -> public ESI (local or private Gateway)
  -> SDE

Optional public ESI Gateway (47.243.104.165)
  -> ESI / cache / rate limit
```

## 目录

```text
/opt/eve-sentry/                       仓库和服务端虚拟环境
/etc/eve-sentry/eve-sentry.env         环境配置
/var/lib/eve-sentry/                   运行数据、SDE、公共 ESI cache
/opt/1panel/www/eve-sentry/            当前 1Panel/OpenResty 静态目录
```

## 安装

```bash
sudo useradd --system --home /opt/eve-sentry --shell /usr/sbin/nologin eve-sentry
sudo mkdir -p /opt/eve-sentry /etc/eve-sentry /var/lib/eve-sentry
sudo chown -R eve-sentry:eve-sentry /opt/eve-sentry /var/lib/eve-sentry

sudo -u eve-sentry git clone YOUR_REPOSITORY /opt/eve-sentry
cd /opt/eve-sentry
sudo -u eve-sentry python3 -m venv .venv-server
sudo -u eve-sentry .venv-server/bin/python -m pip install --upgrade pip
sudo -u eve-sentry .venv-server/bin/python -m pip install -r requirements-server.txt
```

服务端依赖不包含 PyQt、截图和 OCR。PostgreSQL 驱动使用
`psycopg[binary,pool]>=3.2.0`。

## PostgreSQL

```bash
sudo -u postgres createuser --pwprompt eve_sentry
sudo -u postgres createdb --owner eve_sentry eve_sentry
```

生产配置：

```dotenv
EVE_SENTRY_SERVER_STORAGE=postgres
EVE_SENTRY_SERVER_POSTGRES_DSN=postgresql://eve_sentry:CHANGE_ME@127.0.0.1:5432/eve_sentry
```

服务端启动时自动创建和迁移表。升级前仍应备份数据库：

```bash
sudo -u postgres pg_dump -Fc eve_sentry > /var/lib/eve-sentry/eve_sentry.dump
```

当前版本还会自动创建 `seat_monitor_contributions` 和 `seat_client_usage`。前者保存服务端
确认的每个星系主节点监控区间，后者保存同一认证客户端相邻有效心跳的在线区间；两者都不保存
果壳币余额或金额，Seat 通过集成令牌只读拉取。旧的预警事件/投递/ACK 及授权表在迁移时删除，
不再创建或读取。迁移失败时服务不会把区间伪装成已结算，应先修复数据库再重试启动。

`seat_client_usage.system_id` 是可加字段。已有旧表在服务启动迁移时会自动补列并保留历史在线
区间；重复启动不会重复修改表结构。若该列缺失，客户端心跳无法写入，Seat 将无法继续结算，
应优先检查启动日志中的迁移错误。

升级到包含视觉波次峰值和波次人员快照的版本后，启动迁移会为 `hostile_waves` 自动增加
`peak_hostile_count`、`personnel_json`。当前仍活跃的波次会在启动协调时用 active intel 回填峰值
和已解析人员；已经关闭
的旧波次无法从现有数据反推出历史红色图标数量，只有能关联到已验证人员告警的旧波次会
继续参与报表统计。升级不需要手工执行 SQL。

连接池默认最小 2、最大 8 个连接。不要为每个 SSE 心跳重新创建 PostgreSQL 连接。
服务启动时按存储中的客户端 ID 加载心跳。同名设备各自保留，管理接口仅合并相同客户端
ID 或同一账号下可确认等价的独立版 ID。
迁移会为 `system_id` 和角色 ID JSON 建立查询索引。历史列表默认最多返回 100 条，最大
1000 条；批量导出或后台巡检应使用 `/api/v1/reports`、`/api/v1/observations` 的游标分页，
不要通过省略 `limit` 请求完整历史。

## 环境配置

```bash
sudo cp deploy/linux/eve-sentry.env.example /etc/eve-sentry/eve-sentry.env
sudo chown root:eve-sentry /etc/eve-sentry/eve-sentry.env
sudo chmod 640 /etc/eve-sentry/eve-sentry.env
```

以下是独立版的主要配置。SeAT 版的配置差异见[服务端版本](#服务端版本)。

```dotenv
EVE_SENTRY_SERVER_HOST=127.0.0.1
EVE_SENTRY_SERVER_PORT=8765
EVE_SENTRY_SERVER_STORAGE=postgres
EVE_SENTRY_SERVER_POSTGRES_DSN=postgresql://eve_sentry:CHANGE_ME@127.0.0.1:5432/eve_sentry
EVE_SENTRY_SERVER_HOT_REPORT_LIMIT=5000
EVE_SENTRY_SERVER_REPORT_RETENTION_DAYS=0
EVE_SENTRY_SERVER_INACTIVE_INTEL_RETENTION_DAYS=30
EVE_SENTRY_SERVER_CONFIG=/var/lib/eve-sentry/intel_config.json
EVE_SENTRY_SERVER_EDITION=standalone
EVE_SENTRY_SERVER_AUTH_BOOTSTRAP_ADMIN=admin
EVE_SENTRY_SERVER_AUTH_BOOTSTRAP_PASSWORD_FILE=/var/lib/eve-sentry/bootstrap-admin-password
EVE_SENTRY_SERVER_SEAT_INTEGRATION_TOKEN=
EVE_SENTRY_SERVER_SEAT_AUTH_MODE=off
EVE_SENTRY_SERVER_ALLOW_ALERT_CONSUMPTION=0
EVE_SENTRY_SERVER_MAP_SOURCE=sde
EVE_SENTRY_SERVER_MAP_SDE_PATH=/var/lib/eve-sentry/sde/BUILD_NUMBER
EVE_SENTRY_SERVER_MAP_REGION_IDS=10000045
EVE_SENTRY_SERVER_ENABLE_ESI=1
EVE_SENTRY_SERVER_ESI_BACKEND=local
EVE_SENTRY_SERVER_ESI_GATEWAY_URL=http://10.233.53.17:8787
EVE_SENTRY_SERVER_ESI_GATEWAY_TOKEN=
EVE_SENTRY_SERVER_ESI_REMOTE_TIMEOUT=8
EVE_SENTRY_SERVER_ESI_NO_LOCAL_FALLBACK=0
```

`EVE_SENTRY_SERVER_REPORT_RETENTION_DAYS` 默认为 `0`，不会自动删除历史。设为正整数后，
服务端每次启动会按 `received_at` 删除超出窗口的报告；仍被活跃情报引用的报告会保留。
启用前先备份数据库。PostgreSQL 使用批量删除，JSON 存储会重写保留后的文件。

`EVE_SENTRY_SERVER_INACTIVE_INTEL_RETENTION_DAYS` 默认为 `30`。PostgreSQL 启动时只会
删除超过窗口的 inactive 情报行；活跃情报及其引用的历史报告不会被删除。设为 `0` 可关闭。

`EVE_SENTRY_SERVER_HOT_REPORT_LIMIT` 只控制告警评分使用的内存热集合，不是 HTTP 历史
查询的分页大小。预警 SSE 的 `alert` 事件仅对活跃情报引用的报告生成；`bootstrap.map.systems`
同时包含红色图标的即时 Presence 状态，因此无需等待 OCR 报告。兼容 `/api/events` 也会在达到
单次 `limit` 后停止评分。部署后可用访问日志的耗时字段监控 `/api/v1/events` 首帧和历史
列表延迟。

设备密钥不再经过 EVE Listener、公共 ESI、允许军团或角色白名单校验。Seat 客户端 key
由 GloryNavy_Seat 签发并投影到 Sentry，只有密钥状态、Seat `account_id` 和接口权限
全部满足时才可用。Seat 吊销会阻止后续请求；普通旧 key 仅用于管理/迁移，
不能访问客户端接口。旧数据库中的风控配置和身份任务表仅作为历史兼容数据，
服务端不会再读取或创建新任务。

### 服务端版本

新部署通过 `EVE_SENTRY_SERVER_EDITION` 选择版本，也可以使用 `python -m app.server --edition`。
两种版本均使用 PostgreSQL 并强制认证。首次启动通过 `EVE_SENTRY_SERVER_AUTH_BOOTSTRAP_ADMIN`
和 `EVE_SENTRY_SERVER_AUTH_BOOTSTRAP_PASSWORD_FILE` 初始化本地 Web 管理员。

| 配置 | SeAT 版 | 独立版 |
| --- | --- | --- |
| `EVE_SENTRY_SERVER_EDITION` | `seat` | `standalone` |
| 客户端签发方 | GloryNavy_Seat | Sentry「用户管理」 |
| `EVE_SENTRY_SERVER_SEAT_INTEGRATION_TOKEN` | 可选，兼容旧部署 | 可预配，初始停用 |
| `EVE_SENTRY_SERVER_SEAT_AUTH_MODE` | 自动启用 | 保持 `off` |
| `EVE_SENTRY_SERVER_ALLOW_ALERT_CONSUMPTION` | 按 SeAT 联调要求配置，默认关闭 | 保持关闭 |

独立版在「用户管理」新建用户时自动签发设备密钥。管理员可从用户行复制密钥，再把当前 Sentry 地址和密钥
填入监控端或预警端。每个独立版账号同时允许一把有效密钥，管理员可以从「用户管理」更新。
SeAT 版继续使用从 SeAT 签发的密钥。若在同一主机同时运行两种版本，使用不同
监听端口、PostgreSQL 数据库和运行配置目录。

### 从 Web 管理台接入 SeAT

1. 用本地管理员登录 Sentry，在「系统管理 → SeAT 接入」选择「复制令牌」。首次配置时先选择「更新令牌」，然后复制并启用接入。
2. 用站点管理员登录 SeAT，在 `/sentry` 打开「Sentry 接入设置」，填入同一令牌和 **SeAT 能访问的 Sentry HTTPS 地址**，选择「测试并保存」。配置和令牌替换即时生效。
3. 在 Sentry 刷新接入页面查看最近一次服务鉴权，在 SeAT 页面签发设备密钥。服务重启后保留配置。

Sentry 用哈希校验令牌，加密副本用于管理员复制，密钥位于服务端配置文件同目录的
`*.seat-token.key`。迁移或恢复生产数据时需保留该私有密钥文件。只存有哈希的旧部署会在
SeAT 下次成功鉴权时补齐副本，沿用现有令牌。SeAT 端也加密保存令牌。已配好的服务端环境变量
继续作为首次启动默认值，网页保存的配置优先。关闭接入会切回独立版，另一模式的客户端
密钥会停止鉴权，浏览器登录会话可继续使用。

未设置版本且未从管理台保存模式的现有部署继续按原有认证配置运行。SeAT 认证由
`EVE_SENTRY_SERVER_SEAT_AUTH_MODE=off|enforce` 控制，默认 `off`。`off`
表示 Seat 集成未启用，不能作为旧客户端 key 的绕过入口。确认 Seat 密钥投影和权限后即可切
`enforce`，不需要创建本地用户或 `auth_external_accounts` 绑定。SeAT key 仅能访问认证文档
列出的 monitor/alert 接口，吊销会让
SSE 在下一次授权代数检查时结束。普通 desktop/service key 仅保留管理/迁移用途，不能访问
客户端接口。

预警消费默认关闭。完整联调需要 PostgreSQL、有效的 SeAT 服务令牌和已启用的 SeAT 接入。
`EVE_SENTRY_SERVER_ALLOW_ALERT_CONSUMPTION` 仅作为新库首次启动的默认值。初始化后，
Seat 管理员保存前端收费开关时会通过 `PUT /api/v1/integrations/seat/alert-consumption`
同步 `seat_integration_settings`，服务重启仍读取该持久化状态。旧库或未同步时继续保持关闭。
当前客户端心跳会由服务端按接收时间生成在线区间；客户端不能提交计费时间戳。收费只按这些有效
在线区间结算，监控奖励只按主节点贡献区间入账。收费开关由 Seat 前端同步，关闭时不产生新的扣款。

### 公共 ESI Gateway

公共角色、军团、联盟和星系解析可以通过独立 Gateway 访问 `47.243.104.165`。当前
Gateway 使用 ZeroTier 地址 `10.233.53.17:8787`，只允许 114 的 `10.233.53.204`
调用，并在自身缓存和限流；114 仍保留本地 ESI 回退。部署模板为：

```text
esi-gateway/deploy/linux/eve-sentry-esi-gateway.service
esi-gateway/deploy/linux/eve-sentry-esi-gateway.env.example
```

Gateway 只处理公共 ESI 请求，不处理 EVE OAuth2、角色当前位置或联系人 standings。启用前先从 114
验证：

```bash
curl http://10.233.53.17:8787/health
curl -H "Authorization: Bearer $EVE_SENTRY_SERVER_ESI_GATEWAY_TOKEN" \
  http://10.233.53.17:8787/v1/systems/30000142
```

确认健康后，将 `EVE_SENTRY_SERVER_ESI_BACKEND` 改为 `remote` 并重启 114 服务。出现
代理故障时改回 `local`；保留 `EVE_SENTRY_SERVER_ESI_NO_LOCAL_FALLBACK=0`，保证公共解析
失败不会阻塞 OCR、心跳和告警。

管理员可在 Web 的“系统管理 → ESI 网关观测”（`/admin/esi-gateway`）查看 Gateway
健康摘要和 114 远端客户端请求指标。页面调用 114 的
`GET /api/v1/admin/esi-gateway`，不会把 Gateway Bearer token 暴露给浏览器。若页面显示
“网关不可达”，先检查 114 到 `10.233.53.17:8787` 的 ZeroTier 路由和
`eve-sentry-esi-gateway.service` 日志。

Gateway 观测中的 `requests` 是进入网关的总请求数，`upstream_requests` 是实际访问 ESI
的请求数，`cache_hits`/`cache_misses` 用于计算命中率，`request_rate_per_second` 是最近
60 秒实际请求率，`endpoints` 提供按端点拆分的统计。过期缓存条目不会计入 `cache_entries`；
批量名称或 ID 的顺序变化不会制造新的缓存键。

### ESI 缓存策略

服务端名称到角色 ID 的缓存默认有效 24 小时；角色基础资料默认有效 6 小时，当前角色
军团/联盟归属通过批量 `POST /characters/affiliation` 单独缓存 1 小时，以缩短人员更换
军团/联盟后的陈旧窗口；星系静态资料仍使用 24 小时。缓存过期后，
正常请求会触发刷新；ESI 暂时不可用时，显式允许 stale 的后台流程最多使用 7 天内的旧值。

`esi_cache.json` 保存时会清理超过 7 天 stale 窗口的记录，并使用临时文件原子替换；
默认最多保留 20,000 条记录。`/api/health` 和管理员 ESI 观测中的 `evictions`、
`stale_entries` 用于发现缓存膨胀。人员白名单或分类配置发生变更时，应调用对应缓存
失效流程，不要通过延长 TTL 来规避刷新。

Gateway 默认最多保留 4,096 个响应条目，并按 key 合并并发 miss；上游失败默认负缓存
30 秒，过期成功值在 300 秒 stale 窗口内可作为 `cache: "stale"` 返回。健康响应中的
`cache_evictions`、`inflight`、`coalesced`、`negative_hits`、`negative_entries` 和
`stale_served` 用于判断容量、击穿和上游故障退化情况。Gateway 的
TTL 只控制网络层响应缓存，不能替代服务端人员资料的业务 TTL。

归属缓存单独统一为官方当前的 3600 秒，普通内存模式不再沿用默认一天的通用 TTL。
已有其他归属配置启动时归一化并告警，已有 ID 缓存按原获取时间重算有效期。部署时先 Gateway、
再服务端：服务端会修复所有层级归属的过远成功刷新任务，不需手工清库或批量修改 SQL。
所有已到期资料持续按优先级消费；成功后自动排下一小时，不依赖新 OCR 上报或手工操作。
在途租约和失败退避不变；若仍收到旧资料，60 秒后再试。验收需确认可信档案、当前名单事件与
实际机器人投递，且清空后不补发；仅 `/health` 成功不足以证明业务恢复。

实时人员解析不再请求 zKillboard 战绩，也不会随公共 ESI 自动开启战绩查询。
`EVE_SENTRY_SERVER_ENABLE_ZKILL` / `EVE_SENTRY_SERVER_DISABLE_ZKILL` 已废弃，启动脚本忽略它们；
旧 CLI 参数 `--enable-killboard`、`--disable-killboard`、`--zkill-cache` 仅兼容解析，不生效。
监控服务无需为人员解析配置 zKillboard 出站访问。机器人和星图的 zKillboard 链接直接由角色 ID
生成；点击链接才由用户浏览器打开。机器人独立的手动战报分析仍按机器人部署文档配置。

认证不依赖 HTTPS 才能启用。HTTP 仅适合可信网络；公网建议配置 TLS，并把客户端地址
和机器人地址统一切换为 HTTPS。

## SDE 地图

```bash
cd /opt/eve-sentry
sudo -u eve-sentry .venv-server/bin/python scripts/sync_sde.py \
  --target /var/lib/eve-sentry/sde
```

`EVE_SENTRY_SERVER_MAP_SDE_PATH` 指向解压后的 SDE 根目录。Tenal 的 region ID 为
`10000045`。配置区域外的情报仍会存储，但不会自动扩展当前星图拓扑。

## EVE OAuth2（仅用于组织声望）

平台账号仍由本地/SeAT 认证管理；EVE OAuth2 只用于服务端读取组织联系人声望，token
不下发客户端、SeAT 或 Gateway。配置示例：

```dotenv
EVE_SENTRY_SERVER_ESI_CLIENT_ID=your-eve-client-id
EVE_SENTRY_SERVER_ESI_REDIRECT_URI=https://your-host/api/v1/esi/callback
EVE_SENTRY_SERVER_ESI_TOKEN_FILE=/var/lib/eve-sentry/esi_tokens.json
EVE_SENTRY_SERVER_ESI_TOKEN_STORAGE=plain
EVE_SENTRY_SERVER_ESI_SCOPES=esi-characters.read_contacts.v1,esi-characters.read_standings.v1,esi-corporations.read_contacts.v1,esi-alliances.read_contacts.v1
```

首次授权在受控终端执行：

```bash
sudo -u eve-sentry .venv-server/bin/python scripts/run_server.py --esi-login-only
```

服务启动后 `/api/v1/esi/status` 会显示授权角色、scope、过期时间和是否可刷新；
`/api/v1/esi/login` 可启动 PKCE 流程。组织声望只在服务端刷新，官方快照过期时不继续使用；
授权失效期间使用中立=敌对降级，保证已解析敌对人员仍可进入预警名单。

## systemd

```bash
sudo cp deploy/linux/eve-sentry.service /etc/systemd/system/eve-sentry.service
sudo systemctl daemon-reload
sudo systemctl enable --now eve-sentry
sudo systemctl status eve-sentry
```

服务实际入口：

```text
/opt/eve-sentry/.venv-server/bin/python /opt/eve-sentry/scripts/run_server.py
```

日志和重启：

```bash
sudo journalctl -u eve-sentry -f
sudo systemctl restart eve-sentry
```

服务端为每个请求输出一条 INFO 级 JSON 访问记录，字段包括 `request_id`、方法、无查询
参数的路径、状态码和耗时。所有响应同时返回 `X-Request-ID`；仓库提供的 Nginx 模板会
用 `$request_id` 串联代理与应用日志。访问记录不会写入查询参数、认证头、Cookie 或请求体。

## 前端与反向代理

```bash
cd /opt/eve-sentry/frontend
npm ci
npm test
npm run build
```

将 `frontend/dist/` 同步到站点静态目录。Nginx/OpenResty 需要：

- `/assets/` 使用带 immutable 的长期缓存。
- `/api/` 反向代理到 `http://127.0.0.1:8765`。
- `/api/v1/events` 和 `/api/events` 关闭 buffering 和 cache。
- 其他路径使用 `try_files ... /index.html` 支持 React Router。
- HTTPS 代理传递 `X-Forwarded-Proto`，使会话 Cookie 获得 `Secure` 属性。

仓库提供 `deploy/linux/eve-sentry.nginx.conf`。Windows 开发机可执行完整部署脚本：

```powershell
.\scripts\deploy_frontend.ps1 `
  -Target root@YOUR_SERVER `
  -IdentityFile "$HOME\.ssh\eve_server_key" `
  -PublicUrl http://YOUR_SERVER
```

脚本会安装依赖、测试、构建、上传、备份、同步并执行健康检查；失败时恢复本轮备份。

## 上线顺序

1. 备份 PostgreSQL 和运行配置。
2. 更新代码并安装 `requirements-server.txt`。
3. 新安装选择服务端版本，并配置初始管理员和密码文件。沿用旧配置时，可使用 `setup` 模式初始化管理员。
4. 如需 QQ 预警，在 `/etc/eve-sentry/eve-sentry.env` 设置
   `EVE_SENTRY_SERVER_QQ_BOT_ENABLED=1`、QQ AppID/Secret 以及机器人专用 Redis/数据库

   如果生产机仍保留旧版独立机器人目录 `/opt/eve-risk-analysis/.runtime.env`，受保护部署
   会在重启内嵌机器人前自动迁移其中的 QQ AppID/Secret、数据库、Redis、公开地址和预警级别，
   并将机器人源码路径切换到当前 `/opt/eve-sentry/bot/src`。迁移过程不会把密钥写入部署日志；
   旧的独立 `eve-risk-analysis-bot.service` 不会重新启动。
   连接。服务端会在 `eve-sentry.service` 内嵌启动 `bot/src`，通过进程内事件桥消费
   当前状态，不再配置或下发 `EVE_SENTRY_API_KEY`，也不再启动独立 bot systemd 单元。手动
   战报分析的 worker 仍可按需部署，详见 `bot/README.md`。

   服务支持通过「设置 → BOT 接入」配置内置 QQ 插件。首次网页保存前使用启动配置。
   保存后该插件使用数据库中加密的配置，启停仅影响机器人进程内的工作线程。
   加密密钥位于服务器配置文件旁的 `.bot-plugins.key` 文件，备份和迁移时应与数据库一并保留。

   使用 PostgreSQL 的部署也可在同一页面配置飞书群机器人。在飞书群设置中添加
   [自定义机器人](https://open.feishu.cn/document/client-docs/bot-v3/add-custom-bot?lang=zh-CN)，
   将 Webhook 和已启用的签名密钥填入「飞书群机器人 → 配置」，再启用并保存。
5. 使用对应版本的设备密钥验证桌面客户端的 OCR、心跳和 SSE。
6. 旧配置完成初始化后切换到 `enforce`。重启服务并验证健康和网页登录。

## 自动部署

`.github/workflows/deploy-server.yml` 在每次 `main` 推送后执行完整 Python 测试、前端
测试和生产构建。验证通过后，工作流上传单一部署归档并调用
`deploy/ci/deploy_release.sh`。远端流程使用部署锁，备份受管理的后端文件、前端静态
目录和 systemd 单元，安装服务端依赖并重启；就绪检查失败时自动恢复备份。默认保留
最近 5 次部署备份。

ESI Gateway 使用独立工作流 `.github/workflows/deploy-esi-gateway.yml`。它只在公共 ESI
客户端、Gateway 脚本或 Gateway systemd 单元变化时触发，上传归档到 `47.243.104.165`
并执行健康检查；健康响应必须包含 `cache_entries`，否则部署失败并自动恢复备份。该
工作流使用独立的 `EVE_SENTRY_ESI_GATEWAY_SSH_KEY`、
`EVE_SENTRY_ESI_GATEWAY_KNOWN_HOSTS` Secret，以及
`EVE_SENTRY_ESI_GATEWAY_DEPLOY_HOST/USER/PORT` Variables。

GitHub Actions 配置：

| 类型 | 名称 | 用途 |
|---|---|---|
| Secret | `EVE_SENTRY_DEPLOY_SSH_KEY` | 服务端 SSH 私钥 |
| Secret | `EVE_SENTRY_DEPLOY_KNOWN_HOSTS` | 固定 SSH 主机指纹 |
| Variable | `EVE_SENTRY_DEPLOY_HOST` | 部署主机 |
| Variable | `EVE_SENTRY_DEPLOY_USER` | SSH 用户 |
| Variable | `EVE_SENTRY_DEPLOY_PORT` | SSH 端口 |
| Variable | `EVE_SENTRY_PUBLIC_URL` | 部署后的公开站点根地址 |

日常部署不需要人工操作。只有工作流失败时，才使用 `workflow_dispatch` 重跑或查看远端
备份和服务日志。

### QQ 机器人 Redis 账号恢复

机器人使用的 Redis ACL 账号必须持久化。旧机器人部署只执行 `ACL SETUSER eve_risk`，
账号只存在于内存中；Redis 容器重启后，即使预警群和开服状态仍在，机器人也会因认证失败
停止处理通知。服务端部署现在会在重启前验证机器人的 Redis 登录、订阅群和开服状态读取，
失败时终止部署并走原有回滚流程。

在 GitHub Actions 选择 **Repair QQ Redis account**，仅从 `main` 执行 `workflow_dispatch`。
该任务使用 `production` Environment 和服务器部署密钥，并先运行隔离 Redis 的重启测试。
生产脚本读取现有服务器 Redis URL，精确匹配本机 Docker 容器，并执行以下步骤：

1. 确认 Redis 管理连接和预警服务健康；默认预检不修改配置。
2. 在 Redis 配置目录创建权限为 `0600` 的 `.qq-bot-backup-*` 备份。
3. 将 `eve_risk` 账号规则写入持久化的 `redis.conf` 或已配置的绝对路径 ACL 文件，
   密码只写 SHA-256 哈希。已有账号保持原有权限；已有账号无法用当前密码登录时停止操作。
4. 恢复缺失的账号，验证订阅数据读取，重启 `eve-sentry` 以重建失败退出的机器人后台任务，
   并检查 `/api/readyz`。不重启共享 Redis，不修改其他 Redis 账号或订阅数据。

配置写入、认证或健康检查失败时，脚本恢复原配置，并只删除本次新建的账号。备份保留在
原目录供故障复查。带 `include` 的 Redis 配置、非持久化或只读挂载、非预期容器地址会被
拒绝，需先核实实际部署结构。不要用临时 `ACL SETUSER` 代替该流程，也不要将管理员密码
改写到机器人的连接 URL。

完成后检查 `eve-sentry` 日志不再出现 Redis `AuthenticationError`，确认
`qq:eve-server:status-state` 已更新。恢复时若开服时间发生变化，现有监控逻辑可能补发一次
开服通知；验证无需向群里额外发送测试消息。Redis 重启持久性通过隔离实例测试验证。

## 验证

```bash
curl http://127.0.0.1:8765/api/livez
curl http://127.0.0.1:8765/api/readyz
curl http://127.0.0.1:8765/api/health
curl -H "Authorization: Bearer $EVE_SENTRY_API_KEY" \
  http://127.0.0.1:8765/api/v1/clients
curl -N -H "Authorization: Bearer $EVE_SENTRY_API_KEY" \
  'http://127.0.0.1:8765/api/v1/events?timeout=10&heartbeat=5'
```

`scripts/integration_status_check.py` 可用于认证关闭或 `setup` 迁移期的只读现场检查；
当前脚本不接收 API 密钥，`enforce` 模式应以上述带 Bearer 的 `curl` 检查为准。
The protected PostgreSQL integration job initializes and pins the requested
`search_path` on every pooled connection before exercising isolated schemas.
This keeps disposable CI schemas consistent with the runtime connection pool.
