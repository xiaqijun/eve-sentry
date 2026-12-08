import { BookOpen, ChevronRight, ServerCog } from "lucide-react";
import { pageMetadata } from "../_lib/site";
import { DocsShell } from "./_components/docs-shell";

export const metadata = pageMetadata("docs");

const documents = [
  {
    href: "/docs/server",
    title: "服务器部署",
    description: "Docker 或 Linux 二进制安装、首次登录和复制设备密钥。",
    icon: ServerCog,
    accent: "border-[#7CFFB2]/25 bg-[#7CFFB2]/8 text-[#7CFFB2]"
  },
  {
    href: "/docs/client",
    title: "客户端操作指南",
    description: "下载安装、连接服务端、选择 EVE 窗口、开始监控、开启预警和常见问题。",
    icon: BookOpen,
    accent: "border-[#2388FF]/30 bg-[#2388FF]/10 text-[#70B6FF]"
  }
];

export default function DocsIndexPage() {
  return (
    <DocsShell>
      <div className="mb-8 max-w-3xl">
        <p className="font-orbitron text-xs uppercase tracking-[0.28em] text-[#70B6FF]">Documentation</p>
        <h1 className="mt-4 text-4xl font-semibold tracking-tight text-white sm:text-5xl">使用手册</h1>
        <p className="mt-5 text-base leading-8 text-[#B5C4DE]">
          先部署服务端并新建用户，再用设备密钥连接 Windows 客户端。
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
              <h2 className="mt-6 text-2xl font-semibold text-white">{document.title}</h2>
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
        <h2 id="setup-questions" className="text-xl font-semibold text-white">安装前常见问题</h2>
        <dl className="mt-4 grid gap-5 md:grid-cols-2">
          <div>
            <dt className="font-semibold text-white">自建 EVE Sentry 需要 SeAT 吗？</dt>
            <dd className="mt-2 text-sm leading-7 text-[#B5C4DE]">
              不需要。服务端默认使用独立模式，在管理台创建用户并复制设备密钥即可连接 Windows 客户端。SeAT 可按需接入。
            </dd>
          </div>
          <div>
            <dt className="font-semibold text-white">Windows 客户端会提醒哪些星系？</dt>
            <dd className="mt-2 text-sm leading-7 text-[#B5C4DE]">
              预警范围以所选角色所在星系为中心，按星门跳数计算。设为 0 跳时，只提醒角色所在星系的敌情。
            </dd>
          </div>
        </dl>
      </section>
    </DocsShell>
  );
}
