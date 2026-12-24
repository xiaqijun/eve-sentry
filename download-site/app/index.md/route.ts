import { markdown } from "../_lib/markdown";
import { DOWNLOAD_URL, LICENSE_URL, REPOSITORY_URL, SITE_URL } from "../_lib/site";
import { productSummary, requirements, usageModes } from "../docs/_lib/usage";

export const dynamic = "force-static";

export function GET() {
  const rows = usageModes.map(({ name, capture, connect, result, href }) =>
    `| [${name}](${SITE_URL}${href}) | ${capture ? "需要" : "无需"} | ${connect ? "需要" : "无需"} | ${result} |`
  );
  return markdown(`# EVE Sentry

${productSummary}

客户端识别 EVE Online 本地频道（Local）成员列表中可见的红色敌对图标，先统计人数，再按需用 OCR 识别名字。支持同时监控多个角色。

## 如何选择使用方式

| 使用方式 | 框选成员列表 | 连接服务端 | 功能 |
| --- | --- | --- | --- |
${rows.join("\n")}

- 个人使用时可留空服务端地址。加入已有团队时，向管理员获取地址和设备密钥。
- 上报按窗口判断。高安、低安、位置未知或超出管理员监控范围时，仍可本地识别，不上报常规敌情。
- 监控与预警可以同时开启。预警范围以所选角色所在星系为中心，0 跳只提醒本星系。

## 运行环境

- [Windows 客户端](${SITE_URL}/docs/client)。${requirements.client}
- [自建服务端](${SITE_URL}/docs/server)。${requirements.server}二进制安装需要使用 systemd 的 Debian 12+ 或 Ubuntu 22.04+。首次安装需要联网。
- [可选接入](${SITE_URL}/docs/server#可选接入)。默认独立运行，SeAT 可选。团队可接入 QQ 或飞书，QQ 机器人还需要 PostgreSQL 和 Redis。

## 项目与下载

[官网](${SITE_URL}/) · [免费下载 Windows 客户端](${DOWNLOAD_URL}) · [常见问题](${SITE_URL}/docs) · [源代码](${REPOSITORY_URL}) · [GPL-3.0-only](${LICENSE_URL})
`);
}
