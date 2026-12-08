import type { Metadata, Viewport } from "next";
import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";
import "@fontsource/inter/700.css";
import "@fontsource/orbitron/500.css";
import "@fontsource/orbitron/600.css";
import "@fontsource/orbitron/700.css";
import "./globals.css";

export const metadata: Metadata = {
  metadataBase: new URL("https://evesentrydownload.kisectool.com"),
  title: "EVE Sentry · EVE Online 零安预警",
  description:
    "EVE Sentry 是可自建的 EVE Online 预警监控网。零安来敌可在 Web 星图、Windows 浮窗、QQ 和飞书查看。",
  applicationName: "EVE Sentry",
  openGraph: {
    siteName: "EVE Sentry",
    locale: "zh_CN",
    type: "website",
    images: [{ url: "/docs/images/web-starmap.png", width: 1370, height: 820, alt: "EVE Sentry Web 星图演示" }],
  },
  robots: {
    index: true,
    follow: true
  }
};

export const viewport: Viewport = {
  themeColor: "#0c1015",
  colorScheme: "dark"
};

export default function RootLayout({
  children
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="zh-CN">
      <body>{children}</body>
    </html>
  );
}
