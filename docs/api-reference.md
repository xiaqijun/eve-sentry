# API 参考

## Web 角色分析

- `POST /api/v1/me/combat-analysis` 接收 `{"character_name":"角色名"}`，一次查询一个
  Tranquility 角色。需要 Web 登录会话及 `X-CSRF-Token`，普通成员和管理员均可使用。
- 成功响应为 `{report,partial}`。报告含 `profiles`、`data_window_days`、`data_events`、
  `recent_engagements`、`pilot_ships`、`top_systems`、`common_associates`、
  `threat_score`、`threat_reasons` 等。时间使用 ISO 8601，战报统计以公开样本为准。
  `partial=true` 表示击毁和损失记录中有一类暂未取到。两类都失败则返回错误。
- 近期交战的击毁、损失及估值只计算该角色参与的样本，不合入整场会战的双方总计。
  Web 不额外查询生涯统计，`lifetime_stats` 为 `null`。
- `report.fleet_size_windows` 覆盖最近 30 份战报及近 7、30、90 天。每个窗口仅统计该角色
  参与攻击的战报，按每份战报中不重复的攻击方角色 ID 计人数。最近 30 份先按时间截取，
  再排除未参与攻击的战报。分档为 1、2–5、6–15、16–50、51 人及以上。
  `sample_count` 为样本数，`buckets[].share` 为 0 到 1 的占比。无样本时
  `average_size` 和 `median_size` 均为 `null`。达到上游条数上限时查看 `warnings`。
- `report.pilot_ships[].last_fit` 来自样本内该角色最近一次损失同型号舰船的战报。
  其中 `killmail_id` 和 `killmail_time` 标识来源，`slots[]` 按槽位及无人机分组，
  `modules[]` 含 `type_id`、`name` 和 `quantity`，排除货舱和装填物。部分物品未解析时
  `last_fit.partial=true`。没有可验证装配时返回 `null`，不沿用更早的装配。
- 输入无效返回 400，找不到角色返回 404，繁忙返回 429，上游失败或超时返回 502 或 504。
  成功的完整报告在服务进程内缓存 5 分钟，每个进程同时只处理一项分析。
- 查询不创建监控任务、不写入预警事件。旧客户端和 SSE 契约无需修改。

## 星图监控范围

- 管理台通过已鉴权的 `GET /api/v1/map?view=topology` 读取独立的静态星门图。响应为
  `{map:{systems:[{system_id,name,region,security,x,y}],links:[{from,to}]}}`，边的两端使用星系名称。
  跨区域的静态中转星系不因此取得监控资格。当前敌情和已识别名单继续读取 Bootstrap 及 SSE。
- `monitoring_scope.security_policy="verified_nullsec"` 表示服务器仅接受本地目录确认的零安星系。
  `enabled` 表示管理员的区域限制开关，高低安与未知安全等级的准入检查始终生效。
- 监控端心跳可附带 `details.pilot_positions[]`，每次完整替换该设备当前角色位置。
  每项包含 `character_name`、可空的 `character_id`、`system_name`、可空的 `system_id`、
  `monitoring` 和可空的 `alerts`。空数组表示设备当前没有可报告的角色。
  服务端生成 `details.pilot_positions_at` 作为此次位置快照的接收时间，独立判定过期。
  公开心跳可通过顶层 `pilot_positions_age_seconds` 表示有效位置快照的年龄。
  同设备后续 OCR 活动不会延长其他角色的位置有效期。
  缺少该字段的旧版可从有角色标识的有效监控 target 显示在线监控角色。位置报告不产生敌情或预警消费。

- `GET /api/v1/admin/map-settings` 返回 `{settings}`：`enabled`、`version`、`region_ids`、
  `system_ids`、`excluded_system_ids`，以及选择器 `regions:[{id,name}]`、`systems:[{id,name,region_id}]`。
- 同一管理员接口支持两个可选的 GET 视图。省略参数时保留原完整响应，不影响旧版管理台。
  - `?view=summary` 返回相同的配置和版本，`regions` 增加各星域的可监控数 `system_count`。
    `systems` 仅列出显式包含或排除的星系，另返回可监控总数 `eligible_system_count`
    和目录版本 `catalogue_revision`。该字符串由服务端生成，搜索和保存时原样传回。
    无所属星域的星系允许 `region_id:null`。
  - `?view=systems&revision=…&q=…&offset=0` 用摘要中的目录版本查找可监控星系。
    可选的 `q` 按名称做不区分大小写的子串匹配，最长 100 个字符，空串不做名称过滤。
    `offset` 默认 0，仅接受 1 至 9 位 ASCII 十进制数字。响应 `{systems:[{id,name,region_id}],next_offset}`
    每页最多 50 项，下一页传回 `next_offset`，末页为 `null`。
    参数错误返回 400，目录换版返回 409，应先重读摘要。
- `PUT /api/v1/admin/map-settings` 提交 `enabled`、配置版本 `version` 和三组 ID 数组，不传路径或完整拓扑。
  使用摘要的管理台还应传回 `catalogue_revision`。目录换版返回 409，原配置不变，须重新加载并核对后保存。
  兼容旧客户端省略该字段，此时只检查配置版本。
  成功返回 `{settings:{enabled,version,region_ids,system_ids,excluded_system_ids,system_count}}`。
  未知 ID、空范围、配置版本冲突和非字符串或空白的目录版本均返回 400。
  读写时未配置 SDE 路径返回 400，地图配置服务不可用或文件读写异常返回 503。认证及 CSRF 规则不变。
- HTTP/SSE Bootstrap 和 `/api/v1/clients/heartbeats` 响应增加可选
  `monitoring_scope:{enabled,version,systems:[{name,system_id}]}`。版本改变时 Web 重取完整拓扑。
  旧消费者可忽略该字段；旧服务端缺少字段时新客户端保留原行为。
- 区域外 Presence/OCR 返回 HTTP 200，`accepted:false, ignored:true, local_only:true,
  reason:"outside_monitoring_scope"`，不是网络失败，不缓存重试。
  可选 `scope_expired` 表示同时撤下的旧范围内观察数量。
- 区域外 target 投影为 `local_only:true, monitoring:false`；诊断连接不等于监控在线。
  实时数据仅含范围内敌情；过滤事件继续推进游标，历史不删除。

范围、存储、兼容及回滚要求见[星图监控范围](monitoring-regions.md)。

[人员缓存方案](personnel-cache-plan.md)已支持内存/持久档案读-through；仅在两级缓存都未命中时同步调用公共 ESI，
已知档案的过期刷新和全量巡检仍由后台队列异步执行。系统使用平台设备密钥、公共 ESI
以及服务端专用的 EVE OAuth2 组织联系人会话。
`alert.updated.hostile_personnel=[]` 是有效的当前名单变化，不等于视觉清空；消费者必须接受
空数组，并优先按角色 ID 去重。可选 `personnel_complete=false` 表示仍在观察到的已解析角色
因组织关系或归属过期暂未完成判定，此时空名单不构成已确认的人员移除。当前名单仍只含
已确认敌对，不回填旧身份/声望。QQ 保留独立的完整名单比较基线，暂停人员变更通知；
完成判定后只发送真正发生的变更，同名单恢复不重复发送，真实空名单仍正常更正。
视觉来敌、清空和 unknown 失效不等待名单。该字段同步出现在 Bootstrap 的
`hostile_personnel[]` 和当前 active-intel metadata 中；缺失视为 true，兼容旧服务端。
服务端与内嵌机器人一起部署；旧消费者可忽略该字段，但不能获得上述通知去抖行为。
OAuth2 token 仅服务端保存，不下发客户端、SeAT 或 Gateway。

当前兼容说明：公共 ESI 解析继续使用统一 Gateway envelope；
组织声望登录和授权账号快照仅由服务端提供，后续 Presence/OCR 与事件可选扩展见下节。
组织 `on` 模式只消费服务端维护的军团/联盟关系快照，不以个人联系人或角色 standings 作为分类依据。
既有 `standing_source` 字符串新增两个值：`esi_organization` 表示按组织规则确定（>0 友好，<=0 敌对）；
`esi_organization_pending` 表示当前必要关系/归属不可用，没有可信 `contact_standing`，
消费者不得继承旧 `standing/contact_standing` 或当成默认 0。独立黑白名单和视觉 Presence 规则不变。
组织联系人成功刷新后，在上游有效期结束前 30 秒安排下一次刷新，给正常请求留出时间，
避免每次缓存到期都短暂移除、随后恢复同一批人员。相同过期时间的回复最多每 5 秒再试；
不延长上游有效期。刷新失败继续遵守退避和 Retry-After，授权撤销立即隔离对应来源，
真正到期后仍为 pending。本项只改变后台刷新时机，事件字段与空名单语义不变。
管理端的私有会话快照仅通过受保护的 `/api/v1/esi/session` 提供，2026-09-13 起由独立 `organization_mode` 控制组织规则：
默认 off、shadow 比较但不改变分类、on 生效；仅档案 mode=on 时执行，旧档案配置不会自动切换分类。

私有 ESI Gateway 的公共查询 envelope 在普通内存缓存和可选 ID 缓存两种模式下均返回
逐实体 `freshness`：键为字符串 ID（`universe/ids` 为归一化姓名），值包含 UTC 秒数
`fetched_at`、`last_validated_at`、`expires_at` 及布尔值 `stale`。时间与返回资料一同保存，
缓存命中及过期回退不重置时间；缺失实体不生成时间信息。未知时间不能作为可信归属，
需通过正常刷新取得有效时间，不能将读取时间填作获取时间。原 `data`、`cache` 字段保持兼容。
归属查询的 `expires_at - fetched_at` 为官方当前的 3600 秒（两种缓存模式一致），读取旧记录不改变
其年龄；这不是名单推送等待时间。不可信归属先刷新再分类，视觉来敌/清空不等待该查询。

114 直连/relay 路线不使用上述 Gateway JSON envelope。当前服务端对缺少缓存头的归属响应：
仅 `POST /latest/characters/affiliation/` 或 `/characters/affiliation` 同时缺少 `Cache-Control`、
`Expires` 时，采用[官方 OpenAPI](https://esi.evetech.net/meta/openapi.json) 的 3600 秒 TTL。
仍须有合法 `Date`，扣除响应年龄、`Age` 和传输耗时的保守估计，故实际剩余期限可以不足一小时。
显式缓存限制、非法日期/年龄不被兜底覆盖；联系人和其他接口不套用该策略。旧档案通过真实刷新恢复可信，
不批量改写旧获取时间。HTTP/SSE 字段、认证与事件名称不变。

管理员 ESI Gateway 观测接口的 `resolver_cache.archive` 为可选对象，包含 `mode`、
`profiles`、`hot_profiles`、`pending_names`、`background_slots`、`degraded`、
`hot_hits/hot_misses`、`database_hits/database_misses`、`refresh_success/refresh_errors`、
`late_results/storage_errors/queue_rejected` 和 `due_by_priority`。积压行包含
`priority/kind/count/oldest_due_at`（UTC 秒）；`upstream_batch_ms/database_item_ms` 为最近一次
批次耗时/每条数据库处理耗时，不是 P95。计数器进程内累计，未出现的计数项可缺省。
功能关闭时不返回 archive，不能解释为档案数为零；没有新增公开人员枚举接口。

`GET /api/v1/admin/esi-gateway` 的 `resolver_cache.archive.affiliation_refresh` 为可选的军团归属统计。
服务端与 `activity_counts` 一起约每 30 秒采样，时间戳均为 Unix 秒。旧版本或首次采样前可缺省，不能推断数值为零。

| 字段 | 含义 |
| --- | --- |
| `sampled_at` | 统计采样时间 |
| `pending` | 缺失、已过期或获取时间异常的归属档案人数。有效期取上游到期时间和获取后 1 小时的较早者。进度为有效人数除以同次采样的 `profiles`，没有档案时无百分比 |
| `last_minute` | 最新归属获取时间在 `(sampled_at - 60, sampled_at]` 内的档案人数，包含实时和后台获取，同一角色只计一次 |
| `last_at` | 已写入档案、未超过采样时间的最近一次归属获取时间。无记录时为 `null` |
| `next_due_at` | 归属队列中最早的计划到期时间，可能已到期。无任务时为 `null`。受限流、负载和实时任务影响，实际执行可能更晚 |

此统计排除姓名解析和组织名称任务。设置接口的读写字段保持不变，`background_refresh` 对应「档案后台刷新」。

管理员 `/api/v1/admin/esi-gateway` 的 `gateway`
新增可选 `transport_mode=direct|relay`。Relay 使用固定私网地址 `/health` 检查服务，
`configured=true` 表示已配置 relay，`reachable=true` 仅表示健康检查成功，不保证 ESI 上游成功。
直连返回 `configured=false, reachable=false, transport_mode=direct`，不是网关故障；旧 Gateway 返回保持兼容。
Relay 的 `health.relay` 提供可选 `requests/attempts/active/connected/busy/rejected/connect_errors/stream_errors` 计数，
单位为连接或隧道。经 Relay 发出的 ESI 请求由 Sentry 统计，见下文的 `client_metrics.endpoints`。
网关 `/health` 的 `relay` 和管理员接口的 `gateway.health.relay` 都提供隧道繁忙、请求拒绝、
上游连接失败、流传输异常四类累计次数。带 `_5m` 后缀的同名字段按单调时钟统计当前秒和此前
299 秒内的事件，进程重启后重新累计。旧网关缺失的字段表示未知，不能按零处理。
Relay 或 dual 模式在 `relay.max_tunnels` 返回当前并发上限，空闲时显式返回 `active: 0`。
管理员快照沿用 `gateway.health.relay`，仅转发正整数上限。并发占用率为 `active / max_tunnels`，
包括正在建连和转发的隧道。旧版本缺少上限时不推算占用率。
探测不携带 ESI/网关令牌、不使用本地代理、不自动重试或切换出口，响应体限 64 KiB，socket 超时 2 秒并检查读取总预算。
异常仅返回脱敏类别。管理员认证边界、公共 health 和 ESI 请求调度不变。

`/api/v1/admin/personnel-settings` 的 `organization_shadow` 新增数值字段：
`comparable`（双方均确定的有效比较）、`pending`（至少一方待确认）、`decision_different`（确定的敌我翻转）。
`compared = comparable + pending`；敌我差异率仅为 `decision_different / comparable`，有效样本为 0 时无差异率。
为兼容旧消费者，原 `compared/different/same` 和方向计数保留原义，其中 `different` 仍可能含待确认变化。
旧服务端缺少新字段时页面提示旧口径，不将原差异数冒充敌我差异。计数是进程内调用累计，非去重人数，重启清零；
这些字段仅用于观测，不改变影子模式的实际分类、配置或消息发布行为。

### 单主采集与当前状态扩展

`POST /api/v1/hostile-presence` 和 `/api/v1/ocr/snapshot` 可带 `capture`：
`session_id`、`fingerprint` 为非空字符串（最多 128 字符），`session_epoch`、`sequence` 为正的 64 位整数，
可选 `roster_quality=complete|truncated|unknown`。上述两个整数不接受布尔值；第三方须保持整数精度。
Presence 先上传，OCR 再引用同一会话/画面；旧会话、过时帧返回 `accepted:false, stale:true`，不更新权威状态。
画面指纹不变时允许较早 OCR 帧，较新 Presence 不会仅因序号增加使同画面解析失效。
`query_id` 查询仍有效，但其结果独立保存、不移动主监控或进入自动敌情。

名单缺失接管（服务端补丁，发布状态见[台账](archive/release-1.0.74.md)）：主来源连续检测到敌对，但当前画面没有非空常规 OCR
名单，持续至少 15 秒且累计至少 3 个独立采集帧时，允许完整名单备用来源接管。
时间以服务端接收为准，重复 sequence 不累计；归零、重新开始采集会话或收到当前画面的
非空名单会重置等待。仅缺少 ESI 解析结果不等同于缺少 OCR，不以 ESI 延迟触发本规则。
备用必须仍在同星系采集且计数大于 0，常规 OCR 名单非空、质量 complete、指纹匹配当前
会话画面，采集及名单接收时间均不超过 45 秒。无合格备用时保留原图标预警，不推断清空。
旧主和排在合格备用之前的不合格来源重新排队，恢复后不抢回；不拼接两台节点的名单。
客户端 1.0.77+ 将空 OCR 通过现有 `/ocr/snapshot` 的 `names:[]` 和 capture 上报，不新增质量枚举。
空名单只表示识别未成功，不能覆盖 Presence 的敌对数量或生成清空。保留启动快速重试，
之后每 5 秒重试不变画面；关闭 OCR 的客户端不强制启用 OCR。旧客户端不报空名单也能
通过有效 Presence 帧的服务端计时触发接管；query_id 手动查询不作为接管资格。

Presence 可选 `source_status=active|stopped|departed`，默认 active；停止/离开的上传计数必须是 0，
但该 0 表示停止采集，不是视觉确认清空。新客户端停监控和跨星系使用此字段；旧字段/旧客户端保持兼容。
新格式会话一旦建立，同窗口无 capture 的旧上报不再接受。字段结构错误返回 400。
同机已存在 `parent:user-<window>` Presence 时，裸 `parent` 旧监控身份不再参选主来源；
停止窗口和重启不会恢复该旧身份。父心跳仍管理子窗口，不代表父身份本身仍在监控。
本项为 2026-09-13 的兼容修复，不改变不同机器的先到先服务顺序；生产状态以部署台账为准。

Bootstrap 新增 `state_source=system_current_state|legacy`；PostgreSQL 当前快照的合成 active-intel
携带 `state_version`，metadata 增加 `system_state`、`primary_client_id`、`primary_generation`、`freshness`。
事件仍为 `alert.entered/updated/cleared`，载荷增加上述主来源与 `freshness=fresh|unknown`；事件版本仍取 `state:N` 的 N。
实时视图只返回当前有效结果；未知结果只保存在持久历史中，不返回到实时 Bootstrap/地图敌情。
SSE `alert.updated` 的 `freshness=unknown` 表示撤销实时显示，wire 人数为 0、名单为空，
不携带上次敌情；事件名、游标和持久化历史不变。消费者必须先判断 freshness，
移除该星系实时敌情及待发名单，不能把这里的 0 当成安全、不能发送来敌/清空或播放声音。
1.0.72 及旧服务端可能仍发送旧人数；新消费端同样丢弃整个未知状态，不将旧值显示为“上次”。
停止/离线节点不展示为实时监控源；同星系仍有有效备用时继续使用服务端选定结果。
`hostile_personnel` 始终为当前确认名单，不是历史累计名单；空名单与人数归零是不同状态。
读取原始 `/active-intel` 的集成者应改用 Bootstrap/SSE 当前结果，不在本地合并多个监控窗口。
JSON 存储兼容模式返回 legacy；本轮单主持久化和失败恢复以 PostgreSQL 为准。
详细规则见[星系当前状态](system-current-state.md)。

显式 direct/relay 模式的 ESI status `config.transport` 增加脱敏进程内请求/尝试/失败计数，
以及最近 300 秒、最多 1000 条样本的 `p50_ms/p95_ms/max_ms`。无样本为 null；不等于完整预警时延。
没有隐式重试或出口回退，`retries/fallbacks` 为 0；等待预算失败不计作真实上游尝试。

### 管理员人员活跃分布

`GET /api/v1/admin/esi-gateway` 的 `resolver_cache.archive` 新增可选 `activity_counts`。
五个非负整数对应下表各组，合计等于同一轮的 `profiles`。统计约每 30 秒更新。
未启用档案、首次统计未完成或服务端版本较旧时，前端隐藏色条。
`hot_profiles` 仍只代表内存缓存数量。分组不读取刷新队列，也不触发 ESI 查询。

| tier | 已建档角色的分组规则 |
| --- | --- |
| 1 | 当前在场，优先匹配角色 ID 或已确认的有效姓名 |
| 2 | 不在场，最近出现距今不超过 24 小时 |
| 3 | 超过 24 小时，至多 7 天 |
| 4 | 超过 7 天，至多 30 天 |
| 5 | 超过 30 天 |

`GET /api/v1/admin/personnel-activity?tier=2` 仅供管理员读取，影子和正式模式均可使用。
`items` 按最近出现时间降序、角色 ID 降序返回，每页最多 50 人。示例响应如下。

```json
{"items":[{"character_id":123,"name":"Example","last_seen_at":1797000000.0}],"next_cursor":null}
```

`last_seen_at` 为 Unix 秒。下一页在相同 `tier` 下将非空 `next_cursor` 原样 URL 编码后作为
`cursor` 参数传回。名单按请求时的在场状态和档案读取，人员流动时与上次统计可能略有差异。
参数错误返回 400，未登录或无权限返回 401/403，档案停用返回 409，读取失败返回 503。

### 管理员人员档案配置

`GET /api/v1/admin/personnel-settings` 返回 `{ "settings": {...} }`；
`POST` 同一路径保存配置，返回 `{ "ok": true, "settings": {...} }`。
沿用管理员权限、网页登录 CSRF 和服务密钥只读限制，不允许普通用户访问。POST 请求必须完整包含：

```json
{
  "revision": "从 GET 返回原样携带",
  "values": {
    "mode": "shadow",
    "background_refresh": true,
    "history_backfill": true,
    "background_max": 4,
    "organization_mode": "off"
  }
}
```

`mode`、`organization_mode` 只能为 `off/shadow/on`；两个开关必须是真正的 JSON 布尔值；并发上限为整数 1～4。
兼容旧版四字段 POST：省略 organization_mode 保留先前保存值，尚无保存值则 off；不是删除该配置。
缺少字段、未知字段、错误类型返回 400；配置版本过期返回 409 `settings_conflict`，重新 GET 后
确认再保存；缺少 PostgreSQL/ESI 时不能保存非 off 模式，返回 409 `personnel_settings_unavailable`。
配置管理未初始化时返回 503 `personnel_settings_unavailable`；存储失败返回 503
`personnel_settings_storage_error`，不返回数据库凭据或异常细节，需重新读取确认保存结果。
资源初始化失败返回 503 `personnel_switch_failed`，不保存配置、不切换原模式；旧任务尚未回收且
已达到退休资源上限时，重新启用返回 409 `personnel_switch_busy`，稍后重试，关闭操作仍可执行。

响应 `settings` 包含：`values`（已保存或默认配置）、`effective`（当前实例模式与调度配置）、
`revision`（不透明并发版本）、`source`（environment/database）、`restart_required`、`apply_required`、
`available`、`unavailable_reason`、`writable`。当前档案关闭时 effective 的后台开关为 false、
并发为 0，表示未启动调度，不是丢失已保存配置。模式保存后安全在线切换，无需重启；调度设置
下个周期采用，在途任务安全收尾。`restart_required` 为兼容旧调用方保留，恒为 false；
`apply_required` 表示已保存与当前实例运行配置不一致，可 GET 后使用同一 values/revision 再 POST
重试应用。GET 只读，不隐式应用配置。不是跨实例配置广播接口，也不重启服务或更改 SSE 连接。
首次写入及后续更新使用事务内比较更新，并与 `personnel.settings_changed` 审计一起提交。
初始化在状态锁外完成，准备成功且配置/审计事务提交后才发布解析器及运行时；初始化或事务失败
清理未发布资源、保留原运行模式。若提交结果不确定，重新 GET 核对，不假定保存失败。
存储配置优先于启动环境默认值。无变化保存可重试应用但不新增审计；同一旧 revision 不能覆盖后续修改。
观测 `resolver_cache.archive.scheduling` 补充当前配置的两个布尔开关和并发上限；
`background_slots` 仍表示负载调度后的容量，不表示配置上限或即时在途请求数。

可选 `settings.organization_shadow` 为本进程按调用累计的声望符号比较计数：`compared`、`same`、
`different` 及方向计数；不包含姓名/ID/联系人内容。不是按人去重统计，也不包含旧规则阈值与白名单的
完整分类差异。组织模式切换使用现有配置事务和解析器代数隔离，不新增 SSE 事件种类。
档案 `due_by_priority` 全量统计最多约每 30 秒更新，调度资格使用独立索引查询，不等待统计更新。

Gateway 新传输模式另见[部署说明](server-operations.md#受保护的-esi-转发切换)。CONNECT 仅允许
精确 `esi.evetech.net:443`，沿用来源白名单和 Gateway Bearer；不接受任意目标、请求体或 Transfer-Encoding。
成功后仅双向转发 TLS 字节，不使用 JSON envelope，ESI 的响应状态/缓存/Retry-After 头保持端到端原样。
目标错误 400、鉴权失败 401/403、隧道容量满 503 + Retry-After: 5、目标连接失败 502。
relay 模式旧 JSON 路由返回 410；`/health` 保留并增加 transport_mode。默认 legacy 行为不变。

默认地址为 `http://127.0.0.1:8765`。桌面客户端和工作台主要使用 `/api/v1`；旧
`/api/*` 兼容路由仍存在，新接入应优先使用 v1。历史告警可通过 `/api/v1/alert-history` 读取。

第三方实时接入的最小示例和断线处理见[预警消息 API 接入指南](alert-api.md)。客户端
按需 OCR 查询的命令下发与 `query_id` 约定见[客户端对接文档](../client/docs/on-demand-ocr-query.md)。

## 认证

桌面客户端和服务账号使用：

```http
Authorization: Bearer eve_xxx
```

网页登录使用会话 Cookie；所有 POST、PUT、DELETE 请求还需携带登录响应或
`GET /api/v1/auth/me` 返回的 `X-CSRF-Token`。

只读服务密钥可访问 `/api/v1/bootstrap`、`/api/v1/events`、
`/api/v1/alert-history`、`/api/v1/hostile-waves`、
`/api/v1/integrations/hostile-systems`，以及按需 OCR 查询的创建和结果接口。
`POST /api/v1/ocr/query` 是唯一允许的有界命令写入例外；它不直接修改持久化情报。

SeAT 密钥管理使用独立的服务端 Bearer Token，不接受网页登录会话或普通 API 密钥。
配置 `EVE_SENTRY_SERVER_SEAT_INTEGRATION_TOKEN`（至少 32 个字符）后才启用；未配置时接口
返回 `503`、`seat_integration_disabled`。真实令牌不进入仓库、响应或日志。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/v1/integrations/seat/keys` | 保存 Seat 已生成的密钥投影（`operation_id`、`key_id`、`account_id`、`key_prefix`、`key_hash`、`permissions`、`protocol_version`）；响应不含明文 |
| `DELETE` | `/api/v1/integrations/seat/keys/{key_id}` | 幂等吊销 Seat 密钥；未知 ID 返回 `404`、`seat_key_not_found` |
| `PUT` | `/api/v1/integrations/seat/account-nicknames` | 按账号 ID 批量更新 SeAT 昵称，成功返回 `200 {"ok":true}` |
| `GET` | `/api/v1/integrations/seat/auth-check` | 检查 SeAT 服务令牌鉴权。有效令牌返回 `200 {"ok":true}`，接入启用时匿名或无效令牌返回 `401`，接入关闭时返回 `503`。匿名鉴权探针使用此路径并预期 `401`。检查结果写入 HTTP 访问日志。 |

昵称同步使用同一 SeAT 服务端令牌。请求示例为 `{"accounts":[{"account_id":"<SeAT 账号 ID>","nickname":"阿蓝"}]}`。每批最多 200 个账号，昵称最多 64 个字符。空昵称清除旧值，遗漏的账号保留原值。Sentry 只为已签发过 SeAT 密钥的账号保存昵称。管理台按昵称显示用户和设备归属，缺少昵称时显示 `seat:<account_id>`。鉴权、密钥和计费归属始终使用稳定 ID。

创建/吊销分别写入 `auth_audit_log`；审计只记录调用方 IP、请求 ID、密钥 ID、权限/原因和
时间。相同 `operation_id` 配不同请求返回 `409`、`operation_conflict`。监控贡献事实已支持主节点
区间记录和 Seat 只读对账；服务端不计算果壳币金额，监控奖励发放仍由 Seat 灰度开关控制。
预警扣费和跨项目自动结算仍默认关闭，完整契约见[SeAT 接入与结算](seat-integration.md)。

### SeAT 预警时间上报协议（认证心跳在线时长，默认关闭）

服务端启动参数 `--allow-alert-consumption` 只作为首次启动时的默认值；运行中的门禁保存在
`seat_integration_settings`，由 Seat 管理员收费开关通过服务令牌同步。Sentry 不接收余额、不计算币额，
也不直接写平台账本。新收费只依据服务端接收的相邻认证客户端心跳在线区间，Seat 按小时价格结算。

当前合同只有收费门禁、监控贡献和认证客户端在线区间；事件、投递、ACK、授权和释放/退款接口已移除。
新的收费来源只有 `client-usage` 在线区间，Seat 在本地完成果壳币结算。Sentry 只按认证客户端明确选择的中心星系生成每个 `system_id` 一条记录；同账号的其他监控源和地图邻居不能成为收费依据。旧区间保持原样，不进行猜测回填。

客户端 1.0.78 起在 `POST /api/v1/clients/heartbeats` 的 `details` 中携带：

```json
{"connection_id":"client-session-id","alert_scope":{"version":1,"revision":"unique-selection-id","systems":[{"name":"R-YWID","id":30003631}]}}
```

`systems` 仅包含所勾选账号所在的中心星系，最多 128 项；同一星系的多个账号去重。`name`、`id` 至少提供一个，名称按完整字符串忽略大小写匹配配置地图，ID 必须属于配置地图；同时提供时必须一致。任一项未知或非法使整个范围不可计费。服务端不调用外部解析或使用监控贡献猜测选择。`revision` 是 1–128 字符的非空字符串，每次中心集合变化、账号跳星系或新建连接都应更换，包括 A→B→A。

只有相邻心跳的认证账号/密钥、非空 `connection_id`、范围 revision 和规范星系集合均相同时才生成用量。跨选择或连接切换的区间不计费。缺失范围、空选择或旧版本客户端继续可用，但不产生新收费证据，也不回退到全部监控星系；升级后从新的稳定心跳边界开始计量，不追补此前时长。导出字段、游标、`client-heartbeat.v1` 和已有幂等键不变，Seat 无需变更消费字段。

监控节点只上报星系名时，新监控贡献的 `system_id` 由服务端配置地图按完整名称（忽略大小写）解析；不会调用外部接口或猜测未知名称，也不会改写历史贡献。消费方不能将缺少有效星系 ID 的新证据当成一个已知星系收费；应保留证据并停止该区间的新结算，已结算记录仍按原幂等键重放。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/v1/integrations/seat/alert-consumption` | 读取当前持久化预警消费门禁；仅接受 Seat 集成 Bearer Token |
| `PUT` | `/api/v1/integrations/seat/alert-consumption` | Seat 同步收费开关，JSON 为 `{"enabled":true|false}`；幂等返回当前状态 |
| `GET` | `/api/v1/integrations/seat/monitor-contributions?after={cursor}&limit={n}` | 读取服务端确认的主节点监控区间及游标水位 |
| `GET` | `/api/v1/integrations/seat/client-usage?after={cursor}&limit={n}` | 读取认证客户端相邻有效心跳在线区间及游标水位；同一稳定范围选择多个中心星系时按 `system_id` 拆成多条幂等记录 |

同一客户端、账号和星系的重复区间由 Seat 幂等处理；监控奖励也只使用服务端确认的主节点贡献区间。
### SeAT 业务认证（M1）

`EVE_SENTRY_SERVER_SEAT_AUTH_MODE=off|enforce` 与上面的生命周期服务令牌相互独立，默认关闭。
`off` 仅表示 Seat 集成未启用，不能把旧客户端 key 当成客户端凭据。SeAT 生成的明文密钥只在平台侧保存；Sentry 通过哈希匹配
`seat_integration_keys`，再检查密钥状态、Seat `account_id` 和接口权限。Sentry 为请求建立
稳定的 `seat:{account_id}` principal，不要求 `auth_users` 或 `auth_external_accounts` 绑定。
旧 desktop/service key 仅用于管理或迁移，访问客户端白名单返回
`403 seat_client_key_required`。

启用 `enforce` 后，SeAT principal 的路径白名单如下：

| 权限 | 允许的请求 |
| --- | --- |
| `monitor` | `GET /api/v1/bootstrap`、`/map`、`/map/neighborhood`；`POST /api/v1/clients/heartbeats`、`/hostile-presence`、`/ocr/query`（含结果路径）、`/ocr/snapshot`、`/reports`、`/observations` |
| `alert` | `GET /api/v1/bootstrap`、`/map`、`/map/neighborhood`、`/active-intel`、`/alert-history`、`/hostile-waves`、`/integrations/hostile-systems`、`/events` |

未列路径（包括认证、个人、管理员和未知路径）稳定返回 `403 seat_permission_denied`。
普通 `desktop`/`service_readonly` key 不经过 Seat 账号校验，仅保留认证、吊销和迁移管理用途，
访问客户端白名单时返回 `403 seat_client_key_required`。

内嵌 QQ 机器人通过进程内接口读取预警事件和状态，创建及读取按需 OCR 查询。
生产启用鉴权时，HTTP 上的 bootstrap、SSE 和 OCR 接口统一按现有会话或密钥权限鉴权，
包括本机和经反向代理的请求。

## 公共接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/livez` | 进程存活探针，不访问外部依赖 |
| `GET` | `/api/readyz` | 存储就绪探针，未就绪时返回 `503` |
| `GET` | `/api/health` | 已脱敏的服务、存储、地图、ESI 和事件流状态 |
| `POST` | `/api/v1/auth/login` | 平台账号密码登录 |

所有 HTTP 响应都包含 `X-Request-ID`，可用于关联服务端访问日志。可信的本机反向代理
可以传入最长 64 个字符、仅含字母、数字、点、下划线和连字符的请求 ID；其他来源由
服务端重新生成。`/api/health` 的 `events.sse.active_connections` 给出当前 SSE 连接数。

`events.sse.max_connections` 是单进程的 SSE 响应数上限，由 `EVE_SENTRY_MAX_SSE_CONNECTIONS`
设置，默认 256，非正整数或无效值回退到默认值。新旧事件入口与零超时快照共用名额。
达到上限，或 PostgreSQL 状态写入队列有请求等待至少 250 毫秒时，新订阅会在 SSE 响应头发出前
返回 HTTP 503、`Retry-After: 3` 和空正文。此时保留已确认的游标，至少等待 3 秒再试。
已建立的事件流、上报、心跳和就绪检查不受此准入规则限制。`rejected_capacity` 和
`rejected_write_queue` 分别统计本进程因容量和写入积压推迟的请求数，同时满足时只计容量。

PostgreSQL 的 `storage.write_queue` 只统计当前服务进程的状态写入队列，不含连接池和其他 SQL。
`waiting`、`in_flight`、`oldest_wait_ms` 表示等待数、正在写入数、最久等待毫秒数。
`peak_waiting` 和 `slow_waits` 统计本次启动后的排队峰值和取得写入资格前等待至少 250 毫秒的次数。
`sample_count` 是最近最多 512 次完成的写入尝试数，包含失败后释放的写入。
`p95_wait_ms`、`p99_wait_ms` 统计取号到开始写入，`p95_write_ms`、`p99_write_ms` 统计持有写入资格的时长。
单位均为毫秒，没有样本时分位数为 `null`。
公开健康响应中的 `clients` 只包含数量、类型、状态和最近上报时间等聚合值；客户端 ID、
主机名、角色名、星系和心跳详情只在受保护的客户端管理接口中返回。

## 账号与管理

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/v1/auth/me` | 当前用户。浏览器会话包含 `user.status` 和 `user.csrf_token` |
| `POST` | `/api/v1/auth/logout` | 退出登录 |
| `POST` | `/api/v1/auth/password` | 管理员修改自己的登录密码，新密码至少 10 个字符 |
| `GET` | `/api/v1/me/keys` | 列出本人密钥。独立版登录会话的 `local_issuance` 为 `true` |
| `POST` | `/api/v1/me/keys` | 独立版签发或更新本人设备密钥 |
| `DELETE` | `/api/v1/me/keys/{id}` | 吊销本地设备密钥或历史管理密钥。Seat key 返回 `410 seat_key_management_required` |
| `POST` | `/api/v1/me/keys/{id}/enable` | 重新启用手动吊销的本地或历史密钥。Seat key 返回 `410 seat_key_management_required` |
| `DELETE` | `/api/v1/me/keys/{id}/record` | 删除已吊销的本地或历史密钥记录。Seat key 返回 `410 seat_key_management_required` |
| `GET/POST` | `/api/v1/admin/users` | 用户列表和创建用户。独立版创建用户时自动签发设备密钥 |
| `POST` | `/api/v1/admin/users/{id}/profile` | 修改平台用户的用户名和备注 |
| `GET` | `/api/v1/admin/clients` | 管理员读取包含归属信息的完整客户端心跳和状态 |
| `GET/POST` | `/api/v1/admin/bot-integrations` | 管理员登录会话读取通知插件、保存接入配置及启停 |
| `GET` | `/api/v1/admin/esi-gateway` | ESI Gateway 健康和客户端指标（管理员） |
| `GET/POST` | `/api/v1/admin/esi-gateway/settings` | 读取或验证并保存 ESI 网关接入配置 |
| `POST` | `/api/v1/admin/esi-gateway/test` | 测试当前网关鉴权 |
| `POST` | `/api/v1/admin/users/{id}/status` | 启用或禁用用户 |
| `POST` | `/api/v1/admin/users/{id}/reset-password` | 重置管理员密码 |
| `DELETE` | `/api/v1/admin/users/{id}` | 删除用户 |
| `POST` | `/api/v1/admin/users/{id}/keys` | 独立版管理员为指定用户签发或更新设备密钥 |
| `POST` | `/api/v1/admin/users/{id}/keys/copy` | 管理员复制启用账号当前有效的独立版密钥 |
| `POST` | `/api/v1/admin/users/{id}/service-keys` | 已下线，返回 `410 seat_key_management_required` |
| `GET` | `/api/v1/admin/audit` | 审计日志 |

修改用户资料需要管理员登录会话和 `X-CSRF-Token`。请求包含 `username` 和 `display_name` 两个字符串，
分别对应登录用户名和备注。用户名去掉首尾空格后须为 3 至 64 个字符，按大小写不敏感方式查重，
重名返回 `409 username_exists`。传空字符串可清除备注。成功返回 `{"ok":true,"user":{...}}`，
响应中的 `user_id` 标识所修改的用户。改名后使用新用户名和原密码登录。

BOT 接口返回 `platforms` 列表，每个条目提供 `id`、`title`、`enabled`、`running`、
`credentials_configured`、`editable`、`revision`、`configuration_error` 和 `fields`。
字段描述含 `key`、`label`、`secret`、`configured`、`max_length`。仅非密钥字段返回 `value`。
`running` 表示读取时机器人线程存活，平台鉴权及消息送达状态需另行确认。

管理员通过带 CSRF 令牌的 POST 提交 `{id,revision,enabled,fields}`。
QQ 的 `id` 为 `qq`，接入字段为 `app_id`、`app_secret`、`database_url` 和 `redis_url`。
省略字段或将密钥字段留空会保留现有值。未知插件返回 404，版本已更新返回 409，
配置存储不可用或机器人仍在停止时返回 503。保存成功返回与 GET 一致的状态列表。
新的数据库或 Redis 地址使用相应协议，主机限本机或服务端启动配置中已有的对应主机，不支持查询参数。

飞书的 `id` 为 `feishu`，接入字段为 `webhook_url` 和可选的 `signing_secret`，
只接受飞书开放平台的 HTTPS 群机器人地址。签名密钥提交 `null` 会移除原配置。
飞书状态可包含 `delivery_failed`，表示最近一次尝试的投递结果。
飞书在 PostgreSQL 持久事件存储下发送来敌、敌对事件和清空。修改配置会从当时的最新事件序号开始，
服务重启后从此配置已确认的序号继续处理，只尝试投递最近 60 秒内的事件。
限流、可重试错误或消息过期后，恢复消费时按星系对比已提交的状态版本。已被更新状态取代的事件不再补发。正常投递保留连续状态变化。

飞书平台可返回 `event_delivery`。这是从升级起累计的事件统计，与按提交次数计算的 `delivery_stats` 分开。暂时读不到时返回 `null`，旧版本可以省略。只记录数量，不保存额外的消息正文或收件人。

| 字段 | 含义 |
| --- | --- |
| `total` | 已处理完成的可通知事件数，等于下列四类结果之和。尚在重试的事件未结算。 |
| `delivered` | 平台接受的事件数。一次事件即使重试多次也只计一次。 |
| `expired` | 已超过 60 秒窗口或时间戳无效，无法安全投递。 |
| `rejected` | 平台明确拒绝，结束本次事件的投递。 |
| `superseded` | 恢复时同一星系已有更新的状态版本。 |
| `oldest_pending_seconds` | 消费线程当前最早待处理事件的等待秒数。空闲或没有可用时间戳时为 `null`。 |

事件覆盖率为 `delivered / total`，无已结算事件时显示“—”。游标和事件结果同事务保存。平台提交与数据库写入仍为两个操作，进程在两者之间崩溃时存在重复提交的可能。

QQ 和飞书的平台快照保留 `delivery_stats`，例如 `{"success":128,"failed":3}`。
每次向单个群实际提交消息后，根据平台响应分别累计成功或失败。重试和格式降级再次提交时分别累计。
QQ 的群回复及分析报告也计入。QQ 按 App ID 在配置的 Redis 中累计，飞书在 Sentry 数据库中累计。
获取令牌、上传图片、限流拦截和等待重试均不算提交。成功指平台接受请求，不能据此判断群成员是否已读。

`delivery_metrics` 是可选的分时统计对象。旧客户端可忽略，新客户端遇到字段缺失或 `null` 时显示暂无分时记录。
时间戳均为 Unix 秒，日期按 Asia/Shanghai 划分。

| 字段 | 含义 |
|---|---|
| `started_at` | 首次记录分时指标的时间。升级前累计数据不会分摊到历史小时 |
| `hourly` | 按时间升序排列的 24 个整点桶，含当前未结束的小时。每项包含整点 `at`、`success` 和 `failed`。采集开始前两项计数为 `null`，采集开始后没有记录的小时为 0 |
| `today` | 北京时间当天零点以来的成功和失败次数之和。刚开始采集时仅覆盖已记录的时段 |
| `sample_count`、`avg_latency_ms` | 上述 24 个小时内的提交总次数和平均请求耗时（毫秒），含失败请求，不含排队等待。无样本时平均耗时为 `null` |
| `retries` | 同一窗口内可识别的实际重试提交次数，已包含在提交总数中 |
| `consecutive_failures` | 最新连续失败次数，跨小时累计，成功后归零 |
| `last_attempt_at`、`last_failure_at`、`last_error` | 最后提交和最近失败时间、最近错误类别。无失败时后两项为 `null`。错误类别限定为 `rate_limited`、`rejected`、`transport` 或 `send_failed` |

QQ 仅对能关联到同一应用、群和事件或回复的再次提交计重试。失败标识使用摘要，保留一小时，成功后清除。
飞书按当前消费进程中同一事件序号的再次提交计重试。两者均不因统计写入失败而重新投递。
QQ 的 `delivery_failed` 反映最后一次已记录的提交失败，`runtime_error` 为脱敏运行异常分类或 `null`。
飞书的 `delivery_failed` 还可能指示事件读取异常。统计不返回消息、收件人、原始异常或凭据。

QQ 自定义 Redis ACL 需允许对 `qq:delivery-stats:*` 使用 `HINCRBY`、`HMGET`、`HSET`、`HSETNX`、`EXISTS`、`SET`、`DEL`、`EXPIRE` 以及事务命令 `MULTI`、`EXEC`。
小时键保留 25 小时，飞书按平台保留最近 24 个小时桶。统计写入失败可能导致少计，读取不可用时对应统计为 `null`。

### Web 管理员配置 ESI 网关

设置和测试接口要求管理员登录会话。POST 需要 `X-CSRF-Token`。读取与保存返回
`settings`，包含 `url`、`token_configured`、`revision`、`allowed_urls` 和 `editable`。
保存提交 `url`、`revision` 和可选的 `token`。地址保持不变时可省略令牌；
更换地址须同时填写令牌。配置已被更新返回 409，连接或鉴权失败返回 502，均保留原配置。
测试接口返回 `{"ok":true}`，不会保存配置。读取、保存和测试均不返回令牌原文。

### Web 管理员切换 SeAT 接入

`GET /api/v1/admin/seat-integration` 和 `POST /api/v1/admin/seat-integration`
仅接受本地管理员登录会话。POST 需要 `X-CSRF-Token`，提交
`{"enabled":true,"revision":0}`。返回 `settings` 对象，包含 `enabled`、
`local_issuance`、`revision`、`token_configured`、`token_copy_available`、`editable`
及 `last_authenticated_at`。最后一个字段为当前进程最近一次成功验证 SeAT 服务令牌的
UTC 时间，没有记录时为 `null`。`token_copy_available` 表示管理员可复制原令牌，
只有历史令牌的哈希时为 `false`。设置读接口只提供令牌的状态。

POST 可提交 `{"generate_service_token":true,"revision":0}` 生成并保存新令牌，或提交
`{"service_token":"…","revision":0}` 保存已有令牌。生成请求的响应在
`settings` 同级返回 `service_token`。新版管理页附加 `"return_service_token":false`，
只在管理员点击复制时请求原值。手工输入的令牌不回显。保存后的令牌优先于启动环境变量。
网页更新时，令牌校验哈希和加密副本在同一事务中保存。失败返回 `503 seat_token_save_failed`，
继续使用原令牌和原配置版本。

`POST /api/v1/admin/seat-integration/copy-token` 要求本地管理员登录会话和
`X-CSRF-Token`，使用 `Cache-Control: no-store` 返回 `{"service_token":"…"}`。
复制返回当前生效的令牌，记录管理员审计事件，配置版本保持原值。旧部署只有哈希时，Sentry
在 SeAT 下次成功鉴权时恢复可复制的令牌。恢复前返回 `409 seat_token_copy_pending`，
未配置令牌返回 `409 seat_token_required`。

`GET /api/v1/admin/seat-integration/activity` 仅接受管理员登录会话，返回
`{"activity":[{"id":"…","action":"seat_key.created","created_at":"…","actor_name":null,"account_name":"演示飞行员"}]}`，响应禁止缓存。
管理员操作的 `actor_name` 为本地登录名。SeAT 服务签发或撤销密钥时，`account_name`
为对应账号的同步昵称，没有昵称时使用 `seat:<account_id>`。无法核对归属的历史记录返回 `null`。
最多返回最近 20 条，按 UTC 时间及记录 ID 倒序排列。操作包括启用或关闭接入
（`seat.integration.enabled`、`seat.integration.disabled`）、更新或复制服务令牌
（`seat.integration.token_updated`、`seat.integration.token_copy`）以及 SeAT 签发或撤销客户端密钥
（`seat_key.created`、`seat_key.revoked`）。设置变更与操作记录同时落库；该版本之前的设置变更没有补录。

成功切换后保存的模式覆盖启动默认值。版本冲突返回 `409 seat_settings_conflict`，
缺少启用所需的服务令牌时返回 `409 seat_token_required`。关闭后 SeAT 服务接口返回
`503 seat_integration_disabled`，SeAT 客户端密钥无法重新鉴权，既有连接随授权检查退出。

`GET /api/v1/admin/seat-integration/usage` 仅接受管理员登录会话，返回
最近写入的 20 条有效预警使用区间，响应禁止缓存。

```json
{"usage":[{"id":"interval-01","account_name":"北辰","system_id":"30000111","system_name":null,"started_at":"2026-12-05T10:00:00Z","ended_at":"2026-12-05T10:00:17Z","duration_seconds":17}]}
```

每条记录对应一个已归属星系。`started_at` 和 `ended_at` 为实际使用时段，
`duration_seconds` 为 Sentry 保存的有效秒数。记录按写入时间和 ID 倒序返回。
账号优先显示 SeAT 昵称，缺省为 `seat:<账号 ID>`。服务端地图没有对应名称时，
`system_name` 为 `null`。成功查询且无记录时返回 `{"usage":[]}`，存储不可用时返回 HTTP 503。

`GET /api/v1/admin/seat-integration/errors` 仅接受管理员登录会话，返回最近 20 条 SeAT 请求异常。
`created_at` 为服务端 UTC 时间；`operation` 和 `reason` 为预定义的中文描述。
`account_name` 显示可核实的账号，未确认身份时为 `null`。响应禁止缓存。

```json
{"errors":[{"id":"…","created_at":"2026-12-06T08:30:00Z","operation":"保存接入设置","reason":"设置版本冲突，请刷新后重试","account_name":"admin"}]}
```

该记录从本版本启用时开始采集。数据库保留最近 100 条；同一服务实例上，同一操作的未认证失败每 60 秒最多记录一次。
读取异常日志本身不会产生异常日志。响应不包含请求正文、凭据或异常堆栈。

### 独立版设备密钥

独立版的 `POST /api/v1/admin/users` 在同一事务中创建用户和设备密钥。创建响应返回用户资料。
管理员可通过下述复制接口读取当前密钥。未签发密钥的已有用户仍可以从账号设置首次签发。

独立版单独签发设备密钥使用登录会话和 `X-CSRF-Token`。提交 `{"name":"监控机"}`，
成功返回 HTTP 201 和 `{"key": {..., "key_type":"local_client", "secret":"eve_..."}}`。
每个独立版账号同时最多有一把有效设备密钥。已有有效密钥时，再签发或启用另一把
返回 HTTP 409 和 `local_client_key_exists`。使用上述本人或管理员签发接口，提交
`{"name":"监控机","replace_key_id":"当前有效密钥 ID"}` 可以更新密钥。新密钥生效时旧密钥
立即失效，请把新密钥填入客户端。指定的旧密钥已经变更时返回 HTTP 409 和
`local_client_key_changed`。

管理员可用登录会话和 `X-CSRF-Token` 请求复制接口。无需请求体，成功返回
`{"secret":"eve_..."}`，响应包含 `Cache-Control: no-store`，操作写入 `api_key.copied` 审计。
旧密钥若还没有加密副本，复制接口返回 `409 local_client_key_copy_pending`，客户端下次成功鉴权后即可复制。
密钥列表继续只返回前缀和状态。SeAT 版的签发和复制请求返回 `410 seat_key_management_required`。

客户端使用对应版本签发的 Bearer 密钥访问监控和预警接口。`GET /api/v1/auth/me`
用于只读验钥，返回客户端身份。独立版服务端按本地账号区分客户端运行时 ID，按需 OCR
任务仍向客户端返回其原始目标 ID。设备密钥不能访问 Web 管理、签发和 SeAT 结算接口。

## 监控与事件

第三方程序接收预警时，优先阅读[预警消息 API 接入指南](alert-api.md)。该指南包含客户端
密钥要求、SSE 事件类型、断线续传、轮询接口和可运行示例。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/v1/hostile-presence` | 立即上传当前红色敌对图标数量，`0` 表示清空 |
| `POST` | `/api/v1/ocr/snapshot` | 上传完整 OCR 文本名单；可携带按需查询 `query_id`，不携带或改变 Presence 敌对人数 |
| `POST` | `/api/v1/ocr/query` | 请求父 detector 心跳在线且已标记监控的目标执行一次独立 OCR（服务密钥可调用） |
| `GET` | `/api/v1/ocr/query/{query_id}` | 查询独立 OCR 请求的聚合结果 |
| `POST` | `/api/v1/clients/heartbeats` | 上传客户端状态、窗口目标和最近异常 |
| `POST` | `/api/v1/client/identity-check`、`/api/v1/client/identity-checks` | 旧客户端兼容空操作；返回已确认，不读取 EVE 身份或创建任务 |

### Seat 监控贡献（`primary-presence.v1`）

哨兵为每个星系选择一个连续驻留时间最早的主节点（`primary_generation`）。只有主节点相邻、
由服务端接收的 Presence 帧形成监控贡献区间；敌对数量为 0 仍然有效。主节点交接从新节点
首次被服务端确认后开始，备用节点重叠期间不重复计时；服务端确认间隔超过 45 秒时不生成区间。
每条状态事件同时携带 `primary_client_id`、`primary_account_id`、`primary_key_id` 和可选的
`primary_character_id`（仅可信服务端角色映射可填充），供星图、预警端和机器人追踪同一权威来源。客户端不能上传累计秒数或修改
`primary_generation`。Seat 通过
`GET /api/v1/integrations/seat/monitor-contributions?after={cursor}&limit={n}` 读取事实，并
自行按 `sentry_monitor` 规则、费率快照、每日上限和账号归属结算；Sentry 不接收余额，也不直接写币账。
| `GET` | `/api/v1/clients` | 在线客户端和聚合状态 |
| `GET` | `/api/v1/active-intel` | 当前实时情报 |
| `GET` | `/api/v1/alert-history` | 按时间分页读取报表告警历史；生产 PostgreSQL 使用独立历史路径 |
| `GET` | `/api/v1/hostile-waves` | 按“出现至清空”记录的敌对星系波次 |
| `GET` | `/api/v1/bootstrap` | Web 和机器人使用的完整初始快照；包含 `clients`、规范化的 `monitoring_nodes` 及其版本 |
| `GET` | `/api/v1/events` | SSE 实时事件流 |
| `GET` | `/api/v1/integrations/hostile-systems` | 第三方软件读取当前存在敌对的星系 |
| `GET` | `/api/v1/alerts` | 当前敌对告警 |
| `GET` | `/api/v1/alerts/{id}` | 单条告警详情 |
| `GET/POST` | `/api/v1/reports` | 历史上报读取和写入 |
| `GET/POST` | `/api/v1/observations` | 规范化观察记录读取和写入 |
| `POST` | `/api/v1/channel-lines` | 独立频道客户端上传日志行 |

### 客户端心跳与采集状态

`client_id` 是客户端本地生成的运行时实例标识，不是账号或计费主键。服务端会把认证
Seat principal 的 `account_id`、`key_id` 与 `client_id` 组合成来源范围；同一账号可以同时
运行多个客户端，各实例按自己的 `client_id` 上报。若旧心跳已停止或超过失活阈值，新的
认证实例可以接管同名运行时 ID；活跃期间则仍拒绝不同账号抢占，避免两个进程互相覆盖。

Windows 客户端为每个安装生成并保存 UUID，监控端、预警端和频道端分别以类型前缀加 UUID
生成稳定 ID。管理接口对同一客户端 ID 只返回最新心跳，同一账号的原始 ID 和带独立版账号前缀的
等价 ID 也合并为一条。列表总数、状态统计和密钥关联按去重后的记录计算。主机名只用于展示，
同名设备只要 ID 不同就分别保留，服务端重启时按存储中的客户端 ID 加载。

检测客户端心跳的 `details.targets` 会在窗口采集状态已确定时包含
`capture_online` 和 `capture_failure_count`；`capture_online=false` 表示该 EVE 窗口已
关闭或后台画面连续不可用，并会把归一化监控节点状态强制设为 `offline`。该目标仍属于父
客户端心跳和 `monitoring_nodes`，直到父心跳年龄进入 `removed`；采集恢复后客户端会立即
发送新的心跳。无法归一化星系名称的目标不会出现在监控节点集合中。

### Presence

`POST /api/v1/hostile-presence` 的请求体包含 `client_id`、`source_instance`、
`system_name`、`hostile_icon_count`，并可带 `system_id`、`seen_at`、`snapshot_id`、
`sequence`、`captured_at`、`presence_version` 和 `presence_state_id`。该接口只维护当前
星系数量状态，不创建虚假人员报告。`presence_version` 与 `presence_state_id` 用于幂等
对账：旧版本不会覆盖新状态，重复版本可成功确认但不重写状态。实时敌对人数只能由直接
Presence 上报或 heartbeat 中携带的同版本 Presence 对账状态改变；OCR 不能改变人数。

### OCR 快照

`POST /api/v1/ocr/snapshot` 的请求体包含 `client_id`、`source_instance`、`system_name` 和
完整 OCR 文本数组 `names`，可带 `system_id`、`seen_at`、`confidence`、`snapshot_id`、
`sequence`、`captured_at` 和 `query_id`。OCR 请求不得发送 `hostile_icon_count`，也不得用于
创建、续期、清除或覆盖 Presence。客户端方法仍接受的 `hostile_icon_count`、
`ocr_candidates` 和 `hostile_icons` 是废弃的兼容参数，序列化前会被移除。服务端对每个
文本独立请求 ESI，按 standing、军团/联盟和白名单生成敌对、友军或未解析状态。
`query_id` 标记一次性按需 OCR 查询；空 `names` 仍是有效查询结果。

`POST /api/v1/ocr/query` 用于一次性查询当前监控目标的本地名单。服务端选择父 detector
heartbeat 仍在线、且 `monitoring=true` 的目标；当前不会再按单目标 `capture_online` 过滤，
所以 `capture_online=false` 的目标仍可能计入 `expected_clients`，但无法返回结果。请求体支持
可选 `system_name`；传入时按星系名称大小写不敏感精确匹配目标，未找到时返回 `409`；未传时
查询全部符合条件的目标。服务端返回 `query_id` 后，会在后续客户端心跳响应中下发
`ocr_query` 命令；客户端执行一次全帧 OCR，并在上传中携带相同的 `query_id`。调用方通过
`GET /api/v1/ocr/query/{query_id}` 轮询，
直到 `status` 为 `completed` 或 `timed_out`。请求体可携带 `name`、`corporation` 或
`alliance` 过滤条件；过滤仍以服务端识别结果为准。服务端会在目标上传结果前的后续心跳中
重试下发同一命令，客户端必须按 `query_id` 幂等去重；目标客户端 ID 与父 detector
heartbeat ID 均可用于领取命令。

```json
{
  "system_name": "S-KSWL",
  "name": "Alice",
  "timeout_seconds": 30
}
```

`name`、`corporation` 和 `alliance` 只是服务端结果筛选条件；客户端始终上传本次完整原始
名单。`system_name` 是命令目标选择条件，并会出现在创建响应、心跳命令和聚合状态中。

`GET /api/v1/admin/esi-gateway` 返回 Gateway 的运行摘要、业务缓存和进程内远端调用指标。
`resolver_cache.personnel` 按收到的新 OCR 人员逐个统计 `lookups`、`hits`、`misses`、
`hit_rate`，是人员名单缓存命中率的主口径，并区分新鲜、过期和负缓存命中；`namespaces`
提供底层名称、角色、军团、联盟和星系资料缓存以及有效/过期条目。一次包含多个未缓存名称的
Gateway 批量请求仍只算一次远端请求。
Gateway 的 `requests` 是总请求数，`upstream_requests` 是实际访问 ESI 的次数，
`cache_hits`、`cache_misses` 和 `cache_hit_rate` 使用同一总请求口径；`request_rate_per_second`
为最近 60 秒请求率，`endpoints` 提供端点级拆分。`client_metrics` 同样包含 `totals`、
`endpoints` 和兼容保留的 `counts`/`durations_ms`。

Relay 模式的 `client_metrics.endpoints` 以固定操作名为键，例如 `get_character`、
`get_corporation` 和 `get_character_contacts`。每行的 `requests` 累计该端点实际发起的 HTTP 调用，
包含发送后失败的尝试。不同 ID 或搜索参数汇总到同一端点，分页逐次计数。连接池、限流预算或地址校验
在发送前拒绝的调用不计入。每个端点的 `p95_ms` 按最近 300 秒内至多 1000 个实际尝试的耗时计算，
从开始发送计至读取结束或失败。窗口内没有样本时返回 `null`，累计次数继续保留。
计数自 Sentry 进程启动开始，没有调用记录时返回空对象。旧版本可缺少此字段。

Relay 另提供顶层 `transport_metrics`，直连客户端在缺少端点明细时也提供该字段。其中
`requests`、`attempts`、`success` 和 `final_errors` 分别是本进程的逻辑请求数、实际尝试数、
成功数（HTTP 200–399）和最终失败数。`sample_count` 与 `p95_ms` 使用最近 300 秒内最多
1000 个请求的延迟样本，无样本时分别返回 `0` 和 `null`。旧业务网关省略该字段。

Relay 模式的管理员快照还提供两个可选对象。读取快照不会触发 Jita 探测。

- `gateway.rate_limits` 的 `http_420`、`http_429` 分别统计共享请求池收到的限流响应。
  `operations` 按固定操作名统计触发限流的次数，包含 `probe` 和 `other`，不记录路径、ID 或参数。
  `cooldown_blocks` 只统计因冷却超过剩余请求预算而未发出的业务请求，
  `blocked_operations` 按实际被拦截的操作名拆分。
  `remaining_seconds` 是快照时的剩余秒数，冷却至少 300 秒，优先遵循更长的 Retry-After。
- `gateway.probe` 在服务启动后约 10 秒开始探测，每轮结束至少 300 秒后再请求一次。
  使用现有 Relay、连接池和速率预算读取 Jita（30000142），请求预算 5 秒，无备用线路。
  冷却时暂停并保留上次结果，资源繁忙时跳过并在 15 秒后再次检查预算。
  `status` 为 `pending`、`busy`、`ok`、`transport`、`upstream_http`、`rate_limited`、
  `invalid_response` 或 `internal`。`checked_at` 为最近检查的 UTC 时间，`elapsed_ms` 为耗时。
  `attempts`、`successes` 按当前配置累计，跳过不计入分母。切换网关后清空探测结果。
  探测不计入业务请求量或延迟，建立隧道仍计入网关连接统计。探测结果不参与服务就绪判定。
  首次计入探测后可返回 `consecutive_failures`（连续失败次数）、`last_success_at`（最近成功 UTC 时间，
  尚未成功为 null）和 `history`（从旧到新最多 12 条，每条仅含 `checked_at`、`elapsed_ms`、`status`）。
  已执行的失败也记录耗时，成功清零连续失败。繁忙跳过和冷却等待不写样本、不影响连续失败和上次成功。
  连败次数与成功时间独立于 12 条窗口，进程重启或切换 Relay 后重置。旧接口或等待首次探测时可省略这些字段。

历史报告和观察记录支持显式游标分页。首个请求传 `cursor=start`，后续请求原样传回
`next_cursor`；`next_cursor` 为 `null` 表示结束。普通列表和分页默认每次最多 100 条，
`limit` 最大 1000。
使用后续游标时应保持 `source`、`system` 和 `name` 筛选条件不变。例如：

```http
GET /api/v1/observations?cursor=start&limit=100&source=intel_channel
GET /api/v1/observations?cursor=eyJ...&limit=100&source=intel_channel
```

未传 `cursor` 时保留原响应结构，但结果同样有默认上限。PostgreSQL 在收到 `limit` 时
直接使用数据库键集查询，不会先读取全部历史再在 Python 中截断。需要遍历完整历史时
必须使用 `cursor=start` 和后续 `next_cursor`，不能依赖无上限列表响应。

兼容接口 `/api/alerts`、v1 告警列表和 `/api/v1/alert-history` 默认最多返回 100 条，显式
`limit` 最大 1000。
告警生成按接收时间倒序处理，满足 `since`、筛选条件和数量后立即停止，不会为一次历史
查询重新评分全部热报告。
`/api/v1/active-intel` 同样默认最多返回 100 条；需要更多活跃项时必须显式传递 `limit`。
`/api/v1/alert-history` 支持 `since`、`limit`、`min_score` 和 `min_level`。PostgreSQL
部署会直接按 `received_at` 索引分页，并使用报告快照和本地缓存重建分类，避免历史查询
触发外部 ESI/zKill 请求或污染实时告警缓存。返回结果会排除 `classification=white` 以及
带有 `friendly_*` 证据的记录；旧 detector `red` 快照会用持久化 ESI 身份资料重新核验，
避免已确认友军出现在敌对历史中。
`/api/v1/hostile-waves` 支持 `since` 和 `limit`。`since` 会返回结束时间晚于该时刻或仍在
进行中的波次；每个星系从敌对总数由 0 变为大于 0 时创建波次，回到 0 时写入
`cleared_at`，之后再次出现会创建新的 `id`。该接口使用独立 PostgreSQL 生命周期表，
不会恢复启动时的全量 active-intel 历史加载。每条波次的 `peak_hostile_count` 是该波次
期间主节点上报的红色图标数量峰值；同一主节点的视觉状态与 OCR 人员行会去重，备用节点
不会叠加或抬高当前星系数量。人员识别失败不会移除已有视觉证据波次。

示例响应：

```json
{
  "schema_version": "hostile_waves.v1",
  "waves": [
    {
      "id": "f27d15bd84d44cd5a7a73435f7de5706",
      "system_name": "S-KSWL",
      "system_id": 30004759,
      "started_at": "2026-08-11T09:30:00+00:00",
      "last_seen_at": "2026-08-11T09:34:12+00:00",
      "cleared_at": "2026-08-11T09:35:03+00:00",
      "active": false,
      "peak_hostile_count": 3,
      "personnel": [
        {
          "character_id": 2118213032,
          "name": "CEKC HA MOPE",
          "identity_status": "resolved",
          "first_seen_at": "2026-08-11T09:31:04+00:00"
        }
      ]
    }
  ],
  "count": 1,
  "generated_at": "2026-08-11T09:36:00+00:00"
}
```

`peak_hostile_count` 是视觉峰值，不等于 OCR 已识别人员数。`personnel` 是服务端在波次生命
周期内累计的、已由 ESI 确认且当前分类为 `red` 的 detector 角色；它不会因后续 OCR 行消失
或告警历史快照不完整而丢失。客户端仍可将 `/api/v1/alert-history` 中的
`verified_characters` 作为补充信息来源。

敌对告警的 `verified_characters` 始终保留 `character_id` 和 `name`。实时人员解析已停止
请求 zKillboard 战绩；机器人和星图通过角色 ID 直接生成
`https://zkillboard.com/character/{character_id}/`，不需要查询统计接口。
星图不再显示威胁等级、分数和评分条。协议中的 `score`、`level` 暂时保留为敌我分类的兼容值，
并非人员战斗能力评分，不触发额外请求；`classification` 及名单/声望分类逻辑不变。

旧历史记录仍可能包含可选的 `zkill` 对象（兼容示例，不代表当前仍会抓取）：

```json
{
  "character_id": 443630591,
  "name": "Example Pilot",
  "zkill": {
    "source": "zkillboard",
    "danger_ratio": 68,
    "gang_ratio": 99,
    "solo_ratio": 0,
    "ships_destroyed": 1043,
    "ships_lost": 179,
    "isk_destroyed": 1888837094625,
    "isk_lost": 14433360680,
    "fetched_at": "2026-08-03T00:00:00Z"
  }
}
```

`zkill` 缺失是当前正常行为，不应触发补查或重试。消费者必须把字段视为可选，
不能使用告警 `score` 推断或回填 `danger_ratio`。已有历史统计不删除，
不影响 `classification`、告警生成或确认状态。机器人独立的手动战报分析不属于实时人员解析。

SSE 常用查询参数：

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `since` | 空 | ISO 8601 时间回退游标；主要用于没有可解析持久化事件 ID 时恢复 |
| `limit` | `50` | 普通告警与持久状态事件的单页读取上限，最大 `1000`；为追平一致快照水位，一次响应可能连续读取多页状态事件 |
| `timeout` | `30` | 本次 SSE 响应最长秒数，范围 `0–300`；`0` 读取当前一轮后结束 |
| `heartbeat` | `15` | SSE 注释心跳秒数，范围 `0–60`；`0` 表示关闭 |
| `bootstrap` | `false` | 是否请求初始权威快照 |

需要可靠补发的消费者必须保存并推进事件游标，不能在每次重连时反复拉取历史事件。服务端优先读取
`Last-Event-ID`：

- `state:<sequence>` 直接恢复持久化状态事件序列；
- 已持久化的 alert/report ID 会解析到对应流游标；
- ISO 8601 事件 ID 可作为时间游标；
- `presence_*` 是合成的非持久化 ID，不能解析成报告游标，此时由权威 `bootstrap` 对账，
  并可使用 `since` 回退。

客户端取得 `state:<sequence>` 后只允许更高序号替换它，不能让后续报告、Presence 或节点
事件 ID 降级覆盖。无 `Last-Event-ID`、无 `since` 且请求 Bootstrap 表示初始化到当前状态；
只有显式 `state:0` 才要求从保留日志起点完整重放；任何显式 `state:*` 均禁用 `since`
时间过滤。

Windows 预警端（客户端 1.0.77+）：启动、网络错误重连及正常 EOF 轮换均不携带
旧连接或磁盘游标，也不传 `since`，使用现有无游标 Bootstrap 契约同步当前状态。
同一 SSE 连接取得原子快照及 `state:W` 后，服务端继续发送 `seq > W`；客户端整体替换实时
列表、星图和活动告警状态，不逐条播放断线期间已结束的来敌/清空，也不由对账伪造清空通知。
连接内仍保存事件检查点且不允许合成 ID 降级覆盖，告警 ID 去重记录保留；此策略仅适用于实时预警视图，
不改变机器人等需要持久消费历史事件的消费者策略或服务端重放契约。

持久事件的 `event_key` 是不透明的唯一标识，同一条事件写入重试时保持不变。
同一星系在同一秒内的多轮来敌和清空各自独立。不要按时间、人数或标识前缀合并事件。
消费顺序与恢复位置仍以 `state:<sequence>` 为准。

SSE wire 事件与内部状态事件的映射如下：

| `data.event_type` | wire `event` |
| --- | --- |
| `alert.entered` | `alert` |
| `alert.updated` | `alert` |
| `alert.cleared` | `safe` |

`monitoring_node` 是节点变化通知，不是名为 `node.updated` 的 wire 事件；消费者应使用随后
到达的 `bootstrap` 作为节点状态权威快照。

PostgreSQL 从同一数据库视图取得活动状态和已提交事件水位 `W`。恢复游标落后时，服务端
按序发送全部 `seq <= W` 的持久事件，再发送 ID 为 `state:W` 的 Bootstrap；快照尚未就绪、
水位落后于已读取事件或客户端游标时不发送旧 Bootstrap。消费者应在事件处理成功后才确认
`state:<sequence>`，并把 `safe` 作为幂等清空。该视图中的告警只由同批报告及其持久化身份
元数据重建，不会补读实时人物缓存；OCR/ESI 丰富与对应 active/事件也以单事务发布。
派生报告/Presence 事件之后，服务端可发送仅含 `id: state:W` 的无数据控制块，以恢复原生
EventSource 的可靠重连 ID；该块不会派发业务事件，消费者应忽略无 `data` 块。

移动端在前台通过 `timeout=0&bootstrap=1` 轮询。首次连接、从后台恢复或距上次成功刷新超过 30 秒时，
以无游标快照重新建立基线。其余轮次通过 `Last-Event-ID` 携带上一次确认的 `state:W`，包括 `state:0`。
只使用有序的持久 `alert` 和 `safe` 判断关注星系是否曾增员。仅在取得完整 Bootstrap 且应发心跳已确认后推进游标，
当前人数和名单仍以该快照为准。合成 ID 与无数据控制块不产生提醒。旧服务端没有持久游标时仅比较连续快照。

预警客户端不调用完整 `/api/v1/bootstrap`；它在 SSE 上请求精简快照，只包含活跃情报、
活跃告警和监控节点。生成该快照时只处理活跃情报引用的报告。

服务端共享缓存原子发布状态、水位及活动报告游标索引；新鲜缓存读取不等待构建锁。
无游标及旧游标连接使用同一索引，标准 PostgreSQL 报告恢复只查持久化字段，时间戳 ID
直接作为时间游标。缓存仍按状态变更失效并保留 1 秒 TTL；刷新未就绪或水位不足时不发送
Bootstrap。这些内部优化不改变事件字段、分页、过滤和重放顺序。

### 第三方敌对星系接口

第三方软件可使用只读服务密钥轮询当前存在敌对的星系：

```http
GET /api/v1/integrations/hostile-systems
Authorization: Bearer eve_xxx
```

```json
{
  "schema_version": "hostile_systems.v1",
  "generated_at": "2026-08-03T12:00:00+00:00",
  "count": 2,
  "systems": ["S-KSWL", "Tama"]
}
```

`systems` 只包含当前仍有敌对证据的星系名称，按名称排序；星系清空后会从下一次响应中
消失。失联造成的敌情失效也会移除，但不表示确认安全。接口不返回角色、客户端、评分或其他内部告警信息。需要实时预警消息、清空事件和
断线续传时，使用[预警消息 API 接入指南](alert-api.md)中的 SSE 接口。

## 地图、配置与 ESI

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/v1/map` | 当前地图快照 |
| `GET` | `/api/v1/map/neighborhood` | 按中心星系和跳数返回局部地图拓扑 |
| `GET` | `/api/v1/map/systems/{system_id}` | 星系节点详情 |
| `GET/PUT` | `/api/v1/config` | 敌我分类配置 |
| `GET` | `/api/v1/characters/{character_id}` | 角色资料 |
| `GET` | `/api/v1/characters/by-name/{name}` | 按准确名称解析角色 |
| `GET` | `/api/v1/systems/{system_id}` | 星系资料 |
| `GET` | `/api/v1/systems/by-name/{name}` | 按名称解析星系 |
| `GET` | `/api/v1/esi/status` | 公共 ESI 与声望用 OAuth2 会话状态 |
| `GET/POST` | `/api/v1/esi/login` | 查询或启动 EVE OAuth2 PKCE 登录 |
| `GET` | `/api/v1/esi/callback` | EVE OAuth2 回调（兼容 `/api/v1/auth/esi/callback`） |
| `GET` | `/api/v1/esi/session` | 读取当前授权角色的联系人/位置快照 |

服务端只为组织声望识别保存一份受保护的 EVE OAuth2 token，不将 token 下发给客户端、SeAT
或 Gateway。首次登录可在服务端执行 `scripts/run_server.py --esi-login-only`，也可通过
`/api/v1/esi/login` 启动 PKCE 流程；登录成功后组织关系后台按官方 freshness 刷新。
授权失效时采用中立=敌对的安全降级，不丢弃 OCR 已解析人员名单。

`/api/v1/kill-activity/*` 仅保留兼容行为；实时人员解析不再抓取 zKillboard 统计，
`verified_characters[].zkill` 仅可能来自旧历史数据，不提供同步补查接口。
`/api/v1/map/neighborhood` 接受逗号分隔的 `systems`、`system_ids` 和 `hops` 参数，
`hops` 的有效范围为 `0`–`10`，省略时默认为 `3`。响应只包含任一中心星系指定跳数内的节点和节点间连线；
预警浮窗使用该接口，避免传输完整地图。Windows 预警客户端默认选中 `5` 跳，并沿用已保存的范围。
超过 `5` 跳的范围需要服务端支持 `10` 跳上限。后台 `AlertMapWorker`
使用 5 秒请求超时；同一时刻只运行一个拓扑请求，请求期间的多次变化只保留最后一个待处理
请求，界面线程不会被网络请求阻塞。

地图源支持 `builtin`、`manual` 和 `sde`。生产推荐使用官方 SDE，并通过
`scripts/sync_sde.py` 同步到服务端运行目录。
