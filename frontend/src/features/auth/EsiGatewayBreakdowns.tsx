import { Activity, Database, Timer } from "lucide-react";
import type { EsiGatewaySnapshot } from "./types";

type Props = {
  snapshot: EsiGatewaySnapshot;
  hitRate: string;
  stale: boolean;
  retainedEndpoints: boolean;
  loading: boolean;
};

const numeric = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });

function display(value: number | null | undefined, unit = "") {
  return typeof value === "number" && Number.isFinite(value) ? numeric.format(value) + unit : "—";
}

function highestEndpointP95({ gateway, client_metrics }: EsiGatewaySnapshot) {
  const endpoints = Object.entries(client_metrics.endpoints ?? {});
  const readings = endpoints.length
    ? endpoints.map(([name, row]) => ({ name, value: row.p95_ms }))
    : gateway.transport_mode === "relay" ? []
    : Object.entries(client_metrics.durations_ms ?? {}).map(([name, row]) => ({ name, value: row.p95 }));
  let highest: { name: string; value: number } | undefined;
  for (const { name, value } of readings) {
    if (value != null && Number.isFinite(value) && (!highest || value > highest.value)) highest = { name, value };
  }
  return highest;
}

export function EsiGatewayBreakdowns({ snapshot, hitRate, stale, retainedEndpoints, loading }: Props) {
  const { gateway, transport_metrics: transport } = snapshot;
  const relay = gateway.transport_mode === "relay";
  const showTraffic = relay || gateway.transport_mode === "direct";
  const requestP95 = showTraffic && transport && transport.sample_count > 0 ? transport.p95_ms : null;
  const endpoint = requestP95 == null ? highestEndpointP95(snapshot) : undefined;
  const latencyTitle = endpoint
    ? `${relay ? "近 5 分钟 · " : ""}最高 P95 · ${endpoint.name}`
    : "近 5 分钟 · ESI 逻辑请求 P95，不含 Jita 探测";
  const cacheTitle = snapshot.resolver_cache?.archive?.mode === "on"
    ? "人员名称与角色资料的前台查询命中率" : "Sentry 业务缓存命中率";

  return <section id="gateway-traffic" aria-label="请求与缓存">
    <div className="esi-traffic-stats">
      {(showTraffic || endpoint) && <span className="esi-traffic-stat" title={latencyTitle}>
        <Timer aria-hidden="true" />
        <span>{endpoint ? "端点最高 P95" : "请求延迟 P95"}</span>
        <strong>{display(requestP95 ?? endpoint?.value, " ms")}</strong>
        {!stale && endpoint && retainedEndpoints && <span className="esi-old">上次</span>}
      </span>}
      {(showTraffic || hitRate !== "—") && <span className="esi-traffic-stat" title={cacheTitle}>
        <Database aria-hidden="true" />
        <span>缓存命中率</span>
        <strong>{hitRate}</strong>
      </span>}
      {showTraffic && <span className="esi-traffic-stat" title="本服务进程累计 ESI 逻辑请求，不含 Jita 探测">
        <Activity aria-hidden="true" />
        <span>请求总量</span>
        <strong>{display(transport?.requests)}</strong>
      </span>}
      {!showTraffic && !endpoint && hitRate === "—" && <span>{loading ? "读取中…" : "暂无请求或缓存样本"}</span>}
      {stale && <span className="esi-old">上次观测数据</span>}
    </div>
  </section>;
}
