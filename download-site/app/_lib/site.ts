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
    description: "EVE Sentry 是《星战前夜》（EVE Online）的开源预警软件。Windows 客户端支持多开监控本地频道，识别敌对人数和名单。军团可自建零安预警网，通过星图、浮窗、QQ 和飞书共享敌情。",
  },
  docs: {
    path: "/docs",
    title: "EVE 本地预警设置与常见问题｜EVE Sentry 使用手册",
    description: "刷怪、挖矿时怎么接收附近星系的预警？本地有红名却没声音怎么办？比较本地监控、团队上报和只收预警三种用法，设置预警跳数和声音提醒。",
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
