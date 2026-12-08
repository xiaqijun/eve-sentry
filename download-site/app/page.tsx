import {
  ArrowRight,
  ArrowUpRight,
  BellRing,
  Download,
  GitFork,
  Monitor,
  Radar,
  ScanLine,
  Server,
  Waypoints,
} from "lucide-react";
import { ProductPreview } from "./_components/product-preview";
import { DOWNLOAD_URL, LICENSE_URL, REPOSITORY_URL, pageMetadata, siteStructuredData } from "./_lib/site";
import "./home.css";

export const metadata = pageMetadata("home");

const alertFlow = [
  {
    title: "监控本地频道",
    detail: "框选 EVE 窗口的成员列表，可同时监控多个角色。",
    icon: ScanLine,
  },
  {
    title: "汇总星系敌情",
    detail: "来敌先显示人数，识别完成后可在 Web 星图查看名单。",
    icon: Waypoints,
  },
  {
    title: "提醒队友",
    detail: "Windows 浮窗按预警范围提醒，QQ 和飞书可接收来敌与清空通知。",
    icon: BellRing,
  },
];

export default function Home() {
  return (
    <div className="public-home">
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(siteStructuredData).replace(/</g, "\\u003c") }}
      />
      <a href="#main-content" className="home-skip">跳到正文</a>
      <header className="home-header">
        <div className="home-wrap home-header-inner">
          <a href="/" className="home-brand" aria-label="EVE Sentry 首页">
            <span className="home-brand-icon"><Radar size={21} aria-hidden="true" /></span>
            <span>EVE Sentry</span>
          </a>
          <nav className="home-nav" aria-label="主导航">
            <a className="home-nav-preview" href="#product-preview">产品演示</a>
            <a className="home-nav-install" href="#get-started">开始使用</a>
            <a href="/docs">使用手册</a>
            <a className="home-nav-github" href={REPOSITORY_URL}>
              GitHub <ArrowUpRight size={15} aria-hidden="true" />
            </a>
          </nav>
        </div>
      </header>

      <main id="main-content" tabIndex={-1}>
        <section className="home-hero" aria-labelledby="home-title">
          <div className="home-wrap home-hero-grid">
            <div className="home-intro">
              <p className="home-kicker">EVE Online · 零安情报</p>
              <h1 id="home-title">多节点联网<span>实时预警</span></h1>
              <p className="home-lede">
                多个监控节点共享星系敌情。预警范围内发现敌对时，Windows 客户端实时提醒。Web 星图同步显示敌情，QQ 和飞书也可接收通知。
              </p>
              <div className="home-actions">
                <a className="home-button home-button-primary" href={DOWNLOAD_URL}>
                  <Download size={18} aria-hidden="true" /> 下载 Windows 客户端
                </a>
                <a className="home-button home-button-secondary" href="/docs/server">
                  自建服务端 <ArrowUpRight size={16} aria-hidden="true" />
                </a>
              </div>
              <p className="home-platform">Windows 10/11 x64 <span aria-hidden="true">·</span> Linux amd64 / arm64</p>
            </div>
            <ProductPreview />
          </div>
        </section>

        <section className="home-wrap home-flow" aria-labelledby="flow-title">
          <h2 id="flow-title">从本地频道到队友的屏幕</h2>
          <ol className="home-flow-list">
            {alertFlow.map(({ title, detail, icon: Icon }) => (
              <li key={title}>
                <span className="home-flow-icon"><Icon size={22} aria-hidden="true" /></span>
                <div>
                  <h3>{title}</h3>
                  <p>{detail}</p>
                </div>
              </li>
            ))}
          </ol>
        </section>

        <section id="get-started" className="home-wrap home-start" aria-labelledby="start-title">
          <h2 id="start-title">开始使用</h2>
          <div className="home-start-grid">
            <article className="home-start-card">
              <div className="home-start-heading">
                <span className="home-flow-icon"><Server size={23} aria-hidden="true" /></span>
                <div>
                  <h3>部署 Linux 服务端</h3>
                  <p>Docker Compose 或二进制安装</p>
                </div>
              </div>
              <p>部署完成后，从管理台新建用户并复制设备密钥。</p>
              <div className="home-start-links">
                <a href="/docs/server" className="home-text-link">
                  安装与下载 <ArrowRight size={17} aria-hidden="true" />
                </a>
              </div>
            </article>

            <article id="client-guide" className="home-start-card">
              <div className="home-start-heading">
                <span className="home-flow-icon"><Monitor size={23} aria-hidden="true" /></span>
                <div>
                  <h3>连接 Windows 客户端</h3>
                  <p>便携版，支持 Windows 10/11 x64</p>
                </div>
              </div>
              <p>解压并启动客户端，填入服务端地址和设备密钥。</p>
              <div className="home-start-links">
                <a href={DOWNLOAD_URL} className="home-text-link">
                  下载客户端 <Download size={17} aria-hidden="true" />
                </a>
                <a href="/docs/client" className="home-secondary-link">操作指南</a>
              </div>
            </article>
          </div>
        </section>
      </main>

      <footer className="home-footer">
        <div className="home-wrap home-footer-inner">
          <div>
            <a href="/" className="home-brand home-footer-brand">EVE Sentry</a>
            <p>EVE Online 第三方开源预警监控网，支持自建服务端。</p>
          </div>
          <nav aria-label="页脚导航">
            <a href={REPOSITORY_URL}><GitFork size={16} aria-hidden="true" /> 源码</a>
            <a href={REPOSITORY_URL + "/issues"}>反馈问题</a>
            <a href={LICENSE_URL}>GPL-3.0-only</a>
          </nav>
        </div>
      </footer>
    </div>
  );
}
