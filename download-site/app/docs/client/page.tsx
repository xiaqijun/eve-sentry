import { pageMetadata } from "../../_lib/site";
import { DocsShell } from "../_components/docs-shell";
import { MarkdownDocument } from "../_components/markdown-document";
import { readRepositoryDocument } from "../_lib/read-document";

export const metadata = pageMetadata("client");

export default function ClientDocsPage() {
  return (
    <DocsShell current="client">
      <MarkdownDocument source={readRepositoryDocument("client/docs/client.md")} />
    </DocsShell>
  );
}
