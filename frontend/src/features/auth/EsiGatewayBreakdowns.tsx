import { useState, type ReactNode } from "react";
import { Activity, ArrowDownWideNarrow, ChevronDown, Database, Timer } from "lucide-react";
import { Empty } from "@/components/ui";
import type { EsiGatewaySnapshot } from "./types";
import { GatewayMetricTable } from "./GatewayMetricTable";

type Reading = number | "—";
type EndpointRow = {
  key: string; endpoint: string; count: Reading; p95: Reading;
  hits: Reading; misses: Reading; last: Reading; p50: Reading;
};
type CacheRow = {
  key: string; namespace: string; lookups: Reading; hitRate: string; hitFraction?: number;
  hits: Reading; misses: Reading; staleHits: Reading; activeEntries: Reading; staleEntries: Reading;
};
type Props = {
  expanded: boolean;
  onToggle: () => void;
  children: ReactNode;
  archiveEnabled: boolean;
  endpoints: EndpointRow[];
  caches: CacheRow[];
  totals: NonNullable<EsiGatewaySnapshot["resolver_cache"]>["totals"];
  transport: EsiGatewaySnapshot["transport_metrics"];
  transportMode: EsiGatewaySnapshot["gateway"]["transport_mode"];
  samplesOnly: boolean;
  stale: boolean;
  retainedEndpoints: boolean;
  loading: boolean;
};

const numeric = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });

function display(value: Reading | null | undefined, unit = "") {
  return typeof value === "number" && Number.isFinite(value) ? numeric.format(value) + unit : "—";
}

function DataBar({ fraction }: { fraction: number | undefined }) {
  if (fraction == null || !Number.isFinite(fraction)) return null;
  return <span className="esi-data-bar" aria-hidden="true">
    <span style={{ width: Math.max(0, Math.min(100, fraction * 100)) + "%" }} />
  </span>;
}

function Panel({ title, stale, children, icon, note, action }: {
  title: string; stale: boolean; children: ReactNode; icon: ReactNode; note?: string; action?: ReactNode;
}) {
  return <section className="esi-breakdown" aria-label={title}>
    <header className="workspace-panel-heading">
      {icon}<h2>{title}</h2>
      {stale ? <span>上次观测数据</span> : note && <span className="esi-muted">{note}</span>}
      {action}
    </header>
    {children}
  </section>;
}

export function EsiGatewayBreakdowns({ endpoints, caches, totals, transport, transportMode, samplesOnly,
  stale, retainedEndpoints, loading, children, archiveEnabled, expanded, onToggle }: Props) {
  const [rankBy, setRankBy] = useState<"count" | "p95">("count");
  const transportOnly = transportMode === "direct" && endpoints.length === 0;
  const businessHitRate = totals?.lookups === 0 ? undefined : totals?.hit_rate;
  const staleRequests = stale || (!transportOnly && retainedEndpoints);
  const maxCount = endpoints.reduce((max, row) => typeof row.count === "number" ? Math.max(max, row.count) : max, 0);
  const slowest = endpoints.reduce<EndpointRow | undefined>((current, row) =>
    typeof row.p95 === "number" && (!current || row.p95 > Number(current.p95)) ? row : current, undefined);
  const latency = transportOnly ? transport?.p95_ms : slowest?.p95;
  const countLabel = samplesOnly ? "样本数" : "调用次数";
  const byLatency = rankBy === "p95";
  const ranked = byLatency
    ? [...endpoints].sort((a, b) => (b.p95 === "—" ? -1 : b.p95) - (a.p95 === "—" ? -1 : a.p95))
    : endpoints;
  const maxLatency = typeof slowest?.p95 === "number" ? slowest.p95 : 0;
  const transportRows = [
    ["逻辑请求", transport?.requests], ["实际尝试", transport?.attempts],
    ["成功请求", transport?.success], ["最终失败", transport?.final_errors],
  ] as const;

  return <>
    <button type="button" className="esi-traffic-toggle" aria-expanded={expanded}
      aria-controls="esi-traffic-details" onClick={onToggle}>
      <span className="esi-traffic-stat">
        <Activity aria-hidden="true" />
        <span>{transportOnly ? "传输 P95" : "最高 P95"}</span>
        <strong>{display(latency, " ms")}</strong>
        {staleRequests && <span className="esi-old">上次</span>}
      </span>
      <span className="esi-traffic-stat">
        <Database aria-hidden="true" />
        <span>缓存命中率</span>
        <strong>{display(businessHitRate == null ? undefined : 100 * businessHitRate, "%")}</strong>
        {stale && <span className="esi-old">上次</span>}
      </span>
      <span className="esi-traffic-action">
        <span>{expanded ? "收起" : "明细"}</span><ChevronDown aria-hidden="true" />
      </span>
    </button>
    <div className="esi-traffic-details" id="esi-traffic-details" hidden={!expanded}>
      {expanded && <>
        <Panel title={transportOnly ? "传输请求" : "端点请求"} icon={<Activity aria-hidden="true" />}
          stale={staleRequests}
          action={endpoints.length > 1 && (
            <div className="esi-rank" role="group" aria-label="端点排序">
              <button type="button" aria-label={`按${countLabel}降序`} title={`按${countLabel}降序`}
                aria-pressed={!byLatency} onClick={() => setRankBy("count")}>
                <ArrowDownWideNarrow aria-hidden="true" size={16} />
              </button>
              <button type="button" aria-label="按 P95 延迟降序" title="按 P95 延迟降序"
                aria-pressed={byLatency} onClick={() => setRankBy("p95")}>
                <Timer aria-hidden="true" size={16} />
              </button>
            </div>
          )}>
          {transportOnly && transport ? <>
            <div className="esi-detail-caption">近 5 分钟 · 样本数 {display(transport.sample_count)}</div>
            <dl className="esi-transport-counts">
              {transportRows.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{display(value)}</dd></div>)}
            </dl>
          </> : endpoints.length ? <>
            <div className="esi-detail-caption">
              <span>{transportMode === "relay" ? "最高 P95 · 近 5 分钟" : "最高 P95"}</span>
              {slowest && <span title={slowest.endpoint}>{slowest.endpoint}</span>}
            </div>
            <GatewayMetricTable key={rankBy} rows={ranked} label="端点请求列表"
              name={{ title: "端点", dataIndex: "endpoint" }}
              visible={[
                { title: countLabel, dataIndex: "count", render: (_, row) =>
                  <div className="esi-measure">
                    {!byLatency && <DataBar fraction={typeof row.count === "number" ? row.count / (maxCount || 1) : undefined} />}
                    <span>{display(row.count)}</span>
                  </div> },
                { title: "P95 (ms)", dataIndex: "p95", render: (_, row) =>
                  <div className="esi-measure esi-latency">
                    {byLatency && <DataBar fraction={typeof row.p95 === "number" ? row.p95 / (maxLatency || 1) : undefined} />}
                    <span>{display(row.p95)}</span>
                  </div> },
              ]}
              secondary={[
                { title: "命中", dataIndex: "hits" }, { title: "未命中", dataIndex: "misses" },
                { title: "最近 (ms)", dataIndex: "last" }, { title: "P50 (ms)", dataIndex: "p50" },
              ]} />
          </> : <Empty description={loading ? "正在读取统计" : transportOnly ? "暂无传输统计" : "暂无端点统计"} />}
        </Panel>
        <Panel title="业务缓存" action={children} icon={<Database aria-hidden="true" />} stale={stale}
          note={transportMode === "relay" || transportMode === "direct" ? "Sentry" : undefined}>
          {(totals || caches.length > 0) && <div className="esi-detail-caption">
            <span className="esi-legend"><span>命中 {display(totals?.hits)}</span>{" "}<span>未命中 {display(totals?.misses)}</span></span>
          </div>}
          {caches.length ? (
            <GatewayMetricTable rows={caches} label="业务缓存列表"
              name={{ title: "缓存类型", dataIndex: "namespace" }}
              visible={[
                { title: "查询次数", dataIndex: "lookups", render: (_, row) => display(row.lookups) },
                { title: "命中率", dataIndex: "hitRate", render: (_, row) =>
                  <div className="esi-measure"><DataBar fraction={row.hitFraction} /><span>{row.hitRate}</span></div> },
              ]}
              secondary={[
                { title: "命中", dataIndex: "hits" }, { title: "未命中", dataIndex: "misses" },
                ...(archiveEnabled ? [] : [
                  { title: "使用过期值", dataIndex: "staleHits" }, { title: "有效条目", dataIndex: "activeEntries" },
                  { title: "过期条目", dataIndex: "staleEntries" },
                ] as const),
              ]} />
          ) : <Empty description={loading ? "正在读取统计" : "暂无缓存分类统计"} />}
        </Panel>
      </>}
    </div>
  </>;
}
