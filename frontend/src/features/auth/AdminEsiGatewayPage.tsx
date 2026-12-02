import { useCallback, useEffect, useMemo, useState } from "react";
import { Alert, Card, Descriptions, Grid, Progress, Space, Statistic, Table, Tag, Typography } from "@/components/ui";
import { Activity, Archive, Cloud as IconCloud, Database, RefreshCw as IconRefresh, Timer } from "lucide-react";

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

const GATEWAY_SECTIONS = [
  { id: "gateway-runtime", label: "运行状态" },
  { id: "gateway-connection", label: "接入与授权" },
  { id: "gateway-traffic", label: "缓存与请求" },
  { id: "gateway-personnel", label: "人员档案" },
];

const EMPTY_SNAPSHOT: EsiGatewaySnapshot = {
  gateway: { configured: false, reachable: false },
  resolver_cache: {},
  client_metrics: {},
};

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

function percentValue(value: unknown): number {
  return Math.round(numberValue(value) * 100);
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
  const [snapshot, setSnapshot] = useState<EsiGatewaySnapshot>(EMPTY_SNAPSHOT);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [fragment, setFragment] = useState(() => window.location.hash);
  const activeSection = GATEWAY_SECTIONS.find(({ id }) => fragment === "#" + id)?.id ?? "gateway-runtime";

  const load = useCallback(async (background = false) => {
    if (!background) setLoading(true);
    setError("");
    try {
      const next = await fetchEsiGateway();
      setSnapshot((current) => {
        const keepLastHealth = next.gateway.configured
          && !next.gateway.reachable
          && current.gateway.configured
          && next.gateway.transport_mode === current.gateway.transport_mode
          && current.gateway.health;
        return keepLastHealth
          ? {
            ...next,
            gateway: { ...next.gateway, health: current.gateway.health },
            client_metrics: Object.keys(next.client_metrics || {}).length
              ? next.client_metrics
              : current.client_metrics,
          }
          : next;
      });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "ESI 网关观测数据加载失败");
    } finally {
      if (!background) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => { void load(true); }, 15_000);
    return () => window.clearInterval(timer);
  }, [load]);

  useEffect(() => {
    const followFragment = () => setFragment(window.location.hash);
    window.addEventListener("hashchange", followFragment);
    followFragment();
    return () => window.removeEventListener("hashchange", followFragment);
  }, []);

  const health = healthOf(snapshot);
  const relayMode = snapshot.gateway.transport_mode === "relay";
  const directMode = snapshot.gateway.transport_mode === "direct";
  const state = gatewayState(snapshot);
  const resolverTotals = snapshot.resolver_cache?.totals || {};
  const personnelCache = snapshot.resolver_cache?.personnel;
  const archive = snapshot.resolver_cache?.archive;
  const unknownArchiveMetric = archive ? "未知" : "—";
  const missingRefreshCount = archive ? 0 : "—";
  const nameNamespaceCache = snapshot.resolver_cache?.namespaces?.name;
  const resolverCacheRows = useMemo(() => Object.entries(snapshot.resolver_cache?.namespaces || {})
    .map(([namespace, values]) => ({
      key: namespace,
      namespace: CACHE_NAMESPACE_LABELS[namespace] || namespace,
      lookups: measured(values.lookups),
      hits: measured(values.hits),
      misses: measured(values.misses),
      staleHits: measured(values.stale_hits),
      hitRate: measuredRate(values.hit_rate),
      activeEntries: measured(values.active_entries),
      staleEntries: measured(values.stale_entries),
    }))
    .sort((a, b) => numberValue(b.lookups) - numberValue(a.lookups)), [snapshot.resolver_cache?.namespaces]);
  const latencyRows = useMemo(() => Object.entries(
    snapshot.client_metrics.endpoints || snapshot.client_metrics.durations_ms || {},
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
    .sort((a, b) => numberValue(b.count) - numberValue(a.count)), [snapshot.client_metrics.endpoints, snapshot.client_metrics.durations_ms]);
  const upstreamRequestCount = numberValue(health.upstream_requests ?? health.requests);
  const cacheMisses = numberValue(health.cache_misses ?? upstreamRequestCount);
  const cacheRate = percentValue(health.cache_hit_rate);
  const requestRate = numberValue(health.request_rate_per_second);
  const nameLookups = measured(
    personnelCache?.lookups ?? nameNamespaceCache?.lookups ?? resolverTotals.lookups,
  );
  const nameHits = measured(
    personnelCache?.hits ?? nameNamespaceCache?.hits ?? resolverTotals.hits,
  );
  const nameMisses = measured(
    personnelCache?.misses ?? nameNamespaceCache?.misses ?? resolverTotals.misses,
  );
  const nameHitRate = measuredRate(
    personnelCache?.hit_rate ?? nameNamespaceCache?.hit_rate ?? resolverTotals.hit_rate,
  );
  const resolverEntries = snapshot.resolver_cache?.entries || {};

  return (
    <div className="admin-shell admin-esi-gateway-page">
      <ManagementPageHeader
        loading={loading}
        refreshLabel="刷新观测"
        title="ESI 网关观测"
        onRefresh={() => void load()}
      />
      <ManagementError error={error} />

      <div className="settings-browser">
        <nav className="gateway-section-nav" aria-label="网关页面导航">
          {GATEWAY_SECTIONS.map(({ id, label }) => (
            <a key={id} href={`#${id}`} aria-current={activeSection === id ? "location" : undefined}>{label}</a>
          ))}
        </nav>
        <div className="settings-detail">
          <h2 className="sr-only">{GATEWAY_SECTIONS.find(section => section.id === activeSection)?.label}</h2>
          <section hidden={activeSection !== "gateway-runtime"} id="gateway-runtime" aria-label="运行状态" tabIndex={-1} className="gateway-section">
            <Grid.Row gutter={16}>
              <Grid.Col flex="1" xs={24} md={14}>
                <Card
                  className="ui-management-card"
                  title={<Space><IconCloud /><span>Gateway 状态</span></Space>}
                  extra={<Tag color={state.color}>{state.label}</Tag>}
                >
                  {!snapshot.gateway.configured ? (
                    <Alert content={directMode ? "114 直接访问 ESI，不使用远端网关；这不是网关启动失败。" : "当前服务使用本地 ESI 后端，未配置远端 Gateway。"} type="info" />
                  ) : (
                    <Space direction="vertical" size={18} style={{ width: "100%" }}>
                      {!snapshot.gateway.reachable ? (
                        <Alert content={snapshot.gateway.error || "Gateway 健康检查失败，请检查 47 主机和 ZeroTier 网络。"} type="error" />
                      ) : null}
                      {!snapshot.gateway.reachable && snapshot.gateway.health ? <Typography.Text type="secondary">以下为上次成功检查数据，不代表当前在线。</Typography.Text> : null}
                      {relayMode ? <Alert type="info" content="47 仅转发 TLS 流量，不维护业务缓存。连接数不是 ESI 请求数；健康检查正常不保证上游 ESI 请求成功。" /> : null}
                      <Descriptions
                        border
                        column={1}
                        data={relayMode ? [
                          { label: "传输模式", value: "Relay TLS 转发" },
                          { label: "运行时间", value: health.uptime_seconds === undefined ? "暂无" : formatUptime(health.uptime_seconds) },
                          { label: "当前隧道", value: health.relay?.active ?? "暂无" },
                          { label: "已建立连接", value: health.relay?.connected ?? "暂无" },
                          { label: "连接失败", value: health.relay?.connect_errors ?? "暂无" },
                          { label: "流传输异常", value: health.relay?.stream_errors ?? "暂无" },
                          { label: "最后检查", value: formatCheckedAt(snapshot.gateway.checked_at) },
                        ] : [
                          { label: "服务", value: health.service || "eve-sentry-esi-gateway" },
                          { label: "版本", value: health.version || "未知" },
                          { label: "运行时间", value: formatUptime(health.uptime_seconds) },
                          { label: "近 60 秒请求率", value: `${requestRate.toFixed(2)} req/s` },
                          { label: "最后检查", value: formatCheckedAt(snapshot.gateway.checked_at) },
                          { label: "限流", value: `${numberValue(health.rate_limit_per_second)} req/s` },
                        ]}
                        size="small"
                      />
                    </Space>
                  )}
                </Card>
              </Grid.Col>
              <Grid.Col flex="1" xs={24} md={10}>
                <Card className="ui-management-card" title={<Space><Timer aria-hidden="true" size={17} /><span>延迟与缓存</span></Space>}>
                  {relayMode || directMode ? <Alert type="info" content={relayMode
                    ? "Relay 不解析 ESI 请求，网关业务缓存命中率与上游请求延迟不适用。业务缓存位于 114。"
                    : "直连模式不使用 Gateway 缓存；业务缓存位于 114。"} /> : (
                  <Space direction="vertical" size={20} style={{ width: "100%" }}>
                    <Grid.Row gutter={16}>
                      <Grid.Col span={12}><Statistic title="最近上游延迟" value={numberValue(health.latency_ms?.last)} suffix="ms" /></Grid.Col>
                      <Grid.Col span={12}><Statistic title="平均上游延迟" value={numberValue(health.latency_ms?.average)} suffix="ms" /></Grid.Col>
                    </Grid.Row>
                    <div>
                      <Typography.Text type="secondary">缓存命中率</Typography.Text>
                      <Progress label="缓存命中率" percent={cacheRate} showText />
                    </div>
                    <Typography.Text type="secondary">当前缓存条目：{numberValue(health.cache_entries)}</Typography.Text>
                    <Typography.Text type="secondary">缓存未命中：{cacheMisses}</Typography.Text>
                  </Space>
                  )}
                </Card>
              </Grid.Col>
            </Grid.Row>
          </section>
          <section hidden={activeSection !== "gateway-connection"} id="gateway-connection" aria-label="接入与授权" tabIndex={-1} className="gateway-section">
            <div className="sentry-connection-panels">
              <EsiGatewaySettingsPanel onSaved={() => void load()} />
              <EsiAuthPanel />
            </div>
          </section>
          <section hidden={activeSection !== "gateway-traffic"} id="gateway-traffic" aria-label="缓存与请求" tabIndex={-1} className="gateway-section">
            <ManagementSummary ariaLabel="ESI 网关摘要" items={[
              { label: "114 名单查询", value: nameLookups },
              { label: "114 缓存命中", value: nameHits },
              { label: "114 缓存未命中", value: nameMisses },
              { label: "114 名单命中率", value: nameHitRate },
              { label: relayMode ? "Relay 已建立连接" : "Gateway 上游请求",
                value: relayMode ? health.relay?.connected ?? "暂无" : directMode ? "不适用" : measured(health.upstream_requests ?? health.requests) },
            ]} />
            <Card className="ui-management-card" title={<Space><Database aria-hidden="true" size={17} /><span>114 业务缓存</span></Space>}>
              <GatewayMetricTable rows={resolverCacheRows} loading={loading} empty="暂无 114 ESI 缓存记录"
                name={{ title: "缓存类型", dataIndex: "namespace" }}
                visible={[{ title: "查询次数", dataIndex: "lookups" }, { title: "命中率", dataIndex: "hitRate" }]}
                secondary={[
                  { title: "命中", dataIndex: "hits" }, { title: "未命中", dataIndex: "misses" },
                  { title: "使用过期值", dataIndex: "staleHits" }, { title: "有效条目", dataIndex: "activeEntries" },
                  { title: "过期条目", dataIndex: "staleEntries" },
                ]}
              />
              <details className="gateway-fold">
                <summary>名单缓存统计</summary>
                <Descriptions
                  border
                  column={3}
                  data={[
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
            <Card className="ui-management-card" title={<Space><Activity aria-hidden="true" size={17} /><span>114 远端客户端请求</span></Space>}
              extra={<Typography.Text type="secondary">最近 1000 次调用</Typography.Text>}>
              <GatewayMetricTable rows={latencyRows} loading={loading} empty="暂无远端 ESI 请求记录"
                name={{ title: "端点", dataIndex: "endpoint" }}
                visible={[{ title: "调用次数", dataIndex: "count" }, { title: "P95 (ms)", dataIndex: "p95" }]}
                secondary={[
                  { title: "命中", dataIndex: "hits" }, { title: "未命中", dataIndex: "misses" },
                  { title: "最近 (ms)", dataIndex: "last" }, { title: "P50 (ms)", dataIndex: "p50" },
                ]}
              />
            </Card>
          </section>
          <section hidden={activeSection !== "gateway-personnel"} id="gateway-personnel" aria-label="人员档案" tabIndex={-1} className="gateway-section">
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
                <Table pagination={false} size="small" rowKey={(row) => `${row.priority}:${row.kind}`}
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
          </section>
        </div>
      </div>
    </div>
  );
}
