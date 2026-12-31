# EVE Sentry 单体仓库开发流程

当前仓库是 EVE Sentry 的唯一开发源和发布入口。原来的服务端、客户端、机器人和
ESI Gateway 已按目录导入并保留历史。功能分支和 Pull Request 可以运行验证；`main`
是唯一生产部署和客户端发布分支。

## 目录职责

| 目录 | 职责 |
| --- | --- |
| `app/`、`frontend/` | 服务端、Web Console、HTTP/SSE、认证、战报分析和 PostgreSQL |
| `client/` | Windows OCR/监控客户端、星图态势、客户端更新器和 `client/mobile/` 移动预警客户端 |
| `bot/` | QQ 机器人命令、事件消费和 QQ 适配；生产运行时由 `app/server/qq_bot_runtime.py` 内嵌托管 |
| `esi-gateway/` | 公共 ESI 代理、鉴权、缓存、限流和健康检查 |
| `download-site/`、`deploy/cloudflare-download/` | 下载站静态页面、Cloudflare 下载 Worker 和发布校验 |
| `docs/` | 跨组件协议、架构、部署、故障和联调文档 |

`eve-sentry-contracts` 已废弃，不再作为代码或子目录导入。契约说明统一维护在
`docs/`，不能恢复一个独立 contracts 仓库来承载接口事实。

## 开发规则

1. 功能分支和 Pull Request 只用于验证；生产部署、客户端 Release 和发布标签只能来自
   `main`。
2. 修改服务端 API、SSE、事件字段、游标、认证或 ESI 行为时，必须同步更新 `docs/`
   下的接口和兼容性说明。
3. 组件内部代码保留在对应目录；跨组件调用通过服务端 API、事件和明确的 Python/JSON
   接口完成，不复制另一组件的实现。
4. 修改已有符号前按 [AGENTS.md](../AGENTS.md) 做 GitNexus 上游影响分析。提交前运行
   `detect_changes({repo: "eve-sentry", scope: "staged"})` 并逐项核对 `git diff --cached`。
5. 生产部署必须通过根目录 GitHub Actions 执行；workflow job guard 与 `production`、
   `client-release` Environment 分支策略都只允许 `main`。发布后按对应组件文档完成健康
   检查，失败时使用已记录的回滚流程。
6. 工作树中已有的用户修改必须保留，不得用重置或强制覆盖方式清理。

Sentry 记录认证客户端的有效在线区间和主节点监控贡献。兼容的 SeAT 平台分别通过 `client-usage` 和 `monitor-contributions` 读取区间，并在本地结算。收费默认关闭。
更新接入字段时同步修改 [API 参考](api-reference.md)与 SeAT 侧 OpenAPI 或模块文档，核对幂等、重放和游标处理。生产结算以 SeAT 入账结果验收。

## 发布检查

- 面向 `main` 的每个 PR 均运行 `Deploy Server`。分支保护要求 `Sentry release gate` 成功。它汇总服务端、前端浏览器、PostgreSQL、部署校验、打包、机器人及契约检查。任一依赖失败、取消或跳过均不可放行。
- 服务端在发布同一提交前重跑上述检查。打包时从部署目录加载内嵌 QQ 客户端并验证启动，在实际登录前停止。机器人和契约工作流可被复用，无需传递生产凭据。
- Gateway 的 PR 仍执行组件验证。仅改网关 Markdown、`esi-gateway/docs/` 或网关工作流不会自动发布。含网关运行代码的主分支推送和 `main` 手动发布沿用受保护流程。

## 组件验证

修改监控范围接口时，同时验证[管理台接口](api-reference.md)的完整列表和摘要分页模式。
摘要模式的搜索与保存须使用同一目录版本。验证目录变更时旧草稿无法写入、重新加载后可保存，
并覆盖服务端回退到完整列表和旧客户端省略目录版本的场景。

Web Console 使用 React 19、React Router 7、TanStack Query、TypeScript、Vite 8、Tailwind CSS 4，
以及 shadcn/ui Radix + Mira。公共组件在 `frontend/src/components/ui/` 维护，主题在
`frontend/src/theme.css`。部分基础组件源自 [GloryNavy_Seat 的历史版本](https://github.com/xiaqijun/GloryNavy_Seat/tree/4e3feeadc606987e6834c09cd9c28257cc315f1d)。
组件入口和视觉验收见 [Web 管理台 UI 规范](frontend-ui.md)。
CI 基线为 Node.js 22，本地版本范围见 [package.json](../frontend/package.json)。
在 `frontend/` 执行 `npm ci`、`npm test` 和 `npm run build`。

- 服务端在独立虚拟环境安装 `python -m pip install -r requirements-server.txt pytest` 后，
  从仓库根目录运行 `python -m pytest -q tests`。默认使用 PostgreSQL，须提供 `--postgres-dsn`。
  仅本机无鉴权演示可运行 `python -m app.server --storage json --host 127.0.0.1 --port 8765`。
- 客户端：在 `client/` 依次用两个独立进程运行：

  ```powershell
  python -m pytest -q --ignore=tests/test_intel_client.py
  python -m pytest -q tests/test_intel_client.py
  ```

  第二个进程临时组合客户端与服务端两个 `app` 包路径，不能并入第一个 pytest 进程。
- 移动端：在 `client/mobile/` 使用 Node.js 22+ 执行 `npm ci` 和 `npm test`。联调测试依赖服务端 Python 环境。微信小程序构建配置见[移动端说明](../client/mobile/README.md)。
- 机器人：在 `bot/` 运行 `uv sync --frozen --extra dev`，再运行 `uv run pytest -q`。生产预警
  由服务端内嵌运行时托管。角色分析在 Web Console 内执行，迁移前的队列可由旧 worker 收尾。
- ESI Gateway：在 `esi-gateway/` 安装 `.[test,storage]` 后运行 `pytest` 和 `ruff`。

`Contract Compatibility` 的本地等价验证为：

```powershell
python -m pytest -q tests/test_http_server.py tests/test_http_resource_limits.py
cd client
python -m pytest -q tests/test_intel_client.py
cd ..\bot
uv run pytest -q tests/test_alerts.py tests/test_sentry_status.py tests/test_sentry_watch.py
```

仅根目录 `.github/workflows/*.yml` 是有效 GitHub Actions 入口。服务端 workflow 只打包
`deploy/ci/` 与 `deploy/linux/`；下载站源码和 `deploy/cloudflare-download/` Worker 由下载站
工作流独立发布，不进入服务端归档。
