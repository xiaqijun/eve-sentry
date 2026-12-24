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
    title: "EVE Sentry｜EVE Online 本地频道监控与零安预警",
    description: "EVE Sentry 是开源的 EVE Online 零安预警工具。Windows 客户端支持多开监控本地频道，接入自建服务端后，可通过星图、浮窗、QQ 和飞书共享敌情。",
  },
  docs: {
    path: "/docs",
    title: "EVE Sentry 使用手册｜本地监控与团队预警常见问题",
    description: "了解 EVE Sentry 本地识别和团队预警的区别，查看多开监控、预警跳数、敌情上报、SeAT 和 QQ、飞书通知的设置方法。",
  },
  server: {
    path: "/docs/server",
    title: "自建 EVE Online 预警服务器｜EVE Sentry 部署指南",
    description: "使用 Docker Compose 或 Linux 二进制包部署 EVE Sentry，为队友签发设备密钥，配置 Web 星图、SeAT 和机器人通知。",
  },
  client: {
    path: "/docs/client",
    title: "EVE 本地频道多开监控与预警设置｜EVE Sentry Windows 客户端",
    description: "下载并安装 EVE Sentry Windows 客户端，逐个框选 EVE 本地频道成员列表，设置星图浮窗的预警范围，排查识别和声音问题。",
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
