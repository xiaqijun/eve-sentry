import { pageMetadata } from "../../_lib/site";
import { DocsShell } from "../_components/docs-shell";
import { MarkdownDocument } from "../_components/markdown-document";
import { readRepositoryDocument } from "../_lib/read-document";

export const metadata = pageMetadata("alerts");

export default function AlertDocsPage() {
  return (
    <DocsShell current="alerts">
      <MarkdownDocument source={readRepositoryDocument("download-site/content/alerts.md")} />
    </DocsShell>
  );
}
