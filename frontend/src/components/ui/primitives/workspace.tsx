import { useId, useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import { Collapsible } from "radix-ui";
import { NavLink } from "react-router-dom";
import { cn } from "@/lib/utils";
import { Card } from "./presentation";
import "./workspace.css";

export function WorkspaceBrand({ label, icon }: { label: string; icon: ReactNode }) {
  return <div className="workspace-brand">
    <span className="workspace-brand-icon" aria-hidden="true">{icon}</span>
    <strong>{label}</strong>
  </div>;
}

type NavigationLink = { to: string; label: string; icon: ReactNode };
type NavigationGroup = { label: string; icon: ReactNode; links: NavigationLink[] };

export function WorkspaceNavigation({ label, links, groups, pathname, initiallyExpanded, onNavigate }: {
  label: string;
  links: NavigationLink[];
  groups: NavigationGroup[];
  pathname: string;
  initiallyExpanded?: boolean;
  onNavigate?: () => void;
}) {
  const id = useId();
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const link = ({ to, label, icon }: NavigationLink) => (
    <NavLink key={to} className="workspace-nav-link" to={to} end onClick={onNavigate}>
      <span className="workspace-nav-icon" aria-hidden="true">{icon}</span>
      <span>{label}</span>
    </NavLink>
  );

  return <nav className="workspace-nav" aria-label={label}>
    {links.map(link)}
    {groups.map((group, index) => {
      const active = group.links.some(({ to }) => to === pathname);
      const open = expanded[group.label] ?? (initiallyExpanded || active);
      const groupId = `${id}-${index}`;
      return <div className="workspace-nav-group" key={group.label}>
        <button type="button" className="workspace-nav-trigger" data-active={active}
          aria-expanded={open} aria-controls={groupId}
          onClick={() => setExpanded((current) => ({ ...current, [group.label]: !open }))}>
          <span className="workspace-nav-icon" aria-hidden="true">{group.icon}</span>
          <span>{group.label}</span>
          <ChevronDown size={16} className="workspace-nav-chevron" aria-hidden="true" />
        </button>
        <div id={groupId} className="workspace-nav-children" hidden={!open}>{group.links.map(link)}</div>
      </div>;
    })}
  </nav>;
}

export function PageHeading({ title, subtitle, kicker, actions, className }: {
  title: string;
  subtitle?: ReactNode;
  kicker?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return <header className={cn("workspace-page-heading", className)}>
    <div className="workspace-page-title">
      {kicker ? <span className="workspace-page-kicker">{kicker}</span> : null}
      <h1>{title}</h1>
      {subtitle ? <p>{subtitle}</p> : null}
    </div>
    {actions ? <div className="workspace-page-actions">{actions}</div> : null}
  </header>;
}

type Metric = { label: string; value: ReactNode; icon?: ReactNode; tone?: "danger" };

export function MetricValue({ label, value, icon, tone }: Metric) {
  return <div className="workspace-metric">
    <div>
      <span className="workspace-metric-label">{label}</span>
      <div className="workspace-metric-value" data-tone={tone}>{value}</div>
    </div>
    {icon ? <span className="workspace-metric-icon" aria-hidden="true">{icon}</span> : null}
  </div>;
}

export function MetricCards({ label, items, className }: { label: string; items: Metric[]; className?: string }) {
  return <section aria-label={label} className={cn("workspace-metrics", className)}>
    {items.map((item) => <Card key={item.label} className="workspace-metric-card"><MetricValue {...item} /></Card>)}
  </section>;
}

export function Disclosure({ title, children, className }: { title: ReactNode; children: ReactNode; className?: string }) {
  return <Collapsible.Root className={cn("workspace-disclosure", className)}>
    <Collapsible.Trigger className="workspace-disclosure-trigger">
      {title}<ChevronDown size={16} className="workspace-nav-chevron" aria-hidden="true" />
    </Collapsible.Trigger>
    <Collapsible.Content className="workspace-disclosure-content">{children}</Collapsible.Content>
  </Collapsible.Root>;
}
