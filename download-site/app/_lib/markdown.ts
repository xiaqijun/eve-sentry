import { SITE_URL } from "./site";
import { readRepositoryDocument } from "../docs/_lib/read-document";

export function markdown(body: string) {
  return new Response(body.trim() + "\n", {
    headers: { "Content-Type": "text/markdown; charset=utf-8" },
  });
}

// Keep links usable when a guide is opened outside the site.
export function guideMarkdown(path: "client/docs/client.md" | "docs/server-deployment.md") {
  const document = readRepositoryDocument(path)
    .replaceAll("](../../docs/images/", `](${SITE_URL}/docs/images/`)
    .replaceAll("](https://evesentrydownload.kisectool.com/", `](${SITE_URL}/`)
    .replace(/^<a id="[^"]+"><\/a>\r?\n/gm, "");
  return markdown(document);
}
