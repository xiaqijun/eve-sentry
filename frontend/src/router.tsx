import { Button, Card, Space, Spin, Typography } from "@/components/ui";
import { lazy, Suspense } from "react";
import { createBrowserRouter, isRouteErrorResponse, Link, Navigate, useRouteError } from "react-router-dom";
import { ProtectedRoute } from "./features/auth/RouteGuards";
import { ManagementShell } from "./features/shell/ManagementShell";

const DashboardPage = lazy(() => import("./features/dashboard/DashboardPage").then(({ DashboardPage }) => ({ default: DashboardPage })));
const WorkbenchPage = lazy(() => import("./features/workbench/WorkbenchPage").then(({ WorkbenchPage }) => ({ default: WorkbenchPage })));
const CombatAnalysisPage = lazy(() => import("./features/combat-analysis/CombatAnalysisPage").then(({ CombatAnalysisPage }) => ({ default: CombatAnalysisPage })));
const AdminEsiGatewayPage = lazy(() => import("./features/auth/AdminEsiGatewayPage").then(({ AdminEsiGatewayPage }) => ({ default: AdminEsiGatewayPage })));
const AdminClientsPage = lazy(() => import("./features/auth/AdminClientsPage").then(({ AdminClientsPage }) => ({ default: AdminClientsPage })));
const AdminUsersPage = lazy(() => import("./features/auth/AdminUsersPage").then(({ AdminUsersPage }) => ({ default: AdminUsersPage })));
const AdminSeatIntegrationPage = lazy(() => import("./features/auth/AdminSeatIntegrationPage").then(({ AdminSeatIntegrationPage }) => ({ default: AdminSeatIntegrationPage })));
const AdminBotIntegrationsPage = lazy(() => import("./features/auth/AdminBotIntegrationsPage").then(({ AdminBotIntegrationsPage }) => ({ default: AdminBotIntegrationsPage })));
const LoginPage = lazy(() => import("./features/auth/LoginPage").then(({ LoginPage }) => ({ default: LoginPage })));

function RouteErrorPage() {
  const error = useRouteError();
  const message = isRouteErrorResponse(error)
    ? `${error.status} ${error.statusText}`
    : error instanceof Error ? error.message : "页面加载失败";
  return (
    <main className="route-error-page">
      <Card>
        <Space direction="vertical" size="medium">
          <h1>页面暂时无法显示</h1>
          <Typography.Text type="secondary">{message}</Typography.Text>
          <Space>
            <Button variant="default" onClick={() => window.location.reload()}>重新加载</Button>
            <Button asChild><Link to="/dashboard">返回工作台</Link></Button>
          </Space>
        </Space>
      </Card>
    </main>
  );
}

export const router = createBrowserRouter([
  {
    path: "/",
    element: <ProtectedRoute allowWhenAuthDisabled><ManagementShell /></ProtectedRoute>,
    errorElement: <RouteErrorPage />,
    children: [
      { index: true, element: <WorkbenchPage /> },
      { path: "dashboard", element: <DashboardPage /> },
      { path: "combat-analysis", element: <ProtectedRoute><CombatAnalysisPage /></ProtectedRoute> },
      ...["account", "account/keys", "account/security"].map((path) => ({
        path,
        element: <ProtectedRoute><Navigate replace to="/dashboard" state={{ openAccountSettings: true }} /></ProtectedRoute>,
      })),
      { path: "admin", element: <Navigate replace to="/admin/users" /> },
      { path: "admin/users", element: <ProtectedRoute admin><AdminUsersPage /></ProtectedRoute> },
      { path: "admin/clients", element: <ProtectedRoute admin><AdminClientsPage /></ProtectedRoute> },
      { path: "admin/seat-integration", element: <ProtectedRoute admin><AdminSeatIntegrationPage /></ProtectedRoute> },
      { path: "admin/bot-integrations", element: <ProtectedRoute admin><AdminBotIntegrationsPage /></ProtectedRoute> },
      { path: "admin/esi-gateway", element: <ProtectedRoute admin><AdminEsiGatewayPage /></ProtectedRoute> },
    ],
  },
  {
    path: "/login",
    element: <Suspense fallback={<main className="sentry-page-loading"><Spin tip="正在加载登录页" /></main>}><LoginPage /></Suspense>,
    errorElement: <RouteErrorPage />,
  },
]);
