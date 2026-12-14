import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { Alert, Button, Descriptions, Drawer, Table, Tag, Tooltip, Typography } from "@/components/ui";
import {
  Activity, Archive, ChartNoAxesColumn, ChartPie, CircleCheck, CircleX, Flame, Gauge,
  Hourglass, ListFilter, Network, RefreshCw, Settings2, Timer, TriangleAlert, UsersRound,
} from "lucide-react";

import {
  ManagementError,
  ManagementPageHeader,
} from "../../components/ManagementPage";
import { fetchEsiGateway } from "./api";
import type { EsiGatewayHealth, EsiGatewaySnapshot } from "./types";
import { PersonnelActivity } from "./PersonnelActivity";
import { AffiliationRefresh } from "./AffiliationRefresh";
import { PersonnelSettingsPanel } from "./PersonnelSettingsPanel";
import { EsiAuthPanel } from "./EsiAuthPanel";
import { EsiGatewaySettingsPanel } from "./EsiGatewaySettingsPanel";
import { EsiGatewayStatistics } from "./EsiGatewayStatistics";
import { EsiGatewayBreakdowns } from "./EsiGatewayBreakdowns";
import "./esi-gateway-page.css";

const EMPTY_SNAPSHOT: EsiGatewaySnapshot = {
  gateway: { configured: false, reachable: false },
  resolver_cache: {},
  client_metrics: {},
};

const PROBE_LABELS = {
  pending: "等待首次探测",
  ok: "通过",
  busy: "请求池繁忙，已跳过",
  transport: "连接或传输失败",
  rate_limited: "ESI 限流",
  upstream_http: "ESI 响应异常",
  invalid_response: "星系数据异常",
  internal: "探测异常",
};

const RELAY_ERRORS = [
  ["busy", "隧道繁忙", "繁忙"],
  ["rejected", "连接拒绝", "拒绝"],
  ["connect_errors", "连接失败", "连接"],
  ["stream_errors", "流传输异常", "传输"],
] as const;

const CACHE_NAMESPACE_LABELS: Record<string, string> = {
  name: "人员名称",
  character: "角色资料",
  corporation: "军团资料",
  alliance: "联盟资料",
  system: "星系资料",
};

function numberValue(value: unknown): number {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

function measured(value: unknown): number | "—" {
  if (value === undefined || value === null || value === "") return "—";
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : "—";
}

function measuredRate(value: unknown): string {
  const rate = measured(value);
  return rate === "—" ? rate : `${Math.round(rate * 100)}%`;
}

function TunnelUsage({ active, limit }: { active?: number; limit?: number }) {
  if (active == null || !limit || !Number.isInteger(limit) || limit < 1 || limit > 16 ||
      !Number.isInteger(active) || active < 0 || active > limit) return null;
  const percent = Math.round(active / limit * 1000) / 10 + "%";
  return <div className="esi-runtime-extra esi-usage" title={`并发占用 ${active} / ${limit} · ${percent}`}>
    <span className="esi-extra-label">并发占用</span>
    <span className="esi-slots" role="meter" aria-label="隧道并发占用率" aria-valuemin={0}
      aria-valuenow={active} aria-valuemax={limit} aria-valuetext={`${active} / ${limit} · ${percent}`}>
      {Array.from({ length: limit }, (_, i) => <i key={i} data-used={i < active} />)}
    </span>
    <b>{percent}</b>
  </div>;
}

function ProbeHistory({ probe }: { probe: NonNullable<EsiGatewaySnapshot["gateway"]["probe"]> }) {
  const samples = probe.history ?? [];
  if (!samples.length) return null;
  const peak = Math.max(1, ...samples.map(point => point.elapsed_ms));
  const points = samples.map((point, index) => ({
    ...point,
    x: (index + .5) / samples.length * 100,
    y: 90 - point.elapsed_ms / peak * 80,
  }));
  const streak = probe.consecutive_failures;
  const label = `最近 ${points.length} 次 Jita 探测耗时`;
  return <div className="esi-runtime-extra esi-probe-history">
    <span className="esi-extra-label">近 {points.length} 次</span>
    <Tooltip content={<span className="esi-history-tip">
      {points.map((item, i) => <span key={i}>
        <time dateTime={item.checked_at}>{formatCheckedAt(item.checked_at)}</time>
        <span>{PROBE_LABELS[item.status]}</span><b>{item.elapsed_ms} ms</b>
      </span>)}
    </span>}>
      <span className="esi-history-plot" tabIndex={0} role="img" aria-label={label}>
        {points.length > 1 && <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
          <polyline points={points.map(p => p.x + "," + p.y).join(" ")}
            stroke="currentColor" strokeWidth="1.6" vectorEffect="non-scaling-stroke" fill="none" strokeLinejoin="round" />
        </svg>}
        {points.map((p, i) => <i key={i} aria-hidden="true" data-failed={p.status !== "ok"}
          style={{ left: p.x + "%", top: p.y + "%" }} />)}
      </span>
    </Tooltip>
    <span className="esi-streak" data-failing={!!streak} title="连续失败次数，不含繁忙跳过和冷却暂停">
      连败 <b>{streak ?? "—"}</b>
    </span>
  </div>;
}

function GatewayCount({ value }: { value?: number }) {
  if (value == null) return <>—</>;
  const full = value.toLocaleString("zh-CN");
  if (value < 10_000) return <>{full}</>;
  const compact = value.toLocaleString("zh-CN", { notation: "compact", maximumSignificantDigits: 3 });
  return <span className="esi-count" title={full}>
    <span>{full}</span><span aria-hidden="true">{compact}</span>
  </span>;
}

function GatewayRatio({ label, successes, total }: {
  label: "建连率" | "成功率";
  successes?: number;
  total?: number;
}) {
  const rate = total && total > 0 && successes != null && successes >= 0 && successes <= total
    ? successes / total : null;
  const percent = rate == null ? "—" : rate > 0 && rate < 0.001 ? "<0.1%"
    : rate < 1 && rate > 0.999 ? ">99.9%" : Math.round(rate * 1000) / 10 + "%";
  const detail = label === "建连率" ? "已成功建连 / 已完成的建连尝试" : "成功探测 / 实际探测";
  return <span className="esi-ratio" data-perfect={rate === 1}
    title={rate == null ? "无样本" : detail + " · " + successes + " / " + total}>
    {rate != null && <i className="esi-hit-ring" aria-hidden="true"
      style={{ "--esi-hit-angle": rate + "turn" } as CSSProperties} />}
    <span className="esi-metric-label">{label}</span>{percent}
    {rate != null && <span className="sr-only">（{successes}/{total}）</span>}
  </span>;
}

function cacheUsage(lookups: number, hits: number) {
  return { lookups, hits, misses: lookups - hits, hit_rate: lookups ? hits / lookups : undefined };
}

function formatUptime(value: unknown): string {
  const seconds = Math.max(0, Math.floor(numberValue(value)));
  if (seconds < 60) return `${seconds} 秒`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} 分钟`;
  const hours = Math.floor(minutes / 60);
  const remainder = minutes % 60;
  return `${hours} 小时${remainder ? ` ${remainder} 分钟` : ""}`;
}

function formatCheckedAt(value: unknown): string {
  const text = String(value || "").trim();
  if (!text) return "未知";
  const date = new Date(text);
  if (Number.isNaN(date.getTime())) return text;
  return date.toDateString() === new Date().toDateString()
    ? date.toLocaleTimeString("zh-CN", { hour12: false })
    : date.toLocaleString("zh-CN", { hour12: false });
}

function gatewayState(snapshot: EsiGatewaySnapshot): { label: string; color: "green" | "orange" | "red" | "gray" } {
  if (snapshot.gateway.transport_mode === "direct") return { label: "ESI 直连模式", color: "gray" };
  if (snapshot.gateway.transport_mode === "relay") return snapshot.gateway.reachable
    ? { label: "Relay 网关在线", color: "green" } : { label: "Relay 网关不可达", color: "red" };
  if (!snapshot.gateway.configured) return { label: "未启用远端网关", color: "gray" };
  if (snapshot.gateway.reachable) return { label: "网关在线", color: "green" };
  return { label: "网关不可达", color: "red" };
}

function healthOf(snapshot: EsiGatewaySnapshot): EsiGatewayHealth {
  return snapshot.gateway.health || {};
}

export function AdminEsiGatewayPage() {
  const [snapshot, setSnapshot] = useState<EsiGatewaySnapshot & { retainedClientMetrics?: boolean }>(EMPTY_SNAPSHOT);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [operationsOpen, setOperationsOpen] = useState(false);
  const [trafficOpen, setTrafficOpen] = useState(false);
  const [cacheOpen, setCacheOpen] = useState(false);
  const [personnelView, setPersonnelView] = useState<"activity" | "settings" | null>(null);
  const latestRequest = useRef(0);
  const requestInFlight = useRef(false);
  const hasSnapshot = snapshot !== EMPTY_SNAPSHOT;

  const load = useCallback(async (background = false) => {
    if (background && requestInFlight.current) return;
    const request = ++latestRequest.current;
    requestInFlight.current = true;
    if (!background) setLoading(true);
    try {
      const result = await fetchEsiGateway();
      // Older responses can identify the relay only in the health snapshot.
      const next: EsiGatewaySnapshot = !result.gateway.transport_mode && result.gateway.health?.transport_mode === "relay"
        ? { ...result, gateway: { ...result.gateway, transport_mode: "relay" } }
        : result;
      if (request !== latestRequest.current) return;
      setError("");
      setSnapshot((current) => {
        const keepLastHealth = next.gateway.configured
          && !next.gateway.reachable
          && current.gateway.configured
          && next.gateway.transport_mode === current.gateway.transport_mode
          && (!next.gateway.url || next.gateway.url === current.gateway.url)
          && current.gateway.health;
        const keepClientMetrics = next.gateway.transport_mode !== "relay"
          && !Object.keys(next.client_metrics || {}).length && !!Object.keys(current.client_metrics || {}).length;
        return keepLastHealth
          ? {
            ...next,
            gateway: { ...next.gateway, health: current.gateway.health },
            client_metrics: keepClientMetrics ? current.client_metrics : next.client_metrics || {},
            retainedClientMetrics: keepClientMetrics,
          }
          : next;
      });
    } catch (reason) {
      if (request === latestRequest.current) setError(reason instanceof Error ? reason.message : "ESI 网关观测数据加载失败");
    } finally {
      if (request === latestRequest.current) {
        requestInFlight.current = false;
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => { void load(true); }, 15_000);
    return () => {
      latestRequest.current += 1;
      requestInFlight.current = false;
      window.clearInterval(timer);
    };
  }, [load]);

  useEffect(() => {
    if (!hasSnapshot) return;
    const followFragment = () => {
      const id = window.location.hash.slice(1);
      if (!id.startsWith("gateway-")) return;
      if (id === "gateway-traffic") setTrafficOpen(true);
      const section = document.getElementById(id);
      const target = section?.querySelector(".esi-readings") ?? section;
      target?.scrollIntoView?.({ block: "nearest" });
    };
    followFragment();
    window.addEventListener("hashchange", followFragment);
    return () => window.removeEventListener("hashchange", followFragment);
  }, [hasSnapshot]);

  useEffect(() => {
    if (trafficOpen) document.getElementById("gateway-traffic")?.scrollIntoView?.({ block: "nearest" });
  }, [trafficOpen]);

  const health = healthOf(snapshot);
  const relayMode = snapshot.gateway.transport_mode === "relay";
  const maxErrors = Math.max(1, ...RELAY_ERRORS.flatMap(([key]) => [
    health.relay?.[key] ?? 0, health.relay?.[`${key}_5m` as const] ?? 0,
  ]));
  const relay = health.relay;
  // Only completed upstream connections have a known result. Busy and rejected
  // requests do not reach this stage, and stream errors happen after connection.
  const completed = relay?.connected != null && relay.connect_errors != null
    ? relay.connected + relay.connect_errors : undefined;
  const probe = relayMode ? snapshot.gateway.probe : undefined;
  const failedProbes = probe && probe.attempts >= probe.successes ? probe.attempts - probe.successes : undefined;
  const limits = relayMode ? snapshot.gateway.rate_limits : undefined;
  const limitCounts = [
    ["HTTP ", "420", limits?.http_420],
    ["HTTP ", "429", limits?.http_429],
    ["冷却", "拦截", limits?.cooldown_blocks],
  ] as const;
  const maxLimit = Math.max(1, ...limitCounts.map(([, , count]) => count ?? 0));
  const cooldown = limits?.remaining_seconds ?? 0;
  const affectedOperations = limits
    ? Object.keys({ ...limits.operations, ...limits.blocked_operations }).sort()
    : [];
  const directMode = snapshot.gateway.transport_mode === "direct";
  const state = gatewayState(snapshot);
  const resolverTotals = snapshot.resolver_cache?.totals || {};
  const personnelCache = snapshot.resolver_cache?.personnel;
  const archive = snapshot.resolver_cache?.archive;
  const showAffiliations = archive?.affiliation_refresh != null && archive.profiles != null;
  const backgroundPaused = archive?.scheduling?.background_refresh === false;
  const unknownArchiveMetric = archive ? "未知" : "—";
  const missingRefreshCount = archive ? 0 : "—";
  const nameNamespaceCache = snapshot.resolver_cache?.namespaces?.name;
  const archiveNamespaces = useMemo(() => {
    if (archive?.mode !== "on") return null;
    const nameHotHits = archive.hot_hits ?? 0;
    const profileHotHits = archive.hot_profile_hits ?? 0;
    // Each lookup visits memory first. An archive hit is the result of a memory miss.
    return {
      name: cacheUsage(nameHotHits + (archive.hot_misses ?? 0), nameHotHits + (archive.archive_hits ?? 0)),
      character: cacheUsage(profileHotHits + (archive.hot_profile_misses ?? 0), profileHotHits + (archive.archive_profile_hits ?? 0)),
    };
  }, [archive]);
  const businessTotals = archiveNamespaces
    ? cacheUsage(archiveNamespaces.name.lookups + archiveNamespaces.character.lookups,
        archiveNamespaces.name.hits + archiveNamespaces.character.hits)
    : snapshot.resolver_cache?.totals;
  const businessNamespaces: NonNullable<EsiGatewaySnapshot["resolver_cache"]>["namespaces"] =
    archiveNamespaces ?? snapshot.resolver_cache?.namespaces;
  const resolverCacheRows = useMemo(() => Object.entries(businessNamespaces || {})
    .map(([namespace, values]) => ({
      key: namespace,
      namespace: CACHE_NAMESPACE_LABELS[namespace] || namespace,
      lookups: measured(values.lookups),
      hits: measured(values.hits),
      misses: measured(values.misses),
      staleHits: measured(values.stale_hits),
      hitRate: measuredRate(values.lookups === 0 ? undefined : values.hit_rate),
      hitFraction: values.lookups === 0 ? undefined : values.hit_rate,
      activeEntries: measured(values.active_entries),
      staleEntries: measured(values.stale_entries),
    }))
    .sort((a, b) => numberValue(b.lookups) - numberValue(a.lookups)), [businessNamespaces]);
  const hasEndpointCounts = !!Object.keys(snapshot.client_metrics.endpoints || {}).length;
  const legacyDurations = relayMode ? undefined : snapshot.client_metrics.durations_ms;
  const latencyRows = useMemo(() => Object.entries(
    (hasEndpointCounts ? snapshot.client_metrics.endpoints : legacyDurations) || {},
  )
    .map(([endpoint, values]) => ({
      key: endpoint,
      endpoint,
      count: measured("requests" in values ? values.requests : values.count),
      hits: measured("cache_hits" in values ? values.cache_hits : undefined),
      misses: measured("cache_misses" in values ? values.cache_misses : undefined),
      last: measured("last_ms" in values
        ? values.last_ms
        : "last_latency_ms" in values ? values.last_latency_ms : values.last),
      p50: measured("p50_ms" in values ? values.p50_ms : values.p50),
      p95: measured("p95_ms" in values ? values.p95_ms : values.p95),
    }))
    .sort((a, b) => numberValue(b.count) - numberValue(a.count)), [hasEndpointCounts, snapshot.client_metrics.endpoints, legacyDurations]);
  const cacheMisses = measured(health.cache_misses ?? health.upstream_requests ?? health.requests);
  const staleSnapshot = hasSnapshot && Boolean(error);
  const savedMetrics = Boolean(snapshot.gateway.health) && (staleSnapshot || !snapshot.gateway.reachable);
  const errorRows = Object.entries(health.endpoints || {})
    .map(([endpoint, value]) => ({ endpoint, count: value.errors ?? 0 }))
    .filter(row => row.count > 0)
    .sort((a, b) => b.count - a.count || a.endpoint.localeCompare(b.endpoint));
  const nameCache = archiveNamespaces?.name ?? {
    lookups: personnelCache?.lookups ?? nameNamespaceCache?.lookups ?? resolverTotals.lookups,
    hits: personnelCache?.hits ?? nameNamespaceCache?.hits ?? resolverTotals.hits,
    misses: personnelCache?.misses ?? nameNamespaceCache?.misses ?? resolverTotals.misses,
    hit_rate: personnelCache?.hit_rate ?? nameNamespaceCache?.hit_rate ?? resolverTotals.hit_rate,
  };
  const resolverEntries = snapshot.resolver_cache?.entries || {};

  return (
    <section className="content-page account-page admin-shell ui-management-page admin-esi-gateway-page" data-view={trafficOpen ? "details" : "overview"}>
      <ManagementPageHeader title="ESI 网关" extra={
        <div className="esi-refresh">
          {snapshot.gateway.checked_at && <time title="最后检查" dateTime={snapshot.gateway.checked_at}>
            <span className="sr-only">最后检查</span>{formatCheckedAt(snapshot.gateway.checked_at)}
          </time>}
          <Button variant="ghost" size="icon-sm" title="刷新观测" aria-label="刷新观测"
            loading={loading} onClick={() => void load()} icon={<RefreshCw aria-hidden="true" />}>
            <span className="sr-only">刷新观测</span>
          </Button>
        </div>
      } />
      <ManagementError error={error} />

      <div className="esi-summary workspace-panel">
        <section className="esi-overview workspace-controls" aria-label="ESI 网关接入">
          <header className="esi-identity" aria-label="网关连接状态">
            <div className="esi-identity-title">
              <span className="esi-symbol" data-tone={hasSnapshot && !staleSnapshot ? state.color : "gray"} aria-hidden="true" />
              <h2>{staleSnapshot ? "状态待确认" : hasSnapshot ? state.label : loading ? "加载中…" : "未知"}</h2>
            </div>
            {snapshot.gateway.error && <Alert type="error" content={snapshot.gateway.error} />}
            {staleSnapshot ? <Typography.Text type="warning">上次检查：{state.label}</Typography.Text>
              : savedMetrics && <Typography.Text type="warning">上次成功检查的数据</Typography.Text>}
          </header>
          <EsiGatewaySettingsPanel onSaved={() => void load()} />
        </section>
        {relayMode ? (
          <section id="gateway-runtime" className="esi-watch" aria-label="运行状态">
            {(savedMetrics || staleSnapshot) && <p className="esi-freshness">上次观测数据</p>}
            <div className="esi-watch-grid" role="group" aria-label="运行统计">
              <section className="esi-readings esi-tunnels">
                <h2><Network aria-hidden="true" />隧道<small>TLS</small></h2>
                <div className="esi-reading">
                  <span title="当前隧道"><span className="esi-metric-label">当前隧道</span><strong>{measured(relay?.active)}
                    {relay?.max_tunnels != null && <em className="esi-tunnel-limit"> / {relay.max_tunnels}</em>}
                  </strong></span>
                  <span title="累计连接"><span>累计<span className="esi-metric-label">连接</span></span><strong><GatewayCount value={relay?.connected} /></strong></span>
                  <GatewayRatio label="建连率" successes={relay?.connected} total={completed} />
                </div>
                <TunnelUsage active={relay?.active} limit={relay?.max_tunnels} />
                <div className="esi-caption">
                  <span title="已运行"><Timer aria-hidden="true" /><span className="esi-metric-label">已运行</span>
                    {health.uptime_seconds == null ? "—" : formatUptime(health.uptime_seconds)}</span>
                  {(relay?.requests != null || relay?.attempts != null) && <div className="esi-totals">
                    <span title="累计隧道请求">请求 <b><GatewayCount value={relay.requests} /></b></span>
                    <span title="实际发起建连">尝试 <b><GatewayCount value={relay.attempts} /></b></span>
                  </div>}
                </div>
              </section>
              <section className="esi-readings esi-probe">
                <h2><Activity aria-hidden="true" />Jita 探测
                  {cooldown > 0 && !staleSnapshot && <small className="esi-paused">已暂停</small>}
                </h2>
                <div className="esi-reading">
                  <strong title="耗时"><span className="esi-metric-label">上次耗时</span>{probe?.elapsed_ms == null ? "—" : <>{probe.elapsed_ms} <em>ms</em></>}</strong>
                  <span className="esi-probe-total" title="累计探测，不含跳过">
                    <span>累计<span className="esi-metric-label">探测</span></span>
                    <strong><GatewayCount value={probe?.attempts} /></strong>
                  </span>
                  <GatewayRatio label="成功率" successes={probe?.successes} total={probe?.attempts} />
                </div>
                {probe && <ProbeHistory probe={probe} />}
                <div className="esi-caption">
                  {(!probe?.last_success_at || probe.status !== "ok") && <span
                    title={probe?.checked_at ? "上次探测 " + formatCheckedAt(probe.checked_at) : "上次探测结果"}
                    data-state={staleSnapshot ? undefined : probe?.status}>
                    {probe ? PROBE_LABELS[probe.status] ?? "未知" : "—"}
                  </span>}
                  {probe?.last_success_at !== undefined ? <span className="esi-last-success" title="最近成功探测">
                    <CircleCheck aria-hidden="true" className="esi-ok" />
                    <span>最近成功</span>
                    {probe.last_success_at
                      ? <time dateTime={probe.last_success_at}>{formatCheckedAt(probe.last_success_at)}</time>
                      : "—"}
                  </span> : probe?.checked_at && <time dateTime={probe.checked_at}>{formatCheckedAt(probe.checked_at)}</time>}
                  {probe && failedProbes != null && <div className="esi-totals">
                    <span title="探测成功"><CircleCheck className="esi-ok" aria-hidden="true" /><span className="sr-only">成功</span><b><GatewayCount value={probe.successes} /></b></span>
                    <span title="探测失败"><CircleX className={failedProbes ? "esi-failed" : undefined} aria-hidden="true" /><span className="sr-only">失败</span><b><GatewayCount value={failedProbes} /></b></span>
                  </div>}
                </div>
              </section>
              <div id="gateway-errors" role="group" aria-label="异常">
                <section className="esi-readings">
                  <h2><TriangleAlert aria-hidden="true" />隧道异常<small className="esi-error-key"><span>5 分钟</span> / <span>累计</span></small></h2>
                  <dl className="esi-errors">
                    {RELAY_ERRORS.map(([key, label, short]) => {
                      const recent = health.relay?.[`${key}_5m` as const];
                      const total = health.relay?.[key];
                      return <div key={key} data-active={!!recent && !savedMetrics}>
                        <dt title={label} aria-label={label}>{short}</dt>
                        <dd>
                          <span className="esi-error-bar" aria-hidden="true">
                            {total != null && <i style={{ width: total / maxErrors * 100 + "%" }} />}
                            {recent != null && <b style={{ width: recent / maxErrors * 100 + "%" }} />}
                          </span>
                          <span><strong>{measured(recent)}</strong> / {measured(total)}</span>
                        </dd>
                      </div>;
                    })}
                  </dl>
                </section>
                <section className="esi-readings esi-throttle">
                  <h2><Gauge aria-hidden="true" />限流累计
                    {affectedOperations.length > 0 && (
                      <button type="button" className="esi-tool" aria-haspopup="dialog" onClick={() => setOperationsOpen(true)}>
                        受限接口 {affectedOperations.length}<ListFilter aria-hidden="true" />
                      </button>
                    )}
                  </h2>
                  <dl className="esi-limits">
                    {limitCounts.map(([prefix, label, count]) => (
                      <div key={label}>
                        <dt title={prefix + label}><span>{prefix}</span>{label}</dt>
                        <dd>
                          <span className="esi-error-bar" aria-hidden="true">
                            {count != null && <i style={{ width: count / maxLimit * 100 + "%" }} />}
                          </span>
                          {measured(count)}
                        </dd>
                      </div>
                    ))}
                  </dl>
                  <div className="esi-caption">
                    <span className={cooldown > 0 && !staleSnapshot ? "esi-paused" : undefined} title="冷却剩余">
                      <Hourglass aria-hidden="true" /><span className="esi-metric-label">冷却剩余</span>{limits ? `${cooldown} 秒` : "—"}
                    </span>
                  </div>
                </section>
                <Drawer title="受限接口" className="esi-drawer" open={operationsOpen} onClose={() => setOperationsOpen(false)}>
                  {limits && affectedOperations.length ? <Descriptions column={1} data={affectedOperations.map(name => ({
                    label: name === "probe" ? "Jita 探测" : name === "other" ? "其他接口" : name,
                    value: [
                      limits.operations[name] && `${limits.operations[name]} 次限流`,
                      limits.blocked_operations?.[name] && `${limits.blocked_operations[name]} 次拦截`,
                    ].filter(Boolean).join(" · "),
                  }))} /> : "暂无受限接口"}
                </Drawer>
              </div>
            </div>
          </section>
        ) : (
          <section id="gateway-runtime" className="esi-standard" aria-label="运行状态">
            <EsiGatewayStatistics snapshot={snapshot} cacheTotals={businessTotals} stale={staleSnapshot} retainedHealth={savedMetrics} />
            {snapshot.gateway.configured && !directMode ? (
              <Descriptions className="esi-runtime-facts" data={[
                { label: "服务", value: health.service || "—" },
                { label: "版本", value: health.version || "—" },
                { label: "运行时间", value: health.uptime_seconds == null ? "—" : formatUptime(health.uptime_seconds) },
                { label: "近 60 秒请求率", value: health.request_rate_per_second == null ? "—" : `${health.request_rate_per_second.toFixed(2)} req/s` },
                { label: "限流", value: health.rate_limit_per_second == null ? "—" : `${health.rate_limit_per_second} req/s` },
                { label: "最近上游延迟 (ms)", value: measured(health.latency_ms?.last) },
                { label: "当前缓存条目", value: measured(health.cache_entries) },
                { label: "缓存未命中", value: cacheMisses },
                { label: "上游请求", value: measured(health.upstream_requests ?? health.requests) },
              ]} />
            ) : (
              <Typography.Text type="secondary">{hasSnapshot
                ? directMode ? "通过 ESI 直连处理请求" : "使用本地 ESI 后端"
                : loading ? "加载中…" : "暂无运行数据"}</Typography.Text>
            )}
            <section id="gateway-errors" aria-label="异常">
              {snapshot.gateway.configured && !directMode && <>
                <Typography.Text type="secondary">最近错误　{health.last_error_at != null
                  ? new Date(health.last_error_at * 1000).toLocaleString("zh-CN", { hour12: false }) : "—"}</Typography.Text>
                {errorRows.length > 0 && <Table className="workspace-data-table" rowKey="endpoint" pagination={false} size="small" data={errorRows}
                  columns={[{ title: "端点", dataIndex: "endpoint" }, { title: "错误次数", dataIndex: "count" }]} />}
              </>}
            </section>
          </section>
        )}
      </div>

      <div className="esi-dashboard workspace-panel">
        <div className="esi-management">
          <EsiAuthPanel />
          <section id="gateway-personnel" className="esi-service" aria-label="人员档案">
            <div className="esi-service-body">
              <h2>
                <Archive aria-hidden="true" />人员档案
                {showAffiliations && <small className="esi-profile-count" title="档案总人数">
                  {archive.profiles?.toLocaleString("zh-CN")} 人
                </small>}
                {archive ? <Tag color={archive.degraded || backgroundPaused ? "orange" : "green"}>
                  {archive.degraded ? "刷新退避中" : archive.mode === "shadow" ? "影子模式" :
                    backgroundPaused ? "后台已暂停" : archive.scheduling?.background_refresh ? "自动刷新" : "已启用"}
                </Tag> : <span className="esi-muted">暂无指标</span>}
              </h2>
              {archive && !showAffiliations && <div className="esi-caption">
                <span title="长期人员档案"><UsersRound aria-hidden="true" /><span className="esi-metric-label">档案</span><strong>{archive.profiles?.toLocaleString("zh-CN") ?? "统计中"}</strong></span>
                <span title="内存热点"><Flame aria-hidden="true" /><span className="esi-metric-label">热点</span><strong>{archive.hot_profiles?.toLocaleString("zh-CN") ?? "—"}</strong></span>
                <span title="待处理姓名"><Hourglass aria-hidden="true" /><span className="esi-metric-label">待处理</span><strong>{archive.pending_names ?? "—"}</strong></span>
                <span title="成功刷新"><CircleCheck aria-hidden="true" className="esi-ok" /><span className="esi-metric-label">刷新成功</span><strong>{archive.refresh_success ?? 0}</strong></span>
                <span title="刷新失败"><CircleX aria-hidden="true" className={archive.refresh_errors ? "esi-failed" : undefined} /><span className="esi-metric-label">刷新失败</span><strong>{archive.refresh_errors ?? 0}</strong></span>
              </div>}
            </div>
            <div className="esi-service-tools">
              <button type="button" className="esi-tool" title="档案统计" aria-label="档案统计"
                aria-haspopup="dialog" onClick={() => setPersonnelView("activity")}><ChartNoAxesColumn aria-hidden="true" /></button>
              <button type="button" className="esi-tool" title="人员档案配置" aria-label="人员档案配置"
                aria-haspopup="dialog" onClick={() => setPersonnelView("settings")}><Settings2 aria-hidden="true" /></button>
            </div>
            {showAffiliations && <AffiliationRefresh archive={archive} checkedAt={snapshot.gateway.checked_at} failed={!!error} />}
            {archive?.activity_counts && <PersonnelActivity counts={archive.activity_counts} />}
          </section>
        </div>
        <section id="gateway-traffic" aria-label="请求与缓存">
          <EsiGatewayBreakdowns expanded={trafficOpen} onToggle={() => setTrafficOpen(open => !open)}
            endpoints={latencyRows} caches={resolverCacheRows}
            totals={businessTotals} transport={snapshot.transport_metrics}
            transportMode={snapshot.gateway.transport_mode}
            samplesOnly={!hasEndpointCounts} archiveEnabled={!!archiveNamespaces}
            stale={staleSnapshot} retainedEndpoints={Boolean(snapshot.retainedClientMetrics)} loading={!hasSnapshot && loading}>
            <button type="button" className="esi-tool" aria-haspopup="dialog" onClick={() => setCacheOpen(true)}
              title={archiveNamespaces ? "档案命中统计" : "名单缓存统计"} aria-label={archiveNamespaces ? "档案命中统计" : "名单缓存统计"}>
              <ChartPie aria-hidden="true" />
            </button>
            <Drawer title={archiveNamespaces ? "档案命中统计" : "名单缓存统计"} className="esi-drawer"
              open={cacheOpen} onClose={() => setCacheOpen(false)}>
              <Descriptions column={{ xs: 1, sm: 2 }} data={[
                { label: archiveNamespaces ? "名称查询" : "名单查询", value: measured(nameCache.lookups) },
                { label: archiveNamespaces ? "名称缓存命中" : "名单缓存命中", value: measured(nameCache.hits) },
                { label: archiveNamespaces ? "名称缓存未命中" : "名单缓存未命中", value: measured(nameCache.misses) },
                { label: archiveNamespaces ? "名称命中率" : "名单命中率", value: measuredRate(nameCache.lookups === 0 ? undefined : nameCache.hit_rate) },
                ...(archiveNamespaces ? [
                  { label: "名称内存命中", value: archive?.hot_hits ?? 0 },
                  { label: "名称档案命中", value: archive?.archive_hits ?? 0 },
                  { label: "资料内存命中", value: archive?.hot_profile_hits ?? 0 },
                  { label: "资料档案命中", value: archive?.archive_profile_hits ?? 0 },
                ] : [
                  { label: "名单新鲜命中", value: measured(personnelCache?.fresh_hits) },
                  { label: "名单过期命中", value: measured(personnelCache?.stale_hits) },
                  { label: "名单负缓存命中", value: measured(personnelCache?.negative_hits) },
                  { label: "近 60 秒名单查询率", value: personnelCache?.lookup_rate_per_second == null
                    ? "—" : `${personnelCache.lookup_rate_per_second.toFixed(2)} req/s` },
                  { label: "有效缓存条目", value: measured(resolverEntries.active) },
                  { label: "过期缓存条目", value: measured(resolverEntries.stale) },
                ]),
              ]} />
            </Drawer>
          </EsiGatewayBreakdowns>
        </section>
      </div>
      <Drawer title="档案统计" className="esi-drawer" open={personnelView === "activity"} onClose={() => setPersonnelView(null)}>
        <div className="archive-activity">
          <div className="archive-state">
            {archive
              ? <Tag color={archive.degraded ? "orange" : "green"}>{archive.degraded ? "刷新退避中，保留成功缓存" : archive.mode === "shadow" ? "影子模式，仍使用旧读取链路" : "档案服务运行中"}</Tag>
              : <Typography.Text type="secondary">未启用人员档案或暂无指标</Typography.Text>}
          </div>
          <Descriptions border column={{ xs: 1, sm: 2, lg: 3 }} data={[
            { label: "长期人员档案", value: archive ? archive.profiles ?? "统计中" : "—" },
            { label: "内存缓存人数", value: archive?.hot_profiles ?? unknownArchiveMetric },
            { label: "待处理姓名", value: archive?.pending_names ?? unknownArchiveMetric },
            { label: "后台执行槽", value: archive?.background_slots ?? unknownArchiveMetric },
            { label: "成功刷新", value: archive?.refresh_success ?? missingRefreshCount },
            { label: "刷新失败", value: archive?.refresh_errors ?? missingRefreshCount },
            { label: "丢弃迟到结果", value: archive?.late_results ?? missingRefreshCount },
          ]} />
          <Table className="workspace-data-table" pagination={false} size="small" rowKey={(row) => `${row.priority}:${row.kind}`}
            data={archive?.due_by_priority || []}
            noDataElement={archive ? "暂无到期刷新任务" : "暂无任务数据"}
            columns={[
              { title: "任务类型", dataIndex: "kind" },
              { title: "优先级", dataIndex: "priority", render: (value) => `P${value}` },
              { title: "到期数量", dataIndex: "count" },
            ]} />
        </div>
      </Drawer>
      <Drawer title="人员档案配置" className="esi-drawer esi-personnel-settings"
        open={personnelView === "settings"} onClose={() => setPersonnelView(null)}>
        <PersonnelSettingsPanel />
      </Drawer>
    </section>
  );
}
