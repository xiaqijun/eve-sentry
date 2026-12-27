import { BellRing, BookOpen, ChevronRight, Download, Radar, ServerCog } from "lucide-react";
import type { ReactNode } from "react";
import { StructuredData } from "../../_components/structured-data";
import { SITE_NAME, SITE_URL, sitePages } from "../../_lib/site";
import { questions } from "../_lib/questions";

const navigation = [
  { key: "client", label: "客户端设置", icon: BookOpen },
  { key: "server", label: "服务端部署", icon: ServerCog },
  { key: "alerts", label: "预警排查", icon: BellRing },
] as const;

export function DocsShell({ children, current }: { children: ReactNode; current?: typeof navigation[number]["key"] }) {
  const page = sitePages[current ?? "docs"];
  const url = SITE_URL + page.path;
  const activeItem = navigation.find((item) => item.key === current);
  const trail = [
    { name: SITE_NAME, path: "/" },
    { name: "使用手册", path: sitePages.docs.path },
    ...(activeItem ? [{ name: activeItem.label, path: page.path }] : []),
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
          <nav className="glass-panel grid grid-cols-3 gap-1 rounded-2xl p-1.5 lg:grid-cols-1 lg:gap-2 lg:p-2" aria-label="文档导航">
            {navigation.map((item) => {
              const Icon = item.icon;
              const active = item.key === current;
              return (
                <a
                  key={item.key}
                  href={sitePages[item.key].path}
                  aria-current={active ? "page" : undefined}
                  className={`flex min-h-11 items-center justify-center gap-2 rounded-xl px-1 text-sm transition lg:justify-start lg:gap-3 lg:px-4 ${
                    active
                      ? "bg-[#2388FF]/18 text-white"
                      : "text-[#AFC0DC] hover:bg-white/[0.05] hover:text-white"
                  }`}
                >
                  <Icon aria-hidden="true" className={`hidden size-4 shrink-0 sm:block ${active ? "text-[#70B6FF]" : "text-[#738AAE]"}`} />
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
