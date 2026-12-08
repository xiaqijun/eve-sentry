import { pageMetadata } from "../../_lib/site";
import { DocsShell } from "../_components/docs-shell";
import { MarkdownDocument } from "../_components/markdown-document";
import { readRepositoryDocument } from "../_lib/read-document";

export const metadata = pageMetadata("server");

export default function ServerDocsPage() {
  return (
    <DocsShell current="server">
      <MarkdownDocument source={readRepositoryDocument("docs/server-deployment.md")} />
    </DocsShell>
  );
}
