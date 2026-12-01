import { Alert, Avatar, Button, PageHeading, Tag } from "@/components/ui";
import { RefreshCw as IconRefresh } from "lucide-react";
import { WindowToolbar } from "../features/shell/WindowToolbar";

export function ManagementPageHeader({
  title,
  subtitle,
  kicker,
  loading = false,
  onRefresh,
  refreshLabel = "刷新",
  extra,
}: {
  title: string;
  subtitle?: string;
  kicker?: string;
  loading?: boolean;
  onRefresh?: () => void;
  refreshLabel?: string;
  extra?: React.ReactNode;
}) {
  return (
    <WindowToolbar><PageHeading title={title} kicker={kicker} subtitle={subtitle} className="content-page-header" actions={extra || onRefresh ? (
      <>
        {extra}
        {onRefresh ? (
          <Button icon={<IconRefresh />} loading={loading} variant="outline" onClick={onRefresh}>
            {refreshLabel}
          </Button>
        ) : null}
      </>
    ) : null} /></WindowToolbar>
  );
}

export function ManagementError({ error }: { error: string }) {
  return error ? (
    <div aria-live="assertive" className="ui-page-alert" role="alert">
      <Alert closable={false} content={error} type="error" />
    </div>
  ) : null;
}

export function ManagementSummary({
  ariaLabel,
  items,
}: {
  ariaLabel: string;
  items: Array<{ label: string; value: number | string }>;
}) {
  return (
    <dl className="management-facts" aria-label={ariaLabel}>
      {items.map(({ label, value }) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
    </dl>
  );
}

export function AccountStatusTag({ status }: { status: "active" | "disabled" }) {
  return <Tag color={status === "active" ? "green" : "red"}>{status === "active" ? "正常" : "已禁用"}</Tag>;
}

export function KeyStatusTag({ status }: { status: "active" | "revoked" }) {
  return <Tag color={status === "active" ? "green" : "red"}>{status === "active" ? "有效" : "已吊销"}</Tag>;
}

export function UserIdentity({ displayName, username }: { displayName: string; username: string }) {
  const name = displayName || username;
  return (
    <div className="ui-user-identity management-user-cell">
      <Avatar size={32}>{name.slice(0, 1).toUpperCase()}</Avatar>
      <span><strong>{name}</strong><small>@{username}</small></span>
    </div>
  );
}
