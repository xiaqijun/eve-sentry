# EVE Sentry 文档

本目录按“当前规范优先、操作手册分离、历史设计不重复维护”的原则维护。
接口、事件字段和兼容行为以 `api-reference.md` 为准；第三方接入步骤以
`alert-api.md` 为准；跨组件变更先更新本目录和对应消费者文档。

项目介绍、仓库目录和本地启动方式见[根 README](../README.md)。

按使用场景选择入口：

## 客户端用户

- [客户端操作指南](../client/docs/client.md)：下载安装、连接服务端、选择 EVE 窗口、开始监控、开启预警和常见问题。
- [预警频道日志客户端](channel-client.md)：独立读取 EVE 预警频道 Chatlogs，并把原始消息交给服务端解析。

## 服务端运维

- [系统架构](architecture.md)：客户端、情报服务、Web 管理系统和数据来源之间的边界与数据流。
- [可靠推送实施计划](reliable-push-plan.md)：Presence、OCR、SSE、星图、QQ 投递和按需 OCR 的统一流程、时延目标与实施阶段。
- [QQ 查询与上线监测方案](qq-query-and-online-monitoring-plan.md)：查询按钮、主动 OCR 范围、节点快速查询、周期监测和删除规则。
- [服务端部署](server-deployment.md)：安装服务端、配置 PostgreSQL、部署前端和反向代理、启动服务及上线验证。
- [CI/CD 与仓库边界](ci-cd.md)：各组件职责、`main` 推送触发、发布门禁、Secrets/Variables、验证和回滚。
- [认证与账号管理](authentication.md)：认证模式、管理员初始化、设备密钥和人工账号管理。
- [Web 管理系统](web-console.md)：页面职责、实时工作台和管理页面约束。
- [Web 管理台 UI 规范](frontend-ui.md)：shadcn/ui Radix + Mira、主题、组件交互与桌面和手机验收。
- [星图监控范围](monitoring-regions.md)：星域/星系范围配置、区域外本地预警和兼容边界。
- [ESI 与缓存现状](server-deployment.md#公共-esi-gateway)：公共 ESI Gateway 的现行边界、缓存 TTL 和回退配置。
- [全量人员档案与分级刷新](personnel-cache-plan.md)：缓存、组织关系、47 转发及单主状态实现与分阶段发布验收。
- [星系当前状态与单主监控](system-current-state.md)：来源选择、截断接管、当前状态事务、失联/清空边界及三端消费。

## 集成与发布

- [GloryNavy_Seat 接入设计草案](seat-integration-plan.md)：平台统一管理客户端密钥、监控/预警使用证据和果壳币结算的分阶段方案。
- [预警消息 API 接入指南](alert-api.md)：第三方软件通过 SSE 或 JSON 获取实时预警和当前敌对星系。
- [完整 API 参考](api-reference.md)：服务端全部 HTTP 接口、参数和数据约定。
- [单体仓库开发与联动](monorepo-development.md)：目录职责、联调顺序、`main` 分支约定和发布门禁。
- [下载站开发与部署](download-site.md)：静态站点、Cloudflare Worker、客户端 Release 源和生产验证。
- [GitCode 镜像状态](gitcode-release-mirror.md)：客户端发布镜像的当前状态和限制。

可靠推送计划单独维护在 `reliable-push-plan.md`，作为服务端、客户端和机器人联动改造的
执行基线；接口字段和兼容行为仍以 `api-reference.md` 为准，客户端和机器人对接细节以
各自组件文档为准。

## 组件文档

- [机器人查询与 SSE 约束](../bot/docs/README.md)
- [客户端按需 OCR 对接](../client/docs/on-demand-ocr-query.md)
- [ESI Gateway 缓存与运维](../esi-gateway/docs/README.md)

客户端用户不需要阅读服务端部署文档，也不需要配置 Python、OCR 模型或环境变量。
