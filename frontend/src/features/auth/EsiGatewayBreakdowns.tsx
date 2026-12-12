import type { CSSProperties, ReactNode } from "react";
import { Activity, Database } from "lucide-react";
import { Empty } from "@/components/ui";
import type { EsiGatewaySnapshot } from "./types";

type Reading = number | "—";
type EndpointRow = { endpoint: string; count: Reading; p95: Reading };
type CacheRow = { namespace: string; lookups: Reading; hitRate: string; hitFraction?: number; key: string };
type Props = {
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

function Panel({ title, stale, children, icon }: { title: string; stale: boolean; children: ReactNode; icon: ReactNode }) {
  return <section className="esi-breakdown workspace-panel" aria-label={title}>
    <header className="workspace-panel-heading">{icon}<h2>{title}</h2>{stale && <span>上次观测数据</span>}</header>
    {children}
  </section>;
}

export function EsiGatewayBreakdowns({ endpoints, caches, totals, transport, transportMode, samplesOnly,
  stale, retainedEndpoints, loading }: Props) {
  const transportOnly = transportMode === "direct" && endpoints.length === 0;
  const businessHitRate = totals?.lookups === 0 ? undefined : totals?.hit_rate;
  const maxCount = endpoints.reduce((max, row) => typeof row.count === "number" ? Math.max(max, row.count) : max, 0);
  const slowest = endpoints.reduce<EndpointRow | undefined>((current, row) =>
    typeof row.p95 === "number" && (!current || row.p95 > Number(current.p95)) ? row : current, undefined);
  const transportRows = [
    ["逻辑请求", transport?.requests], ["实际尝试", transport?.attempts],
    ["成功请求", transport?.success], ["最终失败", transport?.final_errors],
  ] as const;

  return <div className="esi-breakdowns">
    <Panel title={transportOnly ? "传输请求" : "端点请求"} icon={<Activity aria-hidden="true" />} stale={stale || (!transportOnly && retainedEndpoints)}>
      {transportOnly && transport ? <>
        <div className="esi-featured">
          <span>传输 P95 · 最近 5 分钟</span><strong>{display(transport.p95_ms, " ms")}</strong>
          <small>样本数　{display(transport.sample_count)}</small>
        </div>
        <dl className="esi-transport-counts">
          {transportRows.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{display(value)}</dd></div>)}
        </dl>
      </> : endpoints.length ? <>
        <div className="esi-featured">
          <span>{transportMode === "relay" ? "最高端点 P95 · 最近 5 分钟" : "最高端点 P95"}</span><strong>{display(slowest?.p95, " ms")}</strong>
          {slowest && <small>{slowest.endpoint}</small>}
        </div>
        <div className="esi-data-list workspace-data-table" role="region" aria-label="端点请求列表" tabIndex={0}>
          <table><thead><tr><th scope="col">端点</th><th scope="col">{samplesOnly ? "样本数" : "调用次数"}</th><th scope="col">P95 (ms)</th></tr></thead>
            <tbody>{endpoints.map(row => <tr key={row.endpoint}>
              <th scope="row">{row.endpoint}</th>
              <td><div className="esi-measure"><DataBar fraction={typeof row.count === "number" ? row.count / (maxCount || 1) : undefined} /><span>{display(row.count)}</span></div></td>
              <td>{display(row.p95)}</td>
            </tr>)}</tbody>
          </table>
        </div>
      </> : <Empty description={loading ? "正在读取统计" : transportOnly ? "暂无传输统计" : "暂无端点统计"} />}
    </Panel>
    <Panel title="业务缓存" icon={<Database aria-hidden="true" />} stale={stale}>
      {(totals || caches.length > 0) && <div className="esi-featured">
        <span>业务缓存命中率</span><strong>
          {display(businessHitRate == null ? undefined : 100 * businessHitRate, "%")}
          {businessHitRate != null && businessHitRate >= 0 && businessHitRate <= 1 &&
            <i className="esi-hit-ring" aria-hidden="true" style={{ "--esi-hit-angle": businessHitRate + "turn" } as CSSProperties} />}
        </strong>
        <small>命中　{display(totals?.hits)}<span>未命中　{display(totals?.misses)}</span></small>
      </div>}
      {caches.length ? (
        <div className="esi-data-list workspace-data-table" role="region" aria-label="业务缓存列表" tabIndex={0}>
          <table><thead><tr><th scope="col">缓存类型</th><th scope="col">查询次数</th><th scope="col">命中率</th></tr></thead>
            <tbody>{caches.map(row => <tr key={row.key}>
              <th scope="row">{row.namespace}</th><td>{display(row.lookups)}</td>
              <td><div className="esi-measure"><DataBar fraction={row.hitFraction} /><span>{row.hitRate}</span></div></td>
            </tr>)}</tbody>
          </table>
        </div>
      ) : <Empty description={loading ? "正在读取统计" : "暂无缓存分类统计"} />}
    </Panel>
  </div>;
}
