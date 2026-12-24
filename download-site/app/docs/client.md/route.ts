import { guideMarkdown } from "../../_lib/markdown";

export const dynamic = "force-static";

export function GET() {
  return guideMarkdown("client/docs/client.md");
}
