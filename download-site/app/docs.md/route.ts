import { markdown } from "../_lib/markdown";
import { SITE_URL } from "../_lib/site";
import { questions } from "../docs/_lib/questions";

export const dynamic = "force-static";

export function GET() {
  const answers = questions.map(({ id, question, answer, href, link }) =>
    `## ${question}\n\n${answer}\n\n[${link}](${SITE_URL}${href}) · [问答原文](${SITE_URL}/docs#${id})`
  );
  return markdown(`# EVE Sentry 使用手册

[使用方式对比](${SITE_URL}/index.md) · [Windows 客户端](${SITE_URL}/docs/client.md) · [Linux 服务端](${SITE_URL}/docs/server.md)

${answers.join("\n\n")}
`);
}
