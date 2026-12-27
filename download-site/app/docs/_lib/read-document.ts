import { readFileSync } from "node:fs";
import path from "node:path";
import { SITE_URL } from "../../_lib/site";

export function readRepositoryDocument(relativePath: string) {
  const repositoryRoot = path.resolve(process.cwd(), "..");
  return readFileSync(path.join(repositoryRoot, relativePath), "utf8")
    .replaceAll("](https://evesentrydownload.kisectool.com/", `](${SITE_URL}/`);
}
