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
    title: "EVE Sentry · EVE Online 开源预警监控网",
    description: "EVE Sentry 是可自建的 EVE Online 零安预警监控网。多个监控节点共享敌情，Windows 客户端按范围实时提醒，也可通过 Web 星图、QQ 和飞书查看敌情。",
  },
  docs: {
    path: "/docs",
    title: "安装与使用手册 · EVE Sentry",
    description: "从部署 Linux 服务端到连接 Windows 客户端，查看设备密钥、零安本地频道监控和实时预警的设置方法。",
  },
  server: {
    path: "/docs/server",
    title: "自建 Linux 预警服务器 · EVE Sentry",
    description: "通过 Docker Compose 或 Linux amd64、arm64 二进制包部署 EVE Sentry。查看首次登录、设备密钥、SeAT 和通知配置。",
  },
  client: {
    path: "/docs/client",
    title: "Windows 客户端安装与预警配置 · EVE Sentry",
    description: "下载 EVE Sentry Windows 10/11 客户端，连接自建服务端，设置本地频道监控、角色和预警范围。",
  },
};

export function pageMetadata(page: keyof typeof sitePages): Metadata {
  const { path, title, description } = sitePages[page];
  return {
    title,
    description,
    alternates: { canonical: path },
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
      downloadUrl: DOWNLOAD_URL,
      license: LICENSE_URL,
      sameAs: REPOSITORY_URL,
    },
  ],
};
