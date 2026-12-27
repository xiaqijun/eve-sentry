import type { Metadata } from "next";

export const SITE_URL = new URL(
  process.env.DOWNLOAD_SITE_URL ?? "https://evesentrydownload.kisectool.com",
).origin;
export const SITE_NAME = "EVE Sentry";
export const REPOSITORY_URL = "https://github.com/xiaqijun/eve-sentry";
export const DOWNLOAD_URL = SITE_URL + "/download/latest";
export const LICENSE_URL = REPOSITORY_URL + "/blob/main/LICENSE";

const shareImage = {
  url: "/docs/images/web-starmap.png",
  width: 1370,
  height: 820,
  alt: "EVE Sentry 星图中的在线监控节点和敌对人数",
};

export const sitePages = {
  home: {
    path: "/",
    title: "EVE Sentry｜EVE Online 本地频道监控与零安预警软件",
    description: "免费下载《星战前夜》（EVE Online）开源预警软件 EVE Sentry。Windows 多开监控本地频道，识别红减人数和名单。军团可自建零安预警网，用星图、浮窗、QQ 或飞书共享敌情。",
  },
  docs: {
    path: "/docs",
    title: "EVE 本地预警设置与常见问题｜EVE Sentry 使用手册",
    description: "EVE 刷怪、挖矿时怎么接收附近星系的敌情？对比本地监控、军团上报和只收预警三种用法，了解何时要连服务器、如何设置星门跳数和 QQ 群通知。",
  },
  server: {
    path: "/docs/server",
    title: "自建 EVE 军团零安预警网｜EVE Sentry 服务端部署",
    description: "在 Linux 上用 Docker Compose 或二进制包搭建 EVE Online 预警服务器。为军团成员签发设备密钥，在 Web 星图核对敌情上报，按需接入 SeAT、QQ 或飞书。",
  },
  client: {
    path: "/docs/client",
    title: "EVE 本地频道多开监控教程｜EVE Sentry Windows 客户端",
    description: "下载 EVE Sentry Windows 客户端，为每个角色框选本地频道成员列表，监控敌对人数。连接服务端后，选择预警角色和星门跳数，设置浮窗与声音提醒。",
  },
  alerts: {
    path: "/docs/alerts",
    title: "EVE 本地有红减却没声音？预警排查指南｜EVE Sentry",
    description: "本地人数为 0、军团星图没上报，还是浮窗有敌情却不响？按现象检查 EVE 本地频道选区、监控范围和告警声音，用双开案例看懂 0 跳、1 跳和 2 跳的区别。",
  },
};

export function pageMetadata(page: keyof typeof sitePages): Metadata {
  const { path, title, description } = sitePages[page];
  return {
    title,
    description,
    alternates: {
      canonical: path,
      types: { "text/markdown": path === "/" ? "/index.md" : path + ".md" },
    },
    openGraph: {
      type: "website",
      siteName: SITE_NAME,
      locale: "zh_CN",
      url: path,
      title,
      description,
      images: [shareImage],
    },
    twitter: {
      card: "summary_large_image",
      title,
      description,
      images: [shareImage],
    },
  };
}

export const siteStructuredData = {
  "@context": "https://schema.org",
  "@graph": [
    {
      "@type": "WebSite",
      "@id": SITE_URL + "/#website",
      url: SITE_URL + "/",
      name: SITE_NAME,
      inLanguage: "zh-CN",
      about: { "@id": SITE_URL + "/#software" },
    },
    {
      "@type": "SoftwareApplication",
      "@id": SITE_URL + "/#software",
      name: SITE_NAME,
      url: SITE_URL + "/",
      description: sitePages.home.description,
      applicationCategory: "UtilitiesApplication",
      operatingSystem: "Windows 10, Windows 11 (x64)",
      inLanguage: "zh-CN",
      screenshot: SITE_URL + shareImage.url,
      softwareHelp: { "@type": "CreativeWork", url: SITE_URL + sitePages.client.path },
      offers: {
        "@type": "Offer",
        name: "Windows 客户端免费下载",
        price: 0,
        priceCurrency: "CNY",
        url: DOWNLOAD_URL,
      },
      downloadUrl: DOWNLOAD_URL,
      license: LICENSE_URL,
      sameAs: REPOSITORY_URL,
    },
  ],
};
