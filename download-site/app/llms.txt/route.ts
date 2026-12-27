import { REPOSITORY_URL, SITE_URL } from "../_lib/site";
import { productSummary } from "../docs/_lib/usage";

export const dynamic = "force-static";

export function GET() {
  return new Response(`# EVE Sentry

> ${productSummary}

## 产品与使用手册

- [产品说明（使用场景、功能对比、系统要求与开源许可）](${SITE_URL}/index.md)
- [常见问题（多开监控、上报条件、预警跳数、SeAT 和通知）](${SITE_URL}/docs.md)
- [Windows 客户端（下载、选择窗口、框选成员列表与开启预警）](${SITE_URL}/docs/client.md)
- [本地有红减却没声音（选区、零安上报、预警跳数与试听）](${SITE_URL}/docs/alerts.md)
- [Linux 服务端（Docker Compose、二进制安装、设备密钥与团队接入）](${SITE_URL}/docs/server.md)

## 项目链接

- [官网（下载客户端、查看界面演示）](${SITE_URL}/)
- [项目仓库（源码、许可证与版本发布）](${REPOSITORY_URL})
`, { headers: { "Content-Type": "text/plain; charset=utf-8" } });
}
