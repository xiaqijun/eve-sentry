# QQ 机器人验证、发布与回滚

生产 QQ 机器人由 `eve-sentry.service` 内嵌运行。开发和发布遵守[单体仓库流程](../../docs/monorepo-development.md)及[发布与回滚说明](../../docs/ci-cd.md)。

## 工作流

- [Validate Bot Components](../../.github/workflows/deploy-bot.yml) 负责验证。它供服务端工作流调用，也可手动触发。在 `main` 上修改 `bot/` 内除 `bot/src/` 外的文件或此工作流会单独运行验证。旧独立部署任务已禁用。
- [Deploy Server](../../.github/workflows/deploy-server.yml) 对面向 `main` 的 PR 执行完整检查。修改 `bot/src/` 后推送到 `main` 会触发服务端发布流程。归档包含 `bot/src/`，打包阶段会运行 `scripts/check_embedded_bot.py` 检查内嵌客户端。
- 通过 `Sentry release gate` 后，只有 `main` 的非 PR 运行可进入 `production` 环境。运行时接入配置见[部署说明](../README.md#部署)。生产运行所需的依赖亦须在根目录 `requirements-server.txt` 中可用。

## 本地验证

在 `bot/` 下使用 Python 3.12 和 uv，按锁文件安装依赖，运行完整测试集，包括舰队分析与船损回归。

```powershell
uv sync --frozen --extra dev
uv run ruff check .
uv run pytest -q
```

CI 另在隔离环境验证仅安装运行时依赖时的配置加载。不要用示例配置覆盖已有的本机或生产设置。

## 验证与回滚

部署脚本会先检查本机 `/api/readyz`，失败时恢复上一个服务端备份。工作流还会检查公开就绪接口。
发布或回滚后，在管理台的 BOT 接入页核对运行状态和发送统计。若公开验证失败，保留工作流日志、版本标识及备份，按服务端受保护流程处理。不要重启已退役的独立机器人进程或单独切换旧版目录。数据库迁移需保持向后兼容，恢复代码不会撤销数据库迁移。
