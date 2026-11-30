import { Suspense, useEffect, useRef, useState } from "react";
import { Button, Drawer, Spin, Tag, WorkspaceBrand, WorkspaceNavigation } from "@/components/ui";
import {
  Cloud, KeyRound, LayoutDashboard, Link2, Menu, Monitor, Orbit, Radar, Settings2, ShieldCheck, UserRound, Users,
} from "lucide-react";
import { Outlet, useLocation } from "react-router-dom";

import { useAuth } from "../auth/AuthContext";
import { AccountMenu } from "./AccountMenu";
import { ThemeToggle } from "./ThemeToggle";

const monitorLinks = [
  { to: "/dashboard", label: "工作台", icon: <LayoutDashboard /> },
  { to: "/", label: "星图态势", icon: <Orbit /> },
];
const accountGroup = {
  label: "个人账号",
  icon: <UserRound />,
  links: [{ to: "/account/keys", label: "设备密钥", icon: <KeyRound /> }],
};
const adminGroup = {
  label: "系统管理",
  icon: <Settings2 />,
  links: [
    { to: "/admin/users", label: "用户管理", icon: <Users /> },
    { to: "/admin/clients", label: "客户端管理", icon: <Monitor /> },
    { to: "/admin/seat-integration", label: "SeAT 接入", icon: <Link2 /> },
    { to: "/admin/esi-gateway", label: "ESI 网关观测", icon: <Cloud /> },
  ],
};

export function ManagementShell() {
  const { authEnabled, user } = useAuth();
  const location = useLocation();
  const isStarMap = location.pathname === "/";
  const [navigationOpen, setNavigationOpen] = useState(false);
  const navigationTrigger = useRef<HTMLButtonElement>(null);
  const groups = [...(user ? [accountGroup] : []), ...(user?.role === "admin" ? [adminGroup] : [])];
  const section = groups.find((group) => group.links.some((link) => link.to === location.pathname));
  const pageTitle = [...monitorLinks, ...groups.flatMap((group) => group.links)]
    .find((page) => page.to === location.pathname)?.label;

  useEffect(() => setNavigationOpen(false), [location.pathname, location.search]);
  useEffect(() => {
    document.title = pageTitle ? `${pageTitle} · EVE Sentry` : "EVE Sentry";
  }, [pageTitle]);
  useEffect(() => {
    const desktop = window.matchMedia("(min-width: 1001px)");
    const closeOnDesktop = () => { if (desktop.matches) setNavigationOpen(false); };
    desktop.addEventListener("change", closeOnDesktop);
    return () => desktop.removeEventListener("change", closeOnDesktop);
  }, []);

  return (
    <div className="sentry-workspace">
      <a className="management-skip-link" href="#management-content">跳到页面内容</a>
      <aside className="sentry-sidebar">
        <WorkspaceBrand label="EVE Sentry" icon={<ShieldCheck size={22} />} />
        <WorkspaceNavigation label="主导航" links={monitorLinks} groups={groups} pathname={location.pathname} initiallyExpanded />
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
        <WorkspaceNavigation label="主导航" links={monitorLinks} groups={groups} pathname={location.pathname}
          initiallyExpanded onNavigate={() => setNavigationOpen(false)} />
      </Drawer>
      <div className="sentry-main">
        <header className="sentry-topbar">
          <Button
            ref={navigationTrigger}
            className="sentry-navigation-trigger"
            aria-label="打开导航菜单"
            aria-controls="mobile-navigation"
            aria-expanded={navigationOpen}
            size="icon"
            icon={<Menu aria-hidden="true" size={18} />}
            onClick={() => setNavigationOpen(true)}
          />
          <div className="sentry-section-label">
            <span aria-hidden="true">{section?.icon ?? <Radar />}</span>
            {section?.label ?? "态势监控"}
          </div>
          <Tag className="sentry-mode" color="gray">{authEnabled ? "登录模式" : "公开模式"}</Tag>
          <div className="sentry-topbar-actions">
            <ThemeToggle />
            <AccountMenu />
          </div>
        </header>
        <main id="management-content" tabIndex={-1} className={`ui-layout-content management-content${isStarMap ? " management-content-workbench" : ""}`}>
          <Suspense fallback={<div className="sentry-page-loading"><Spin tip="正在加载页面" /></div>}>
            <Outlet />
          </Suspense>
        </main>
      </div>
    </div>
  );
}
