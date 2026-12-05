# 认证与账号管理

EVE Sentry 使用本地账号会话和 API 密钥保护管理端、客户端和服务间接口。EVE Online
OAuth2 只作为服务端组织声望数据源，不承担平台登录、客户端认证或密钥风控，也不会把
OAuth2 token 下发给客户端、SeAT 或 Gateway。

## 认证方式

| 方式 | 用途 | 生命周期 |
| --- | --- | --- |
| 管理端账号会话 | Web 控制台登录 | 服务端签发，默认 12 小时过期 |
| Seat 客户端密钥 | Windows 监控/预警客户端调用客户端接口 | 仅由 GloryNavy_Seat 签发和吊销 |
| 本地设备密钥 | 独立版 Windows 监控/预警客户端调用客户端接口 | 由本地账号签发，随密钥吊销或账号停用失效 |
| 历史 desktop/service key | 迁移和管理兼容 | 不得访问监控/预警客户端接口 |

启用 `--auth-mode setup` 或 `enforce` 后，客户端使用：

```http
Authorization: Bearer eve_...
```

SeAT 客户端按密钥状态、Seat `account_id` 和接口权限认证。独立版按本地账号、密钥状态和
客户端接口权限认证。新签发的有效密钥可以直接连接，客户端无需上传角色身份证明。

## 账号管理

管理员可以在 Web 控制台中创建用户、重置密码、启用/禁用用户，并查看密钥状态、
客户端心跳。审计记录通过管理员接口 `GET /api/v1/admin/audit` 查询。
SeAT 版客户端密钥由 GloryNavy_Seat 签发和管理，本地 Web 账号独立于 Seat 客户端认证。
独立版在「用户管理」新建用户时会自动签发一把设备密钥。每个账号同时只允许一把有效设备密钥。
管理员可以在「用户管理」随时复制当前有效密钥。未签发密钥的已有账号可从「账号设置」首次签发。服务端用哈希验钥，并加密保存可复制的副本。
旧版只存哈希的密钥在客户端下次成功鉴权时补齐副本，沿用原密钥。
加密文件位于服务端配置文件同目录的 `*.device-keys.key`，备份和迁移时与数据库一起保留。
更新在同一事务内生效，旧密钥立即失效。
手动吊销的密钥可以在没有有效设备密钥时重新启用，也可以删除历史记录。HTTP 调用这些入口使用登录会话及 CSRF token。
升级时，如果同一账号有多把有效的独立版密钥，将优先保留最近使用的一把，再按创建时间和密钥 ID 决定保留项。
其余密钥转为吊销状态，保留历史记录。

旧数据库中可能仍保留 `auth_settings`、`auth_identity_jobs`、角色白名单和
允许军团表，用于平滑升级和历史审计。服务端不再读取这些表来做授权，也不会
创建新身份任务；后续数据库维护窗口可以再清理这些遗留表。

## 客户端行为

客户端启动监控或预警时，只检查服务端地址和本地 API 密钥配置，然后直接开始
业务连接。新客户端不会扫描 EVE Chatlogs，也不会调用身份校验接口。为兼容尚未升级的
旧客户端，服务端仍接受 `/api/v1/client/identity-check` 和
`/api/v1/client/identity-checks`，但只返回已确认的空结果，不读取 EVE 身份、不调用 ESI、
不创建身份任务，也不会因 Listener 缺失而延迟上线。

## 安全边界

移除 EVE 身份风控不等于移除基础认证：生产环境仍应使用 HTTPS/内网、最小权限
服务密钥、定期人工轮换密钥，并通过管理员审计接口检查异常登录、客户端心跳和
密钥吊销记录。

## SeAT 业务认证

SeAT 密钥管理使用独立的服务端 Bearer Token。`--edition seat` 自动启用 SeAT 认证。
未指定版本时，`EVE_SENTRY_SERVER_SEAT_AUTH_MODE`（`--seat-auth-mode`）沿用原有配置，默认 `off`：

| 模式 | 行为 |
| --- | --- |
| `off` | Seat 集成未启用；不把任何旧客户端 key 当作 Seat key 或客户端绕过入口 |
| `enforce` | 仅有效的 SeAT 密钥和接口权限可以建立 SeAT principal；不要求本地账号 |

## Web 管理台的 SeAT 开关

启用强制认证的实例支持本地管理员从「系统管理 → SeAT 接入」切换模式。
开启后使用 SeAT 设备密钥，关闭后从 Sentry 签发并使用本地设备密钥。
切换会重新校验活跃的设备 SSE 连接，保留两边的密钥记录及其吊销状态。重新启用
SeAT 时，监控贡献和预警用量从本次启用后的新观测开始，不跨停用区间计量。
两端管理员可在网页配置令牌，已有环境变量作为启动默认值。详见[部署步骤](server-deployment.md#从-web-管理台接入-seat)。

## 独立版客户端认证

`--edition standalone` 强制 HTTP 鉴权，并允许签发 `local_client` 密钥。监控端和预警端
继续使用相同的 Bearer 头和只读验钥接口 `GET /api/v1/auth/me`。设备密钥拥有监控上报和预警
读取权限。Web 管理、密钥签发和发起按需 OCR 查询由平台会话或现有内嵌机器人负责。
本地客户端来源按账号隔离，同名客户端可以并行上报。独立版拒绝 SeAT 和历史设备密钥，
SeAT 集成、消费和奖励结算接口关闭。

## SeAT 客户端权限与结算

SeAT `account_id` 是客户端认证主体，不等同于本地 `auth_users.user_id`。服务端为每个
Seat principal 使用稳定的 `seat:{account_id}` 内部归属 ID；不会查询本地用户或
`auth_external_accounts` 来放行或拒绝客户端请求。旧的绑定表和绑定管理接口仅作为迁移
兼容数据保留，不再是认证前置条件。吊销 Seat 密钥会使已有 SSE/请求失效；本地 Web
账号状态不会影响 Seat 客户端。

SeAT principal 只能访问最小白名单：`monitor` 用于 bootstrap/map、心跳、Presence、OCR
和监控上报；`alert` 用于 bootstrap/map、active-intel、alert-history、hostile-waves、
hostile-systems 和 events。旧客户端的 `GET /api/v1/auth/me` 只用于只读验钥，返回 Seat
principal；其他 `/auth/*`、`/me/*`、`/admin/*` 统一返回 `403 seat_permission_denied`，不包含
结算或管理员能力。

内嵌 QQ 机器人的预警事件、状态查询及按需 OCR 通过进程内接口调用。
启用鉴权时，所有 HTTP 请求均按原有身份和接口权限校验，本机和反向代理连接也适用。
单独运行的机器人使用配置的 Bearer 密钥，并受对应密钥的接口权限约束。

收费预警 ACK 使用同一 `alert` 权限，但只绑定服务端已经记录的
`delivery_id + charge_event_id + revision + connection_id`。客户端必须在本地去重并完成 UI
投递后再发送 ACK；普通人工告警确认、bootstrap、重放、清空和旧客户端请求不会形成收费凭据。
`--allow-alert-consumption` 默认关闭，生产开启前需与 Seat exchange 的有限额度预留和退款
契约完成联调。

主节点监控奖励不由客户端自行申报。服务端按 `source_join_order` 为每个星系选择唯一主节点，
仅把该节点连续 Presence 的服务端确认区间写入 `seat_monitor_contributions`；Seat 通过集成令牌
读取后按 `sentry_monitor` 规则结算。账号和密钥是认证、归属及计费身份，`client_id` 只是本地
运行时实例标识；服务端内部使用三者组合区分来源。备用节点、历史重放、客户端累计秒数和
未归因旧密钥不产生奖励。若旧心跳已停止或超过服务端失活阈值，新的认证来源可以安全接管同名
运行时 ID，避免崩溃、重装或换钥后被历史心跳永久锁定。
