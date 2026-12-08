import type { Metadata } from "next";
import { DocsShell } from "../_components/docs-shell";
import { MarkdownDocument } from "../_components/markdown-document";
import { readRepositoryDocument } from "../_lib/read-document";

export const metadata: Metadata = {
  title: "服务器部署 · EVE Sentry",
  description: "EVE Sentry 服务端的 Docker 和 Linux 二进制安装、首次登录及设备密钥配置。"
};

export default function ServerDocsPage() {
  return (
    <DocsShell current="server">
      <MarkdownDocument source={readRepositoryDocument("docs/server-deployment.md")} />
    </DocsShell>
  );
}
