import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Alert, Avatar, Descriptions, Drawer, Empty, Spin, Table, Tag, Typography, type TableColumnProps } from "@/components/ui";
import { Badge } from "@/components/ui/mira/badge";
import { Button } from "@/components/ui/mira/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/mira/card";
import { Empty as MiraEmpty, EmptyDescription, EmptyHeader, EmptyMedia } from "@/components/ui/mira/empty";
import { RefreshCw as IconRefresh } from "lucide-react";
import {
  ChevronRight,
  CircleDot,
  MapPin,
  MonitorCheck,
  Orbit,
  ShieldAlert,
  TriangleAlert,
  UserRound,
  type LucideIcon,
} from "lucide-react";

import { buildTacticalGraph } from "../workbench/tacticalGraph";
import type { BootstrapPayload } from "../workbench/types";
import { deriveClientHealth } from "../clients/clientHealth";
import { PilotLink, SnapshotTime, SystemLink } from "./QuickIntelLinks";
import { WindowToolbar, useDesktopWindow } from "../shell/WindowToolbar";
import { dashboardAlert, mergeDashboardAlerts, type DashboardAlert } from "./dashboardAlerts";
import { useDashboardLiveData } from "./useDashboardLiveData";

import "./overview.css";

interface ClientStatusRow {
  id: string;
  nodeLabel: string;
  accountName: string;
  clientLabel: string;
  systemName: string;
  status: "monitoring" | "warning" | "offline" | "incomplete";
  lastSeen?: string;
}

function formatTime(value?: string): string {
  if (!value) return "-";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleString("zh-CN", { hour12: false });
}

function AnimatedCount({ value }: { value: number }) {
  const number = useRef<HTMLSpanElement>(null);
  const previousValue = useRef(value);

  useLayoutEffect(() => {
    const previous = previousValue.current;
    previousValue.current = value;
    if (previous === value || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

    const offset = value > previous ? 6 : -6;
    const animation = number.current?.animate?.(
      [{ opacity: 0.35, transform: `translateY(${offset}px)` }, { opacity: 1, transform: "translateY(0)" }],
      { duration: 220, easing: "ease-out" },
    );
    return () => animation?.cancel();
  }, [value]);

  return <span className="overview-count-number" ref={number}>{value}</span>;
}

function PilotPortrait({ id, size }: { id?: number | null; size: number }) {
  const [loadedId, setLoadedId] = useState<number>();

  return <span className="overview-pilot-photo" aria-hidden="true">
    <Avatar size={size} className="overview-pilot-avatar">
      <UserRound size={Math.round(size * 0.55)} />
      {id && <img key={id} alt="" loading="lazy" decoding="async" referrerPolicy="no-referrer"
        src={`https://images.evetech.net/characters/${id}/portrait?size=64`}
        data-loaded={id === loadedId} onLoad={() => setLoadedId(id)} />}
    </Avatar>
  </span>;
}

function clientStatusRows(bootstrap: BootstrapPayload): ClientStatusRow[] {
  return (bootstrap.clients?.heartbeats || [])
    .filter((heartbeat) => String(heartbeat.client_type || "") === "detector_client")
    .flatMap((heartbeat, heartbeatIndex) => {
      const details = typeof heartbeat.details === "object" && heartbeat.details !== null
        ? heartbeat.details as Record<string, unknown>
        : {};
      const id = String(heartbeat.client_id || `client-${heartbeatIndex}`);
      const online = heartbeat.online === true;
      const health = deriveClientHealth(heartbeat);
      const rawTargets = Array.isArray(details.targets) ? details.targets : [];
      const targets = rawTargets.length > 0
        ? rawTargets
        : details.monitoring !== false ? [{}] : [];
      const clientVersion = String(details.client_version || "").trim();
      const clientLabel = String(details.host || heartbeat.label || id).trim();
      const lastSeen = String(
        heartbeat.seen_at
        || heartbeat.last_seen_at
        || heartbeat.received_at
        || details.last_success_at
        || "",
      ) || undefined;
      return targets.flatMap((target, targetIndex) => {
        const value = target && typeof target === "object"
          ? target as Record<string, unknown>
          : {};
        if (value.monitoring === false) return [];
        const accountName = String(
          value.character_name || value.source_instance || value.window_title || "",
        ).trim();
        const systemName = String(
          value.system_name || heartbeat.system_name || details.system_name || details.system || "",
        ).trim();
        const runtimeStatus = String(value.runtime_status || "").trim().toLowerCase();
        const targetHasError = Boolean(String(value.last_error || "").trim())
          || ["error", "failed", "failure", "exception"].includes(runtimeStatus);
        return [{
          id: `${id}:${String(value.client_id || targetIndex)}`,
          nodeLabel: "",
          accountName: accountName || "未上报账号",
          clientLabel: `${clientLabel || id}${clientVersion ? ` · ${clientVersion}` : ""}`,
          systemName: systemName || "未知星系",
          status: !online
            ? "offline"
            : targetHasError || health.state === "warning"
              ? "warning"
              : accountName && systemName ? "monitoring" : "incomplete",
          lastSeen,
        } satisfies ClientStatusRow];
      });
    })
    .sort((left, right) => (
      Number(left.status === "monitoring") - Number(right.status === "monitoring")
      || left.accountName.localeCompare(right.accountName)
    ))
    .map((row, index) => ({ ...row, nodeLabel: `监控节点 ${index + 1}` }));
}

function coverageStatusTag(status: ClientStatusRow["status"]) {
  if (status === "monitoring") return <Tag color="green">监控中</Tag>;
  if (status === "warning") return <Tag color="red">运行异常</Tag>;
  if (status === "offline") return <Tag color="orange">客户端离线</Tag>;
  return <Tag color="gray">信息待补全</Tag>;
}

function OverviewEmpty({ icon: Icon, children }: { icon: LucideIcon; children: ReactNode }) {
  return <MiraEmpty className="overview-empty">
    <EmptyHeader>
      <EmptyMedia variant="icon"><Icon aria-hidden="true" /></EmptyMedia>
      <EmptyDescription>{children}</EmptyDescription>
    </EmptyHeader>
  </MiraEmpty>;
}

export function DashboardPage() {
  const desktop = useDesktopWindow();
  const [detailId, setDetailId] = useState<string | null>(null);
  const [roster, setRoster] = useState<DashboardAlert | null>(null);
  const coverageRef = useRef<HTMLDetailsElement>(null);
  const detailTrigger = useRef<HTMLButtonElement | null>(null);
  const rosterTrigger = useRef<HTMLButtonElement | null>(null);
  const eventsHeading = useRef<HTMLHeadingElement>(null);
  const timeline = useRef<HTMLOListElement>(null);
  const timelineAnchor = useRef<{ key: string; offset: number } | null>(null);
  const { bootstrapQuery, events, live } = useDashboardLiveData();
  const graphData = useMemo(
    () => bootstrapQuery.data
      ? buildTacticalGraph(bootstrapQuery.data, null, { includeHostileCards: false })
      : { links: [], nodes: [] },
    [bootstrapQuery.data],
  );
  const systemNodes = graphData.nodes.filter((node) => node.kind === "system");
  const systems = systemNodes
    .filter((node) => node.hostileCount > 0)
    .sort((left, right) => right.hostileCount - left.hostileCount || left.name.localeCompare(right.name));
  const clients = useMemo(
    () => bootstrapQuery.data ? clientStatusRows(bootstrapQuery.data) : [],
    [bootstrapQuery.data],
  );
  const liveAlerts = useMemo(() => {
    const snapshotAlerts = (bootstrapQuery.data?.alerts || []).map(dashboardAlert).filter((item) => item !== null);
    const scope = bootstrapQuery.data?.monitoring_scope;
    if (!scope?.enabled) return mergeDashboardAlerts(events, snapshotAlerts);
    const monitored = new Set(scope.systems.map((system) => system.name.toLowerCase()));
    const inScope = (alert: DashboardAlert) => monitored.has(alert.systemName.toLowerCase());
    return mergeDashboardAlerts(events.filter(inScope), snapshotAlerts.filter(inScope));
  }, [bootstrapQuery.data?.alerts, bootstrapQuery.data?.monitoring_scope, events]);
  useLayoutEffect(() => {
    const list = timeline.current;
    const anchor = timelineAnchor.current;
    if (!list || !anchor) return;
    const row = Array.from(list.children).find((item) =>
      item instanceof HTMLLIElement && item.dataset.alertKey === anchor.key);
    if (row instanceof HTMLLIElement) list.scrollTop = row.offsetTop - anchor.offset;
  }, [liveAlerts]);
  const currentHostiles = systemNodes.reduce((sum, node) => sum + node.hostileCount, 0);
  const onlineSystems = systemNodes.filter((node) => node.monitorOnlineCount > 0).length;
  const abnormalNodes = clients.filter(
    (client) => client.status === "warning" || client.status === "offline",
  ).length;
  const coveredSystems = new Set(
    clients.map((client) => client.systemName).filter((name) => name !== "未知星系"),
  ).size;
  const hasData = Boolean(bootstrapQuery.data);
  useEffect(() => {
    const showLinkedCoverage = () => {
      if (window.location.hash === "#coverage" && coverageRef.current) {
        coverageRef.current.open = true;
        coverageRef.current.scrollIntoView?.({ block: "start" });
      }
    };
    showLinkedCoverage();
    window.addEventListener("hashchange", showLinkedCoverage);
    return () => window.removeEventListener("hashchange", showLinkedCoverage);
  }, []);
  const selectedClient = clients.find((client) => client.id === detailId);
  const snapshotNow = bootstrapQuery.dataUpdatedAt || Date.now();
  const refreshing = bootstrapQuery.isFetching;
  const initialFeedback = refreshing ? "加载中" : "数据暂不可用";
  const systemEmptyLabel = bootstrapQuery.isError ? "敌情数据更新异常"
    : onlineSystems > 0 ? "监控范围内无敌对" : "暂无在线监控";
  const lastUpdated = hasData ? new Date(bootstrapQuery.dataUpdatedAt) : null;
  const lastUpdatedISO = lastUpdated?.toISOString();
  const lastUpdatedLabel = lastUpdated?.toDateString() === new Date().toDateString()
    ? lastUpdated.toLocaleTimeString("zh-CN", { hour12: false })
    : formatTime(lastUpdatedISO);
  const hasThreatCounts = hasData && (currentHostiles > 0 || onlineSystems > 0);

  const clientColumns: TableColumnProps<ClientStatusRow>[] = [
    { title: "监控节点", dataIndex: "nodeLabel", render: (value: string, row: ClientStatusRow) => <button className="console-data-link" onClick={(event) => { detailTrigger.current = event.currentTarget; setDetailId(row.id); }} aria-label={`查看${value}详情`}>{value}</button> },
    { title: "所在星系", dataIndex: "systemName", render: (value: string) => <SystemLink name={value} /> },
    { title: "监控客户端", dataIndex: "clientLabel", render: (value: string) => <Typography.Text ellipsis={{ showTooltip: true }}>{value}</Typography.Text> },
    { title: "状态", dataIndex: "status", render: (value: ClientStatusRow["status"]) => coverageStatusTag(value) },
    { title: "最后上报", dataIndex: "lastSeen", render: (value?: string) => <SnapshotTime value={value} now={snapshotNow} /> },
  ];

  const actions = (
    <div className="workspace-page-actions dashboard-actions">
      <Button variant="ghost" size="icon" asChild>
        <a href="#coverage" title="跳到监控覆盖" aria-label="跳到监控覆盖" onClick={() => {
          const coverage = coverageRef.current;
          if (coverage) {
            coverage.open = true;
            coverage.querySelector("summary")?.focus({ preventScroll: true });
          }
        }}>
          <MonitorCheck aria-hidden="true" />
        </a>
      </Button>
      <Button className="dashboard-refresh" variant="outline" size="icon" disabled={refreshing}
        title="刷新实时数据" aria-label="刷新实时数据" aria-busy={refreshing} onClick={() => void bootstrapQuery.refetch()}>
        <IconRefresh aria-hidden="true" className={refreshing ? "motion-safe:animate-spin" : undefined} />
        <span className="sr-only">刷新实时数据</span>
      </Button>
      <Button asChild><a href="/"><MapPin data-icon="inline-start" aria-hidden="true" />打开星图</a></Button>
    </div>
  );
  const status = (
    <div className="overview-status" data-stale={bootstrapQuery.isError}>
      {hasData && <Badge variant="secondary" className="overview-connection" data-live={live}>{live ? "实时" : "定时刷新"}</Badge>}
      {lastUpdated ? (
        <span title={`最近成功获取 ${formatTime(lastUpdatedISO)}`}>
          <span className="sr-only">最近成功获取 </span>
          <time dateTime={lastUpdatedISO}>{lastUpdatedLabel}</time>
        </span>
      ) : <span>{refreshing ? "正在获取数据" : "尚未获取实时数据"}</span>}
    </div>
  );

  return (
    <div className="dashboard-page">
      <WindowToolbar>
        <header className="workspace-page-heading dashboard-header">
          <div className="workspace-page-title"><h1>工作台</h1></div>
          {desktop && <>{status}{actions}</>}
        </header>
      </WindowToolbar>
      <section className="overview-board" aria-label="实时敌情" aria-busy={!hasData && refreshing}>
        {bootstrapQuery.isError && hasData && <div className="overview-data-warning" role="alert">
          <TriangleAlert size={16} aria-hidden="true" />
          刷新失败，当前显示上次数据
        </div>}
        {!desktop && <div className="overview-mobile-tools">{status}{actions}</div>}
        <div className="overview-columns">
          <Card className="overview-card overview-systems" role="region" aria-labelledby="live-system-heading">
            <CardHeader className="overview-panel-header overview-systems-header">
              <CardTitle><h2 id="live-system-heading"><CircleDot size={17} aria-hidden="true" />当前敌对星系</h2></CardTitle>
              <div className="overview-metrics" role="group" aria-label="当前敌情统计">
                <div className="overview-metric" data-active={currentHostiles > 0} title="敌对人数">
                  <span className="overview-metric-icon overview-metric-pilot" aria-hidden="true" />
                  <dl>
                    <dt className="sr-only">敌对人数</dt>
                    <dd>{hasThreatCounts ? <AnimatedCount value={currentHostiles} /> : "—"}</dd>
                  </dl>
                </div>
                <div className="overview-metric" title="有敌星系">
                  <span className="overview-metric-icon overview-metric-system" aria-hidden="true" />
                  <dl>
                    <dt className="sr-only">有敌星系</dt>
                    <dd>{hasThreatCounts ? <AnimatedCount value={systems.length} /> : "—"}</dd>
                  </dl>
                </div>
              </div>
            </CardHeader>
            <CardContent className="overview-panel-body">
              {!hasData ? (
                <div className="overview-initial">
                  {refreshing ? <div role="status"><Spin /><p>{initialFeedback}</p></div>
                    : <OverviewEmpty icon={CircleDot}>{initialFeedback}</OverviewEmpty>}
                </div>
              ) : systems.length ? (
                <div className="overview-system-scroll" role="region" aria-label="当前敌对星系列表" tabIndex={0}>
                  <div className="overview-system-columns" aria-hidden="true">
                    <span>星系</span><span>人数</span><span>操作</span>
                  </div>
                  <ul className="overview-list" role="list">
                    {systems.map((system) => <li className="overview-system" key={system.id}>
                      <div className="overview-system-title">
                        <span className="overview-system-glyph"><Orbit size={16} aria-hidden="true" /></span>
                        <strong>{system.name}</strong>
                      </div>
                      <div className="overview-system-count-cell">
                        <Badge variant="outline" className="overview-hostiles"><AnimatedCount value={system.hostileCount} /> 人</Badge>
                      </div>
                      <Button asChild variant="outline" size="sm" className="overview-system-map">
                        <a href={`/?system=${encodeURIComponent(system.name)}`} aria-label={`在星图查看 ${system.name}`}>
                          <MapPin data-icon="inline-start" aria-hidden="true" />星图
                        </a>
                      </Button>
                    </li>)}
                  </ul>
                </div>
              ) : <OverviewEmpty icon={CircleDot}>{systemEmptyLabel}</OverviewEmpty>}
            </CardContent>
          </Card>
          <Card className="overview-card overview-events" role="region" aria-labelledby="live-events-heading">
            <CardHeader className="overview-panel-header">
              <CardTitle><h2 id="live-events-heading" ref={eventsHeading} tabIndex={-1}><ShieldAlert size={17} aria-hidden="true" />最新告警事件</h2></CardTitle>
            </CardHeader>
            <CardContent className="overview-panel-body">
              {liveAlerts.length ? (
                <ol className="overview-timeline" ref={timeline} role="list" tabIndex={0} aria-label="最新告警事件列表" onScroll={(event) => {
                  const list = event.currentTarget;
                  const row = list.scrollTop > 0
                    ? Array.from(list.children).find((item) => item instanceof HTMLLIElement && item.offsetTop + item.offsetHeight > list.scrollTop)
                    : undefined;
                  timelineAnchor.current = row instanceof HTMLLIElement && row.dataset.alertKey
                    ? { key: row.dataset.alertKey, offset: row.offsetTop - list.scrollTop }
                    : null;
                }}>
                  {liveAlerts.map((alert) => <li key={alert.key} data-alert-key={alert.key}>
                    <div className="overview-event-title">
                      <SystemLink name={alert.systemName} />
                      <Badge variant="secondary" className="overview-event-count" data-active={alert.count !== null && alert.count > 0}>
                        {alert.count === null ? (alert.pilots.length ? `已识别 ${alert.pilots.length} 人` : "—") : `${alert.count} 人`}
                      </Badge>
                    </div>
                    <SnapshotTime value={alert.createdAt} now={snapshotNow} />
                    {alert.pilots.length > 0 ? <button type="button" className="overview-event-roster"
                      aria-label={`查看 ${alert.systemName} 告警名单，${alert.pilots.length} 人`} onClick={(event) => {
                        rosterTrigger.current = event.currentTarget;
                        setRoster(alert);
                      }}>
                      <span className="overview-event-pilots">
                        {alert.pilots.slice(0, 3).map((pilot) => <span className="overview-event-pilot" key={pilot.name}>
                          <PilotPortrait id={pilot.character_id} size={18} />
                          <span className="overview-event-pilot-name">{pilot.name}</span>
                        </span>)}
                      </span>
                      {alert.pilots.length > 3 && <span>+{alert.pilots.length - 3}</span>}
                      <ChevronRight size={13} aria-hidden="true" />
                    </button> : alert.count !== 0 && <span className="overview-event-empty-roster">暂无名单</span>}
                  </li>)}
                </ol>
              ) : <OverviewEmpty icon={ShieldAlert}>{hasData ? "暂无告警" : initialFeedback}</OverviewEmpty>}
            </CardContent>
          </Card>
        </div>
      </section>
      <Card className="overview-card overview-coverage">
        <CardContent className="overview-coverage-content">
          <details className="console-fold coverage-fold" ref={coverageRef} open={desktop}>
            <summary id="coverage">
              <span className="coverage-label">
                <span className="fold-title"><MonitorCheck size={16} aria-hidden="true" />监控覆盖</span>
                {abnormalNodes > 0 && <span className="coverage-warning">异常节点 <b>{abnormalNodes}</b></span>}
              </span>
              {hasData && <span>{clients.length} 个节点
                {coveredSystems > 0 && coveredSystems !== onlineSystems && ` · 覆盖 ${coveredSystems} 个星系`} · {onlineSystems > 0
                  ? `在线监控 ${onlineSystems} 个星系`
                  : <span className="coverage-warning">暂无在线监控</span>}
              </span>}
            </summary>
            {clients.length > 0 ? (
              <div className="overview-coverage-list" role="region" aria-label="监控节点列表" tabIndex={0}>
                <Table<ClientStatusRow> border={false} columns={clientColumns} data={clients} rowKey="id" />
              </div>
            ) : <OverviewEmpty icon={MonitorCheck}>{hasData ? "暂无监控节点" : initialFeedback}</OverviewEmpty>}
          </details>
        </CardContent>
      </Card>
      <Drawer title={roster ? `${roster.systemName} 告警名单` : "告警名单"}
        open={roster !== null} onClose={() => setRoster(null)} width="min(460px, 94vw)"
        restoreFocus={() => (rosterTrigger.current?.isConnected ? rosterTrigger.current : eventsHeading.current)?.focus()}>
        {roster && <>
          <p className="overview-roster-total">
            {roster.count !== null && `敌对 ${roster.count} 人`}
            {roster.count !== roster.pilots.length && <>{roster.count !== null && " · "}名单 {roster.pilots.length} 人</>}
          </p>
          <ul className="overview-roster-list">
            {roster.pilots.map((pilot) => <li key={pilot.name}>
              <PilotPortrait id={pilot.character_id} size={28} />
              <PilotLink name={pilot.name} id={pilot.character_id ?? undefined} />
            </li>)}
          </ul>
        </>}
      </Drawer>
      <Drawer title="监控节点详情" open={detailId !== null} onClose={() => setDetailId(null)}
        restoreFocus={() => detailTrigger.current?.focus()} width="min(460px, 94vw)">
        {selectedClient ? <div className="console-node-detail">
          {bootstrapQuery.isError ? <Alert type="warning" content="更新失败，以下为上次数据。" /> : null}
          <Descriptions data={[
            { label: "节点", value: selectedClient.nodeLabel },
            { label: "监控角色", value: selectedClient.accountName },
            { label: "客户端", value: selectedClient.clientLabel },
            { label: "所在星系", value: <SystemLink name={selectedClient.systemName} /> },
            { label: "状态", value: coverageStatusTag(selectedClient.status) },
            { label: "最后上报", value: formatTime(selectedClient.lastSeen) },
          ]} />
        </div> : <Empty description="该节点已不在当前列表中，请关闭后刷新查看" />}
      </Drawer>
    </div>
  );
}
