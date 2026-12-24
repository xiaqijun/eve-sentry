import { BookOpen, ChevronRight, Download, Radar, ServerCog } from "lucide-react";
import type { ReactNode } from "react";
import { StructuredData } from "../../_components/structured-data";
import { SITE_NAME, SITE_URL, sitePages } from "../../_lib/site";
import { questions } from "../_lib/questions";

const navigation = [
  { href: "/docs/server", label: "服务器部署", icon: ServerCog },
  { href: "/docs/client", label: "客户端操作指南", icon: BookOpen }
];

export function DocsShell({ children, current }: { children: ReactNode; current?: "client" | "server" }) {
  const page = sitePages[current ?? "docs"];
  const url = SITE_URL + page.path;
  const trail = [
    { name: SITE_NAME, path: "/" },
    { name: "使用手册", path: sitePages.docs.path },
    ...(current ? [{ name: current === "client" ? "客户端操作指南" : "服务器部署", path: page.path }] : []),
  ];
  return (
    <main className="relative min-h-screen overflow-hidden">
      <StructuredData data={{
        "@context": "https://schema.org",
        "@type": current ? "WebPage" : "FAQPage",
        "@id": url + "#page",
        url,
        name: page.title,
        description: page.description,
        inLanguage: "zh-CN",
        isPartOf: { "@id": SITE_URL + "/#website" },
        about: { "@id": SITE_URL + "/#software" },
        breadcrumb: {
          "@type": "BreadcrumbList",
          itemListElement: trail.map(({ name, path }, index) => ({
            "@type": "ListItem",
            position: index + 1,
            name,
            item: SITE_URL + path,
          })),
        },
        mainEntity: current ? undefined : questions.map(({ id, question, answer }) => ({
          "@type": "Question",
          url: url + "#" + id,
          name: question,
          acceptedAnswer: { "@type": "Answer", text: answer },
        })),
      }} />
      <div className="star-field pointer-events-none fixed inset-0 opacity-55" />
      <header className="relative border-b border-white/10 bg-[#0c1015]">
        <div className="mx-auto flex max-w-7xl items-center justify-between px-5 py-5 sm:px-8">
          <a href="/" className="flex min-h-11 items-center gap-2.5 text-white transition hover:text-[#F1C878]" aria-label="EVE Sentry 首页">
            <span className="flex size-[38px] items-center justify-center rounded-[10px] border border-[#57462D] bg-[#251E14] text-[#F1C878]">
              <Radar size={21} aria-hidden="true" />
            </span>
            <span className="text-xl font-bold tracking-[-0.05em]">EVE Sentry</span>
          </a>
          <a
            href="/download/latest"
            className="inline-flex min-h-11 items-center gap-2 rounded-lg bg-[#F1C878] px-4 text-sm font-semibold text-[#1C160E] transition hover:bg-[#FFDB94] focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#F1C878]"
          >
            <Download className="size-4" />
            <span className="hidden sm:inline">下载客户端</span>
            <span className="sm:hidden">下载</span>
          </a>
        </div>
      </header>

      <div className="relative mx-auto grid max-w-7xl gap-8 px-5 py-10 sm:px-8 lg:grid-cols-[240px_minmax(0,1fr)]">
        <aside className="lg:sticky lg:top-8 lg:self-start">
          <a href="/docs" className="mb-4 flex items-center gap-2 text-sm font-semibold text-white">
            使用手册
            <ChevronRight className="size-4 text-[#6F86AA]" />
          </a>
          <nav className="glass-panel flex gap-2 rounded-2xl p-2 lg:flex-col" aria-label="文档导航">
            {navigation.map((item) => {
              const Icon = item.icon;
              const active = current && item.href.endsWith(current);
              return (
                <a
                  key={item.href}
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  className={`flex flex-1 items-center gap-3 rounded-xl px-4 py-3 text-sm transition lg:flex-none ${
                    active
                      ? "bg-[#2388FF]/18 text-white"
                      : "text-[#AFC0DC] hover:bg-white/[0.05] hover:text-white"
                  }`}
                >
                  <Icon className={`size-4 shrink-0 ${active ? "text-[#70B6FF]" : "text-[#738AAE]"}`} />
                  {item.label}
                </a>
              );
            })}
          </nav>
        </aside>

        <div className="min-w-0">{children}</div>
      </div>
    </main>
  );
}
