import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Alert, Button, Card, Descriptions, Space, Table, Tabs, TabsContent, TabsList, TabsTrigger, Tag, Typography } from "@/components/ui";
import { Activity, Archive, ChevronDown, Database, Network, TriangleAlert } from "lucide-react";

import {
  ManagementError,
  ManagementPageHeader,
  ManagementSummary,
} from "../../components/ManagementPage";
import { fetchEsiGateway } from "./api";
import type { EsiGatewayHealth, EsiGatewaySnapshot } from "./types";
import { PersonnelSettingsPanel } from "./PersonnelSettingsPanel";
import { EsiAuthPanel } from "./EsiAuthPanel";
import { GatewayMetricTable } from "./GatewayMetricTable";
import { EsiGatewaySettingsPanel } from "./EsiGatewaySettingsPanel";
import { EsiGatewayStatistics } from "./EsiGatewayStatistics";
import { EsiGatewayBreakdowns } from "./EsiGatewayBreakdowns";
import "./esi-gateway-page.css";

const GATEWAY_SECTIONS = [
  { id: "gateway-runtime", label: "运行状态", compact: "运行" },
  { id: "gateway-connection", label: "ESI 授权", compact: "授权" },
  { id: "gateway-traffic", label: "缓存与请求", compact: "流量" },
  { id: "gateway-personnel", label: "人员档案", compact: "档案" },
  { id: "gateway-errors", label: "异常", compact: "异常" },
];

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
  ["busy", "隧道繁忙"],
  ["rejected", "连接拒绝"],
  ["connect_errors", "连接失败"],
  ["stream_errors", "流传输异常"],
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
  return Number.isNaN(date.getTime()) ? text : date.toLocaleString("zh-CN", { hour12: false });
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
  const latestRequest = useRef(0);
  const requestInFlight = useRef(false);
  const [fragment, setFragment] = useState(() => window.location.hash);
  const selectedSection = GATEWAY_SECTIONS.find(({ id }) => fragment === "#" + id);
  const detailsOpen = Boolean(selectedSection);
  const activeSection = selectedSection?.id ?? "gateway-runtime";

  function showSection(id: string | null) {
    const hash = id ? "#" + id : "";
    if (window.location.hash !== hash) {
      window.history.pushState(window.history.state, "", window.location.pathname + window.location.search + hash);
    }
    setFragment(hash);
  }

  const load = useCallback(async (background = false) => {
    if (background && requestInFlight.current) return;
    const request = ++latestRequest.current;
    requestInFlight.current = true;
    if (!background) setLoading(true);
    try {
      const next = await fetchEsiGateway();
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
    const followFragment = () => setFragment(window.location.hash);
    window.addEventListener("hashchange", followFragment);
    followFragment();
    return () => window.removeEventListener("hashchange", followFragment);
  }, []);

  const health = healthOf(snapshot);
  const relayMode = snapshot.gateway.transport_mode === "relay";
  const probe = relayMode ? snapshot.gateway.probe : undefined;
  const limits = relayMode ? snapshot.gateway.rate_limits : undefined;
  const cooldown = limits?.remaining_seconds ?? 0;
  const affectedOperations = limits
    ? Object.keys({ ...limits.operations, ...limits.blocked_operations }).sort()
    : [];
  const directMode = snapshot.gateway.transport_mode === "direct";
  const state = gatewayState(snapshot);
  const resolverTotals = snapshot.resolver_cache?.totals || {};
  const personnelCache = snapshot.resolver_cache?.personnel;
  const archive = snapshot.resolver_cache?.archive;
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
  const cacheRate = measuredRate(health.cache_hit_rate);
  const hasSnapshot = snapshot !== EMPTY_SNAPSHOT;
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
    <section className="content-page account-page admin-shell ui-management-page admin-esi-gateway-page">
      <ManagementPageHeader
        loading={loading}
        refreshLabel="刷新观测"
        title="ESI 网关"
        onRefresh={() => void load()}
        extra={<Button variant="outline" className="esi-details-toggle" aria-expanded={detailsOpen} aria-controls="esi-observation-panels"
          onClick={() => showSection(detailsOpen ? null : activeSection)}>
          网关详情<ChevronDown aria-hidden="true" />
        </Button>}
      />
      <ManagementError error={error} />

      <section className="esi-overview workspace-panel workspace-controls" aria-label="ESI 网关接入">
        <header className="esi-identity" aria-label="网关连接状态">
          <div className="esi-identity-title">
            <span className="esi-symbol" data-tone={hasSnapshot && !staleSnapshot ? state.color : "gray"} aria-hidden="true"><Network size={20} /></span>
            <h2>{staleSnapshot ? "状态待确认" : hasSnapshot ? state.label : loading ? "加载中…" : "未知"}</h2>
          </div>
          <dl className="esi-status-facts">
            <div><dt>最后检查</dt><dd>{snapshot.gateway.checked_at
              ? <time dateTime={snapshot.gateway.checked_at}>{formatCheckedAt(snapshot.gateway.checked_at)}</time> : "—"}</dd></div>
          </dl>
          {snapshot.gateway.error && <Alert type="error" content={snapshot.gateway.error} />}
          {staleSnapshot ? <Typography.Text type="warning">上次检查：{state.label}</Typography.Text>
            : savedMetrics && <Typography.Text type="warning">上次成功检查的数据</Typography.Text>}
          {probe && !staleSnapshot && (
            <Typography.Text type={cooldown || !["ok", "pending"].includes(probe.status) ? "warning" : "secondary"}>
              {cooldown ? `限流冷却剩余 ${cooldown} 秒，探测暂停` : `Jita 上次探测 · ${PROBE_LABELS[probe.status] ?? "未知"}`}
            </Typography.Text>
          )}
        </header>
        <EsiGatewaySettingsPanel onSaved={() => void load()} />
      </section>
      <div className="esi-statbar workspace-panel workspace-stat-values">
        <EsiGatewayStatistics snapshot={snapshot} cacheTotals={businessTotals} stale={staleSnapshot} retainedHealth={savedMetrics} />
      </div>
      {!detailsOpen && (
        <EsiGatewayBreakdowns endpoints={latencyRows} caches={resolverCacheRows}
          totals={businessTotals} transport={snapshot.transport_metrics}
          transportMode={snapshot.gateway.transport_mode}
          samplesOnly={!hasEndpointCounts}
          stale={staleSnapshot} retainedEndpoints={Boolean(snapshot.retainedClientMetrics)} loading={!hasSnapshot && loading} />
      )}
      <div className="esi-diagnostics workspace-panel" hidden={!detailsOpen}>
        <Tabs id="esi-observation-panels" className="esi-observations workspace-panel-tabs" hidden={!detailsOpen}
          value={activeSection} onValueChange={showSection} aria-label="网关观测">
          <div className="esi-observation-heading">
            <TabsList variant="line" aria-label="网关页面导航">
              {GATEWAY_SECTIONS.map(({ id, label, compact }) => (
                <TabsTrigger key={id} value={id} aria-controls={id} aria-label={label}>
                  <span className="esi-tab-label">{label}</span>
                  <span className="esi-tab-compact" aria-hidden="true">{compact}</span>
                </TabsTrigger>
              ))}
            </TabsList>
          </div>
          <TabsContent forceMount value="gateway-runtime" hidden={activeSection !== "gateway-runtime"} id="gateway-runtime" className="gateway-section">
            {snapshot.gateway.configured && !directMode ? (
              <Descriptions className="esi-runtime-facts" data={[
                { label: "传输模式", value: relayMode ? "Relay TLS 转发" : "业务网关" },
                { label: "运行时间", value: health.uptime_seconds == null ? "—" : formatUptime(health.uptime_seconds) },
                ...(relayMode ? [
                  { label: "当前隧道", value: measured(health.relay?.active) },
                  { label: "已建立连接", value: measured(health.relay?.connected) },
                  { label: "Jita 上次探测", value: probe ? PROBE_LABELS[probe.status] ?? "未知" : "—" },
                  { label: "探测时间", value: probe?.checked_at ? formatCheckedAt(probe.checked_at) : "—" },
                  { label: "探测耗时", value: probe?.elapsed_ms == null ? "—" : `${probe.elapsed_ms} ms` },
                  { label: "探测成功率", value: probe?.attempts
                    ? `${measuredRate(probe.successes / probe.attempts)}（${probe.successes}/${probe.attempts}）` : "—" },
                  { label: "共享冷却剩余", value: limits ? `${cooldown} 秒` : "—" },
                ] : [
                  { label: "服务", value: health.service || "—" },
                  { label: "版本", value: health.version || "—" },
                  { label: "近 60 秒请求率", value: health.request_rate_per_second == null ? "—" : `${health.request_rate_per_second.toFixed(2)} req/s` },
                  { label: "限流", value: health.rate_limit_per_second == null ? "—" : `${health.rate_limit_per_second} req/s` },
                  { label: "最近上游延迟 (ms)", value: measured(health.latency_ms?.last) },
                  { label: "平均上游延迟 (ms)", value: measured(health.latency_ms?.average) },
                  { label: "缓存命中率", value: cacheRate },
                  { label: "当前缓存条目", value: measured(health.cache_entries) },
                  { label: "缓存未命中", value: cacheMisses },
                ]),
              ]} />
            ) : (
              <Typography.Text type="secondary">{hasSnapshot
                ? directMode ? "通过 ESI 直连处理请求" : "使用本地 ESI 后端"
                : loading ? "加载中…" : "暂无运行数据"}</Typography.Text>
            )}
            {(relayMode || directMode) && <Typography.Text type="secondary">业务缓存由 Sentry 提供</Typography.Text>}
          </TabsContent>
          <TabsContent forceMount value="gateway-connection" hidden={activeSection !== "gateway-connection"} id="gateway-connection" className="gateway-section">
            <EsiAuthPanel />
          </TabsContent>
          <TabsContent forceMount value="gateway-traffic" hidden={activeSection !== "gateway-traffic"} id="gateway-traffic" className="gateway-section">
            <ManagementSummary ariaLabel="ESI 网关摘要" items={[
              { label: archiveNamespaces ? "名称查询" : "名单查询", value: measured(nameCache.lookups) },
              { label: archiveNamespaces ? "名称缓存命中" : "名单缓存命中", value: measured(nameCache.hits) },
              { label: archiveNamespaces ? "名称缓存未命中" : "名单缓存未命中", value: measured(nameCache.misses) },
              { label: archiveNamespaces ? "名称命中率" : "名单命中率", value: measuredRate(nameCache.lookups === 0 ? undefined : nameCache.hit_rate) },
              { label: relayMode ? "Relay 已建立连接" : "Gateway 上游请求",
                value: relayMode ? health.relay?.connected ?? "暂无" : directMode ? "不适用" : measured(health.upstream_requests ?? health.requests) },
            ]} />
            <Card className="ui-management-card" title={<Space><Database aria-hidden="true" size={17} /><span>Sentry 业务缓存</span></Space>}>
              <GatewayMetricTable rows={resolverCacheRows} loading={loading} empty="暂无 ESI 缓存记录"
                name={{ title: "缓存类型", dataIndex: "namespace" }}
                visible={[{ title: "查询次数", dataIndex: "lookups" }, { title: "命中率", dataIndex: "hitRate" }]}
                secondary={[
                  { title: "命中", dataIndex: "hits" }, { title: "未命中", dataIndex: "misses" },
                  ...(archiveNamespaces ? [] : [
                    { title: "使用过期值", dataIndex: "staleHits" }, { title: "有效条目", dataIndex: "activeEntries" },
                    { title: "过期条目", dataIndex: "staleEntries" },
                  ] as const),
                ]}
              />
              <details className="gateway-fold">
                <summary>{archiveNamespaces ? "档案命中统计" : "名单缓存统计"}</summary>
                <Descriptions
                  border
                  column={3}
                  data={archiveNamespaces ? [
                    { label: "名称内存命中", value: archive?.hot_hits ?? 0 },
                    { label: "名称档案命中", value: archive?.archive_hits ?? 0 },
                    { label: "资料内存命中", value: archive?.hot_profile_hits ?? 0 },
                    { label: "资料档案命中", value: archive?.archive_profile_hits ?? 0 },
                  ] : [
                    { label: "名单新鲜命中", value: numberValue(personnelCache?.fresh_hits) },
                    { label: "名单过期命中", value: numberValue(personnelCache?.stale_hits) },
                    { label: "名单负缓存命中", value: numberValue(personnelCache?.negative_hits) },
                    {
                      label: "近 60 秒名单查询率",
                      value: `${numberValue(personnelCache?.lookup_rate_per_second).toFixed(2)} req/s`,
                    },
                    { label: "有效缓存条目", value: numberValue(resolverEntries.active) },
                    { label: "过期缓存条目", value: numberValue(resolverEntries.stale) },
                  ]}
                  size="small"
                />
              </details>
            </Card>
            <Card className="ui-management-card" title={<Space><Activity aria-hidden="true" size={17} /><span>远端客户端请求</span></Space>}
              extra={<Typography.Text type="secondary">{relayMode ? "P95 · 最近 5 分钟" : "最近 1000 次调用"}</Typography.Text>}>
              <GatewayMetricTable rows={latencyRows} loading={loading} empty="暂无远端 ESI 请求记录"
                name={{ title: "端点", dataIndex: "endpoint" }}
                visible={[{ title: "调用次数", dataIndex: "count" }, { title: "P95 (ms)", dataIndex: "p95" }]}
                secondary={[
                  { title: "命中", dataIndex: "hits" }, { title: "未命中", dataIndex: "misses" },
                  { title: "最近 (ms)", dataIndex: "last" }, { title: "P50 (ms)", dataIndex: "p50" },
                ]}
              />
            </Card>
          </TabsContent>
          <TabsContent forceMount value="gateway-personnel" hidden={activeSection !== "gateway-personnel"} id="gateway-personnel" className="gateway-section">
            <Card className="ui-management-card" title={<Space><Archive aria-hidden="true" size={17} /><span>全量人员档案</span></Space>}>
              <div className="archive-activity">
                <div className="archive-state">
                  {archive
                    ? <Tag color={archive.degraded ? "orange" : "green"}>{archive.degraded ? "刷新退避中，保留成功缓存" : archive.mode === "shadow" ? "影子模式，仍使用旧读取链路" : "档案服务运行中"}</Tag>
                    : <Typography.Text type="secondary">未启用人员档案，或服务端尚未提供指标。</Typography.Text>}
                </div>
                <Descriptions border column={{ xs: 1, sm: 2, lg: 3 }} data={[
                  { label: "长期人员档案", value: archive ? archive.profiles ?? "统计中" : "—" },
                  { label: "内存热点", value: archive?.hot_profiles ?? unknownArchiveMetric },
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
              <details className="gateway-fold">
                <summary>人员档案配置</summary>
                <PersonnelSettingsPanel />
              </details>
            </Card>
          </TabsContent>
          <TabsContent forceMount value="gateway-errors" hidden={activeSection !== "gateway-errors"} id="gateway-errors" className="gateway-section">
            <Card className="ui-management-card" title={<Space><TriangleAlert size={17} aria-hidden="true" /><span>异常统计</span></Space>}>
              {savedMetrics && <Typography.Text type="warning">上次成功检查的数据</Typography.Text>}
              {relayMode ? <>
                <Typography.Text type="secondary">近 5 分钟 / 网关进程累计</Typography.Text>
                <Descriptions column={{ xs: 1, sm: 2 }} data={RELAY_ERRORS.map(([key, label]) => {
                  const recent = health.relay?.[`${key}_5m` as const];
                  const value = `${measured(recent)} / ${measured(health.relay?.[key])}`;
                  return { label, value: recent && !savedMetrics ? <Typography.Text type="warning">{value}</Typography.Text> : value };
                })} />
              </> : directMode || !snapshot.gateway.configured
                ? <Typography.Text type="secondary">暂无网关异常统计</Typography.Text>
                : <>
                  <Descriptions column={{ xs: 1, sm: 2 }} data={[
                    { label: "网关错误次数", value: measured(health.errors) },
                    { label: "最近错误", value: health.last_error_at != null
                      ? new Date(health.last_error_at * 1000).toLocaleString("zh-CN", { hour12: false }) : "—" },
                  ]} />
                  {errorRows.length > 0 && <Table className="workspace-data-table" rowKey="endpoint" pagination={false} size="small" data={errorRows}
                    columns={[{ title: "端点", dataIndex: "endpoint" }, { title: "错误次数", dataIndex: "count" }]} />}
                </>}
            </Card>
            {limits && <Card className="ui-management-card" title="ESI 限流 · Sentry 进程累计">
              {staleSnapshot && <Typography.Text type="warning">上次检查的数据</Typography.Text>}
              <Descriptions column={{ xs: 1, sm: 2 }} data={[
                { label: "HTTP 420", value: measured(limits.http_420) },
                { label: "HTTP 429", value: measured(limits.http_429) },
                { label: "冷却拦截", value: measured(limits.cooldown_blocks) },
                { label: "共享冷却剩余", value: `${cooldown} 秒` },
                ...affectedOperations.map(name => ({
                  label: name === "probe" ? "Jita 探测" : name === "other" ? "其他接口" : name,
                  value: [
                    limits.operations[name] && `${limits.operations[name]} 次限流`,
                    limits.blocked_operations?.[name] && `${limits.blocked_operations[name]} 次拦截`,
                  ].filter(Boolean).join(" · "),
                })),
              ]} />
            </Card>}
          </TabsContent>
        </Tabs>
      </div>
    </section>
  );
}
