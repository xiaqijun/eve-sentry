# ESI Gateway 文档

Gateway 只提供无用户令牌的公共 ESI 代理能力。EVE SSO、OAuth token、contacts、
standings 和其他认证请求仍由 `eve-sentry` 服务端负责。

## 文档入口

- [缓存与存储设计](cache-and-storage.md)：PostgreSQL 持久层、Redis 热层、TTL、stale、
  刷新队列和 4C4G 资源边界。缓存策略的唯一权威来源。
- [运维手册](operations.md)：安装、环境变量、健康检查、CI/CD 和回滚步骤。

两份文档职责不同：缓存算法和数据语义只在“缓存与存储设计”维护；主机操作和发布步骤只在
“运维手册”维护，避免同一参数出现两份互相矛盾的副本。

公共路由变更时，先同步服务端的
[ESI 与缓存现状](../../docs/server-deployment.md#公共-esi-gateway)，
再更新 `esi-gateway/` 下的接口和运维说明。按[单体仓库开发流程](../../docs/monorepo-development.md)
验证变更。Gateway 的生产发布使用受保护的 `main` 工作流，仅改网关文档不会自动部署。
