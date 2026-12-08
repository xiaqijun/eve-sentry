# 下载站开发与部署

下载站已经纳入 `eve-sentry` 单体仓库，包含两部分：

- `download-site/`：Next.js 静态页面和客户端/服务端文档页面；
- `deploy/cloudflare-download/`：Cloudflare Worker，负责 `/health`、`/latest.json`、
  `/download/latest` 和版本化下载，并代理 GitHub Release 附件。

下载站是可选组件。自建 Sentry 服务端可以直接使用[官方 Windows 客户端](https://github.com/xiaqijun/eve-sentry/releases/latest)。

## 自建下载站

在 [Worker 配置](../deploy/cloudflare-download/wrangler.jsonc)中设置站点和发行包来源。

| 配置 | 示例或用途 |
| --- | --- |
| `name`、`routes` | 自己的 Worker 名称和 Cloudflare 域名，例如 `downloads.example.com` |
| `PUBLIC_BASE_URL` | 公开根地址，例如 `https://downloads.example.com` |
| `GITHUB_OWNER`、`GITHUB_REPO` | 提供客户端 Release 的 GitHub 仓库 |

使用自有域名时，在构建静态站点前将 `DOWNLOAD_SITE_URL` 设为同一个公开根地址。规范网址、站点地图和首页下载链接都会使用这个地址。

使用自己的客户端发行包时，先准备签名的 `latest.json`、程序包和模型包，并确保对应客户端信任签名公钥。[客户端发布流程](../client/docs/release-process.md)

## 本地验证

```powershell
cd download-site
npm ci
npm run build
cd ..
node --test deploy/cloudflare-download/src/index.test.js
npx --yes wrangler@4.116.0 deploy --dry-run --config deploy/cloudflare-download/wrangler.jsonc
```

## 本仓库自动发布

推送 `main` 且变更命中 `download-site/**`、`deploy/cloudflare-download/**`、公开客户端或
服务端文档，以及两份下载站 workflow 时：

1. `Download Site CI` 安装依赖、构建静态站点、运行 Worker 测试和 Wrangler dry-run；
2. `Download Site Deploy` 独立重复同一套验证，并通过构建产物在 `validate` 与 `deploy`
   job 之间传递静态站点；
3. `deploy` job 只在 `main` 上运行，使用 `production` Environment 和仓库 Actions Secrets
   中的 Cloudflare 凭据部署 Worker；
4. 部署后验证首页、文档、`/health`、`/latest.json`、最新版本跳转和 Range 下载。

需要配置以下仓库 Actions Secrets：

- `CLOUDFLARE_ACCOUNT_ID`
- `CLOUDFLARE_API_TOKEN`

本仓库的 `production` Environment 只允许 `main` 分支。若只需重跑部署，可在
`main` 上手动执行 `Download Site Deploy`；非 `main` 分支只能运行验证，不会进入部署 job。

下载站与服务端使用不同的发布边界。服务端制品只打包 `deploy/ci` 与 `deploy/linux`；
`deploy/cloudflare-download/` 只由下载站工作流部署，不会随服务端制品上传。
