import type { Metadata } from "next";
import { DocsShell } from "../_components/docs-shell";
import { MarkdownDocument } from "../_components/markdown-document";
import { readRepositoryDocument } from "../_lib/read-document";

export const metadata: Metadata = {
  title: "客户端操作指南 · EVE Sentry",
  description: "EVE Sentry Windows 客户端下载、连接、监控和预警。"
};

export default function ClientDocsPage() {
  return (
    <DocsShell current="client">
      <MarkdownDocument source={readRepositoryDocument("client/docs/client.md")} />
    </DocsShell>
  );
}
