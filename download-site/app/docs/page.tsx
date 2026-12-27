import { BookOpen, ChevronRight, ServerCog } from "lucide-react";
import { pageMetadata } from "../_lib/site";
import { DocsShell } from "./_components/docs-shell";
import { UsageTable } from "./_components/usage-table";
import { questions } from "./_lib/questions";
import { requirements } from "./_lib/usage";

export const metadata = pageMetadata("docs");

const documents = [
  {
    href: "/docs/client",
    title: "Windows 客户端",
    description: requirements.client,
    icon: BookOpen,
    accent: "border-[#2388FF]/30 bg-[#2388FF]/10 text-[#70B6FF]"
  },
  {
    href: "/docs/server",
    title: "自建 Linux 服务端",
    description: requirements.server,
    icon: ServerCog,
    accent: "border-[#7CFFB2]/25 bg-[#7CFFB2]/8 text-[#7CFFB2]"
  },
];

export default function DocsIndexPage() {
  return (
    <DocsShell>
      <div className="mb-4 max-w-3xl">
        <h1 className="text-3xl font-semibold tracking-tight text-white sm:text-4xl">EVE Sentry 使用手册</h1>
        <p className="mt-3 text-base leading-7 text-[#B5C4DE]">
          刷怪、挖矿时只想听到附近的敌情？连接军团服务端，直接开启预警即可。想帮队友上报，再开启本地监控。
        </p>
      </div>
      <UsageTable />
      <div className="grid gap-3 md:grid-cols-2">
        {documents.map((document) => {
          const Icon = document.icon;
          return (
            <a key={document.href} href={document.href} className="glass-panel group rounded-2xl p-5 transition hover:border-[#2388FF]/45">
              <div className="flex items-center gap-3">
                <span className={`flex size-9 shrink-0 items-center justify-center rounded-xl border ${document.accent}`}>
                  <Icon className="size-5" aria-hidden="true" />
                </span>
                <h2 className="text-base font-semibold text-white">{document.title}</h2>
                <ChevronRight aria-hidden="true" className="ml-auto size-4 shrink-0 text-[#70B6FF] transition group-hover:translate-x-1" />
              </div>
              <p className="mt-3 text-sm leading-6 text-[#B5C4DE]">{document.description}</p>
            </a>
          );
        })}
      </div>
      <section className="mt-8" aria-labelledby="setup-questions">
        <h2 id="setup-questions" className="text-xl font-semibold text-white">本地监控与零安预警常见问题</h2>
        <dl className="mt-2 grid gap-x-8 md:grid-cols-2">
          {questions.map(({ id, question, answer, href, link }) => (
            <div key={id} id={id} className="flex scroll-mt-6 flex-col border-b border-white/10 py-5">
              <dt className="font-semibold text-white">{question}</dt>
              <dd className="mt-2 flex flex-1 flex-col text-sm leading-7 text-[#B5C4DE]">
                <p>{answer}</p>
                <a href={href} className="mt-auto inline-flex w-fit items-center gap-1 pt-2 font-medium text-[#70B6FF] hover:underline">
                  {link}<ChevronRight size={14} aria-hidden="true" />
                </a>
              </dd>
            </div>
          ))}
        </dl>
      </section>
    </DocsShell>
  );
}
