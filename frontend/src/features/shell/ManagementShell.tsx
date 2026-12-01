import { Suspense, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Button, Drawer, Spin, WorkspaceBrand } from "@/components/ui";
import {
  Cloud, KeyRound, LayoutDashboard, Link2, PanelLeft, Monitor, Orbit, Radar, Users,
} from "lucide-react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { ToolbarSlot, useDesktopWindow } from "./WindowToolbar";

import { useAuth } from "../auth/AuthContext";
import { AccountMenu } from "./AccountMenu";
import { ThemeToggle } from "./ThemeToggle";

const monitorLinks = [
  { to: "/dashboard", label: "工作台", icon: <LayoutDashboard />, tint: "blue" },
  { to: "/", label: "星图态势", icon: <Orbit />, tint: "indigo" },
];
const resourceLinks = [
  { to: "/admin/users", label: "用户管理", icon: <Users />, tint: "coral" },
  { to: "/admin/clients", label: "客户端管理", icon: <Monitor />, tint: "aqua" },
];
const connectionLinks = [
  { to: "/admin/seat-integration", label: "SeAT 接入", icon: <Link2 />, tint: "teal" },
  { to: "/admin/esi-gateway", label: "ESI 网关观测", icon: <Cloud />, tint: "slate" },
];
const keyLink = { to: "/account/keys", label: "设备密钥", icon: <KeyRound />, tint: "amber" };

function SourceList({ pathname, children }: { pathname: string; children: ReactNode }) {
  const navRef = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const nav = navRef.current;
    if (!nav) return;
    const active = nav.querySelector<HTMLElement>('[aria-current="page"]');
    const positionSelection = () => {
      if (!active?.offsetHeight) {
        delete nav.dataset.positioned;
        return;
      }
      const top = active.getBoundingClientRect().top - nav.getBoundingClientRect().top;
      nav.style.setProperty("--selection-top", top + "px");
      nav.style.setProperty("--selection-height", active.offsetHeight + "px");
      nav.dataset.positioned = "true";
    };
    positionSelection();
    if (!active || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(positionSelection);
    observer.observe(nav);
    observer.observe(active);
    return () => observer.disconnect();
  }, [pathname]);
  return <nav ref={navRef} className="source-list" aria-label="主导航">
    <span className="source-selection" aria-hidden="true" />
    {children}
  </nav>;
}

export function ManagementShell() {
  const { authEnabled, user } = useAuth();
  const location = useLocation();
  const isStarMap = location.pathname === "/";
  const [navigationOpen, setNavigationOpen] = useState(false);
  const navigationTrigger = useRef<HTMLButtonElement>(null);
  const desktop = useDesktopWindow();
  const [toolbar, setToolbar] = useState<HTMLDivElement | null>(null);
  const admin = user?.role === "admin";
  const groups = [
    { label: "监控", links: monitorLinks },
    { label: "管理", links: admin ? resourceLinks : [] },
    { label: "设置", links: [...(user ? [keyLink] : []), ...(admin ? connectionLinks : [])] },
  ].filter(group => group.links.length);
  const currentPage = groups.flatMap(group => group.links)
    .find((page) => page.to === location.pathname);
  const pageTitle = currentPage?.label;

  useEffect(() => setNavigationOpen(false), [location.pathname, location.search]);
  useEffect(() => {
    document.title = pageTitle ? `${pageTitle} · EVE Sentry` : "EVE Sentry";
  }, [pageTitle]);
  useEffect(() => { if (desktop) setNavigationOpen(false); }, [desktop]);

  const navigation = <SourceList pathname={location.pathname}>
    {groups.map(group => <section key={group.label} aria-label={group.label}>
      <h2>{group.label}</h2>
      {group.links.map(item => <NavLink end to={item.to} key={item.to} className="workspace-nav-link"
        onClick={() => setNavigationOpen(false)}>
        <span className="source-icon" data-tint={item.tint} aria-hidden="true">{item.icon}</span>
        {item.label}
      </NavLink>)}
    </section>)}
  </SourceList>;
  const accountTools = <div className="window-account-tools"><AccountMenu /><ThemeToggle /></div>;
  const mode = authEnabled ? "登录模式" : "公开模式";

  return (
    <div className="sentry-workspace">
      <a className="management-skip-link" href="#management-content">跳到页面内容</a>
      <aside className="sentry-sidebar">
        <WorkspaceBrand label="EVE Sentry" icon={<Radar size={24} />} />
        {navigation}
        {desktop && <footer className="sidebar-account"><small>{mode}</small>{accountTools}</footer>}
      </aside>
      <Drawer
        className="sentry-navigation-drawer"
        title="页面导航"
        placement="left"
        width="min(320px, 88vw)"
        id="mobile-navigation"
        open={navigationOpen}
        onClose={() => setNavigationOpen(false)}
        restoreFocus={() => navigationTrigger.current?.focus()}
      >
        {navigation}
        <small className="navigation-mode">{mode}</small>
      </Drawer>
      <div className="sentry-main">
        <div className="sentry-topbar">
          <Button
            ref={navigationTrigger}
            className="sentry-navigation-trigger"
            aria-label="打开导航菜单"
            aria-controls="mobile-navigation"
            aria-expanded={navigationOpen}
            size="icon"
            variant="ghost"
            icon={<PanelLeft aria-hidden="true" size={18} />}
            onClick={() => setNavigationOpen(true)}
          />
          {desktop && currentPage && <span className="source-icon pane-page-icon" data-tint={currentPage.tint} aria-hidden="true">{currentPage.icon}</span>}
          <div className="window-toolbar-slot" ref={setToolbar} />
          {!desktop && <><span className="sr-only">{mode}</span>{accountTools}</>}
        </div>
        <main id="management-content" tabIndex={-1} className={`ui-layout-content management-content${isStarMap ? " management-content-workbench" : ""}`}>
          <Suspense fallback={<div className="sentry-page-loading"><Spin tip="正在加载页面" /></div>}>
            <ToolbarSlot.Provider value={toolbar}><Outlet /></ToolbarSlot.Provider>
          </Suspense>
        </main>
      </div>
    </div>
  );
}
