import { Activity, Cable, Clock3, Database, Gauge, History, Layers, Network, Search, TriangleAlert, Unplug, type LucideIcon } from "lucide-react";

import type { EsiGatewaySnapshot } from "./types";

interface GatewayMetric {
  label: string;
  value: number | undefined;
  icon: LucideIcon;
  unit?: "percent" | "ms";
  isErrorCount?: boolean;
}

const numberFormat = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
const percentFormat = new Intl.NumberFormat("zh-CN", { style: "percent", maximumFractionDigits: 0 });

function metricValue({ value, unit }: GatewayMetric): string {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) return "—";
  if (unit === "percent") return percentFormat.format(value);
  const formatted = numberFormat.format(value);
  return unit === "ms" ? `${formatted} ms` : formatted;
}

export function EsiGatewayStatistics({ snapshot, cacheTotals, stale, retainedHealth }: {
  snapshot: EsiGatewaySnapshot;
  cacheTotals: NonNullable<EsiGatewaySnapshot["resolver_cache"]>["totals"];
  stale: boolean;
  retainedHealth: boolean;
}) {
  const { gateway, resolver_cache: cache } = snapshot;
  const { health } = gateway;
  const relay = gateway.transport_mode === "relay" || (!gateway.transport_mode && health?.transport_mode === "relay");
  const local = !relay && (gateway.transport_mode === "direct" || !gateway.configured);
  let metrics: GatewayMetric[];

  if (relay) {
    metrics = [
      { label: "已建立连接", icon: Cable, value: health?.relay?.connected },
      { label: "当前隧道", icon: Network, value: health?.relay?.active },
      { label: "连接失败", icon: Unplug, value: health?.relay?.connect_errors, isErrorCount: true },
      { label: "流传输异常", icon: TriangleAlert, value: health?.relay?.stream_errors, isErrorCount: true },
    ];
  } else if (local) {
    const archive = cache?.archive?.mode === "on" ? cache.archive : undefined;
    metrics = [
      { label: "缓存查询", icon: Search, value: cacheTotals?.lookups },
      gateway.transport_mode === "direct"
        ? { label: "缓存命中", icon: Gauge, value: cacheTotals?.hits }
        : { label: "缓存命中率", icon: Gauge, value: cacheTotals?.lookups === 0 ? undefined : cacheTotals?.hit_rate, unit: "percent" },
      { label: archive ? "人员档案" : "有效条目", icon: Database, value: archive ? archive.profiles : cache?.entries?.active },
      { label: archive ? "内存热点" : "过期条目", icon: History, value: archive ? archive.hot_profiles : cache?.entries?.stale },
    ];
  } else {
    metrics = [
      { label: "网关请求总数", icon: Activity, value: health?.total_requests ?? health?.requests },
      { label: "网关缓存命中率", icon: Layers, value: health?.cache_hit_rate, unit: "percent" },
      { label: "平均上游延迟", icon: Clock3, value: health?.latency_ms?.average, unit: "ms" },
      { label: "网关错误", icon: TriangleAlert, value: health?.errors, isErrorCount: true },
    ];
  }

  return (
    <section className="esi-kpis" aria-label="运行统计">
      {(stale || (retainedHealth && !local)) && <span className="esi-kpi-freshness">上次观测数据</span>}
      <dl>
        {metrics.map(metric => {
          const Icon = metric.icon;
          return <div key={metric.label} data-warning={metric.isErrorCount && Number.isFinite(metric.value) && (metric.value ?? 0) > 0 || undefined}>
            <dt><Icon size={15} aria-hidden="true" />{metric.label}</dt>
            <dd>{metricValue(metric)}</dd>
          </div>;
        })}
      </dl>
    </section>
  );
}
