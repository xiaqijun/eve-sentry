import { BookOpen, ChevronRight, ServerCog } from "lucide-react";
import { pageMetadata } from "../_lib/site";
import { DocsShell } from "./_components/docs-shell";
import { questions } from "./_lib/questions";

export const metadata = pageMetadata("docs");

const documents = [
  {
    href: "/docs/client",
    title: "Windows 客户端",
    description: "下载客户端、框选成员列表，配置多开监控和预警浮窗。",
    icon: BookOpen,
    accent: "border-[#2388FF]/30 bg-[#2388FF]/10 text-[#70B6FF]"
  },
  {
    href: "/docs/server",
    title: "自建 Linux 服务端",
    description: "用 Docker 或二进制包部署服务，给队友分发设备密钥。",
    icon: ServerCog,
    accent: "border-[#7CFFB2]/25 bg-[#7CFFB2]/8 text-[#7CFFB2]"
  },
];

export default function DocsIndexPage() {
  return (
    <DocsShell>
      <div className="mb-6 max-w-3xl">
        <h1 className="text-3xl font-semibold tracking-tight text-white sm:text-4xl">EVE Sentry 使用手册</h1>
        <p className="mt-3 text-base leading-7 text-[#B5C4DE]">
          个人监控从 Windows 客户端开始。团队共享敌情时，可连接已有服务端或自行部署。
        </p>
      </div>
      <div className="grid gap-5 md:grid-cols-2">
        {documents.map((document) => {
          const Icon = document.icon;
          return (
            <a key={document.href} href={document.href} className="glass-panel group rounded-[26px] p-6 transition hover:-translate-y-1 hover:border-[#2388FF]/45">
              <div className={`flex size-12 items-center justify-center rounded-2xl border ${document.accent}`}>
                <Icon className="size-6" />
              </div>
              <h2 className="mt-4 text-xl font-semibold text-white">{document.title}</h2>
              <p className="mt-3 text-sm leading-7 text-[#B5C4DE]">{document.description}</p>
              <span className="mt-7 inline-flex items-center gap-2 text-sm font-semibold text-[#70B6FF]">
                打开文档
                <ChevronRight className="size-4 transition group-hover:translate-x-1" />
              </span>
            </a>
          );
        })}
      </div>
      <section className="mt-10 border-t border-white/10 pt-6" aria-labelledby="setup-questions">
        <h2 id="setup-questions" className="text-xl font-semibold text-white">监控与预警常见问题</h2>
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
