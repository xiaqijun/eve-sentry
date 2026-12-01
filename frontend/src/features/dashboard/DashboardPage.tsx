import { useEffect, useMemo, useRef, useState } from "react";
import { Alert, Button, Descriptions, Drawer, Empty, PageHeading, Spin, Table, Tag, Typography, type TableColumnProps } from "@/components/ui";
import { RefreshCw as IconRefresh } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import {
  ChevronDown,
  CircleDot,
  MonitorCheck,
  RadioTower,
  Radar,
  ShieldAlert,
} from "lucide-react";

import { fetchBootstrap } from "../workbench/api";
import {
  buildTacticalGraph,
  type TacticalGraphNode,
} from "../workbench/tacticalGraph";
import type {
  AlertItem,
  BootstrapPayload,
  VerifiedCharacter,
} from "../workbench/types";
import { deriveClientHealth } from "../clients/clientHealth";
import { intelFeedback } from "../workbench/intelFeedback";
import { PilotLink, SnapshotTime, SystemLink } from "./QuickIntelLinks";
import { WindowToolbar } from "../shell/WindowToolbar";

import "./overview.css";

const REFRESH_INTERVAL_MS = 15000;

interface LiveSystemRow {
  id: string;
  name: string;
  hostileCount: number;
  monitorOnlineCount: number;
  names: string[];
  lastSeen?: string;
}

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

function latestTime(values: Array<string | undefined>): string | undefined {
  return values
    .filter((value): value is string => Boolean(value))
    .sort((left, right) => new Date(right).getTime() - new Date(left).getTime())[0];
}

function currentRedAlerts(bootstrap: BootstrapPayload): AlertItem[] {
  return bootstrap.alerts.filter((alert) => alert.classification === "red");
}

function liveSystemRows(
  bootstrap: BootstrapPayload,
  systemNodes: TacticalGraphNode[],
): LiveSystemRow[] {
  const alerts = currentRedAlerts(bootstrap);
  return systemNodes
    .filter((node) => node.kind === "system" && node.hostileCount > 0)
    .map((node) => {
      const matchingAlerts = alerts.filter((alert) => (
        (node.systemId !== null && alert.system_id === node.systemId)
        || String(alert.system_name || "").trim() === node.name
      ));
      const characters = matchingAlerts.flatMap(
        (alert) => alert.verified_characters || [],
      );
      const names = [...new Set([
        ...characters.map((item) => item.name),
        ...matchingAlerts.flatMap((alert) => alert.names || []),
      ].map((name) => String(name).trim()).filter(Boolean))];
      const activeTimes = (bootstrap.active_intel || [])
        .filter((item) => (
          item.active !== false
          && (item.system_id === node.systemId || item.system_name === node.name)
        ))
        .map((item) => item.last_seen_at);
      return {
        id: node.id,
        name: node.name,
        hostileCount: node.hostileCount,
        monitorOnlineCount: node.monitorOnlineCount,
        names,
        lastSeen: latestTime([
          ...matchingAlerts.map((alert) => alert.created_at),
          ...activeTimes,
        ]),
      };
    })
    .sort((left, right) => (
      right.hostileCount - left.hostileCount
      || left.name.localeCompare(right.name)
    ));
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

export function DashboardPage() {
  const [detailId, setDetailId] = useState<string | null>(null);
  const [eventsOpen, setEventsOpen] = useState(false);
  const coverageRef = useRef<HTMLDetailsElement>(null);
  const detailTrigger = useRef<HTMLButtonElement | null>(null);
  const bootstrapQuery = useQuery({
    queryKey: ["bootstrap"],
    queryFn: fetchBootstrap,
    refetchInterval: REFRESH_INTERVAL_MS,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });
  const graphData = useMemo(
    () => bootstrapQuery.data
      ? buildTacticalGraph(bootstrapQuery.data, null, { includeHostileCards: false })
      : { links: [], nodes: [] },
    [bootstrapQuery.data],
  );
  const systemNodes = graphData.nodes.filter((node) => node.kind === "system");
  const systems = useMemo(
    () => bootstrapQuery.data ? liveSystemRows(bootstrapQuery.data, systemNodes) : [],
    [bootstrapQuery.data, systemNodes],
  );
  const clients = useMemo(
    () => bootstrapQuery.data ? clientStatusRows(bootstrapQuery.data) : [],
    [bootstrapQuery.data],
  );
  const allHeartbeats = bootstrapQuery.data?.clients?.heartbeats || [];
  const liveAlerts = (bootstrapQuery.data ? currentRedAlerts(bootstrapQuery.data) : [])
    .sort((left, right) => (
      new Date(right.created_at || 0).getTime() - new Date(left.created_at || 0).getTime()
    ));
  const currentHostiles = systemNodes.reduce((sum, node) => sum + node.hostileCount, 0);
  const onlineSystems = systemNodes.filter((node) => node.monitorOnlineCount > 0).length;
  const abnormalClients = allHeartbeats.filter(
    (client) => deriveClientHealth(client).isException,
  ).length;
  const coveredSystems = new Set(
    clients.map((client) => client.systemName).filter((name) => name !== "未知星系"),
  ).size;
  const hasData = Boolean(bootstrapQuery.data);
  useEffect(() => {
    if (!hasData) return;
    const showLinkedCoverage = () => {
      if (window.location.hash === "#coverage" && coverageRef.current) {
        coverageRef.current.open = true;
        coverageRef.current.scrollIntoView?.({ block: "start" });
      }
    };
    showLinkedCoverage();
    window.addEventListener("hashchange", showLinkedCoverage);
    return () => window.removeEventListener("hashchange", showLinkedCoverage);
  }, [hasData]);
  const selectedClient = clients.find((client) => client.id === detailId);
  const snapshotNow = bootstrapQuery.dataUpdatedAt || Date.now();
  const pilotIds = new Map(liveAlerts.flatMap((alert) => alert.verified_characters || [])
    .filter((pilot) => pilot.character_id > 0).map((pilot) => [pilot.name, pilot.character_id]));
  const refreshing = bootstrapQuery.isFetching;
  const updateLabel = bootstrapQuery.isError ? "更新失败"
    : refreshing ? "正在更新" : "每 15 秒更新";

  const alertColumns: TableColumnProps<AlertItem>[] = [
    { title: "时间", dataIndex: "created_at", width: 110, render: (value?: string) => <SnapshotTime value={value} now={snapshotNow} /> },
    { title: "星系", dataIndex: "system_name", width: 110, render: (value?: string) => <SystemLink name={value} /> },
    { title: "已验证人员 · zKill", dataIndex: "verified_characters", render: (value?: VerifiedCharacter[]) => (value || []).length > 0 ? <span className="table-token-list">{(value || []).map((item) => <PilotLink key={item.character_id} name={item.name} id={item.character_id} />)}</span> : "等待身份补全" },
  ];
  const clientColumns: TableColumnProps<ClientStatusRow>[] = [
    { title: "监控节点", dataIndex: "nodeLabel", width: 112, render: (value: string, row: ClientStatusRow) => <button className="console-data-link" onClick={(event) => { detailTrigger.current = event.currentTarget; setDetailId(row.id); }} aria-label={`查看${value}详情`}>{value}</button> },
    { title: "所在星系", dataIndex: "systemName", width: 96, render: (value: string) => <SystemLink name={value} /> },
    { title: "监控客户端", dataIndex: "clientLabel", render: (value: string) => <Typography.Text ellipsis={{ showTooltip: true }}>{value}</Typography.Text> },
    { title: "状态", dataIndex: "status", width: 92, render: (value: ClientStatusRow["status"]) => coverageStatusTag(value) },
    { title: "最后上报", dataIndex: "lastSeen", width: 110, render: (value?: string) => <SnapshotTime value={value} now={snapshotNow} /> },
  ];

  return (
    <div className="dashboard-page">
      <WindowToolbar><PageHeading title="工作台" className="dashboard-header" actions={
        <>
          <Button variant="default" asChild><a href="/">打开星图</a></Button>
          <Button icon={<IconRefresh />} loading={refreshing} variant="outline" onClick={() => void bootstrapQuery.refetch()}>刷新实时数据</Button>
        </>
      } /></WindowToolbar>
      {bootstrapQuery.isError ? (
        <Alert type="error" content={hasData
          ? "刷新失败，以下为上次成功获取的数据，不代表最新态势。请刷新后重试。"
          : "实时态势数据加载失败，请刷新后重试。"} />
      ) : null}

      <section className="overview-board" aria-label="实时敌情" aria-busy={!hasData && refreshing}>
        <header className="overview-summary">
          <div className="overview-readout threat-total" data-active={hasData && currentHostiles > 0}>
            <div className="overview-radar"><Radar size={28} strokeWidth={1.5} aria-hidden="true" /></div>
            <div><span>当前敌对人数</span><strong>{hasData ? currentHostiles : "—"}</strong></div>
          </div>
          <dl className="overview-facts">
            <div><dt>有敌星系</dt><dd>{hasData ? systems.length : "—"}</dd></div>
            <div><dt>在线监控星系</dt><dd>{hasData ? onlineSystems : "—"}</dd></div>
          </dl>
        </header>
        <div className="overview-columns">
          <section className="overview-systems" aria-labelledby="live-system-heading">
            <h2 id="live-system-heading">当前敌对星系</h2>
            {!hasData ? (
              <div className="overview-initial">
                {refreshing ? <div role="status"><Spin /><p>正在获取监控与敌情数据…</p></div>
                  : <Empty description="数据暂不可用，请点击上方刷新重试" />}
              </div>
            ) : systems.length ? (
              <ul className="overview-list">
                {systems.map((system) => <li className="overview-system" key={system.id}>
                  <CircleDot className="overview-system-icon" size={21} strokeWidth={1.6} aria-hidden="true" />
                  <div className="overview-system-info">
                    <div className="overview-system-title"><SystemLink name={system.name} /><span className="overview-hostiles">{system.hostileCount} 人</span></div>
                    <div className="overview-pilots">{system.names.length ? system.names.map((name) => <PilotLink key={name} name={name} id={pilotIds.get(name)} />) : "等待身份补全"}</div>
                  </div>
                  <div className="overview-system-meta"><SnapshotTime value={system.lastSeen} now={snapshotNow} />
                    <span><RadioTower size={13} aria-hidden="true" />在线节点 {system.monitorOnlineCount}</span></div>
                </li>)}
              </ul>
            ) : <Empty description={intelFeedback(hasData, bootstrapQuery.isError, onlineSystems)} />}
          </section>
          {hasData && <section className="overview-events" aria-labelledby="live-events-heading">
            <h2 id="live-events-heading"><button type="button" aria-expanded={eventsOpen} aria-controls="live-event-details"
              onClick={() => setEventsOpen(!eventsOpen)}><ShieldAlert size={16} aria-hidden="true" />最新告警事件（{liveAlerts.length} 条）<ChevronDown size={15} aria-hidden="true" /></button></h2>
            {liveAlerts.length ? <>
              {!eventsOpen && <ol className="overview-timeline">{liveAlerts.slice(0, 3).map((alert) => <li key={alert.id}>
                <span className="overview-tick" aria-hidden="true" />
                <div><SystemLink name={alert.system_name} /><span className="overview-event-names">{alert.names?.join("、") || alert.verified_characters?.map((pilot) => pilot.name).join("、") || "等待身份补全"}</span></div>
                <SnapshotTime value={alert.created_at} now={snapshotNow} />
              </li>)}</ol>}
              <div id="live-event-details" hidden={!eventsOpen}>{eventsOpen &&
                <Table<AlertItem> border={false} columns={alertColumns} data={liveAlerts} pagination={liveAlerts.length > 8 ? { pageSize: 8, size: "mini" } : false} rowKey="id" />
              }</div>
            </> : <div id="live-event-details"><Empty description="没有实时敌对告警" /></div>}
          </section>}
        </div>
        <footer className="overview-status" role="status">
          <span data-stale={bootstrapQuery.isError}>{updateLabel}</span>
          {hasData && bootstrapQuery.isError ? <span>上次数据</span> : null}
          <span>{hasData ? `最近成功获取：${formatTime(new Date(bootstrapQuery.dataUpdatedAt).toISOString())}` : "尚未获取实时数据"}</span>
        </footer>
      </section>
      <div className="overview-coverage">
        {hasData && <details className="console-fold coverage-fold" id="coverage" ref={coverageRef}>
          <summary>
            <span className="fold-title"><MonitorCheck size={16} aria-hidden="true" />监控覆盖</span>
            <span>{clients.length} 个节点 · {coveredSystems} 个星系</span>
            <span data-alert={abnormalClients > 0}>异常客户端 <b>{abnormalClients}</b></span>
          </summary>
          {clients.length > 0 ? (
            <Table<ClientStatusRow> border={false} columns={clientColumns} data={clients} pagination={clients.length > 8 ? { pageSize: 8, size: "mini" } : false} rowKey="id" scroll={{ x: 620 }} />
          ) : <Empty description={<span>尚未收到监控节点覆盖信息<br />请先在客户端开启监控，再刷新查看。</span>} />}
        </details>}
      </div>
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
