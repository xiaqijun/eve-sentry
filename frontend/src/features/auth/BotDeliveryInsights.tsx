import { useState } from "react";
import { CircleAlert, History } from "lucide-react";

type Hour = { at: number; success: number | null; failed: number | null };

export interface DeliveryMetrics {
  today: number;
  avg_latency_ms: number | null;
  sample_count: number;
  retries: number;
  consecutive_failures: number;
  started_at: number;
  last_attempt_at: number;
  last_failure_at: number | null;
  last_error: string | null;
  hourly: Hour[];
}

const errors: Record<string, string> = {
  rate_limited: "平台限流", rejected: "平台拒收", transport: "请求异常", send_failed: "发送失败",
};

function timestamp(at: number, date = false) {
  const iso = new Date((at + 8 * 3600) * 1000).toISOString();
  return date ? iso.slice(5, 16).replace("T", " ").replace("-", "/") : iso.slice(11, 16);
}

export function latency(ms: number | null | undefined) {
  if (ms == null) return "—";
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${Math.round(ms)} ms`;
}

export function overviewMetrics(items: (DeliveryMetrics | null | undefined)[]) {
  const known = items.filter((item): item is DeliveryMetrics => !!item);
  const samples = known.reduce((sum, item) => sum + item.sample_count, 0);
  const elapsed = known.reduce((sum, item) => sum + (item.avg_latency_ms ?? 0) * item.sample_count, 0);
  const today = known.reduce((sum, item) => sum + item.today, 0);
  return {
    today: known.length ? (known.length < items.length ? "≥" : "") + today.toLocaleString("zh-CN") : "—",
    average: latency(samples ? elapsed / samples : null),
  };
}

function hourDescription(hour: Hour) {
  const time = timestamp(hour.at);
  return hour.success == null ? `${time} 未采集` : `${time} 成功 ${hour.success} · 失败 ${hour.failed}`;
}

function DeliveryChart({ metrics }: { metrics?: DeliveryMetrics | null }) {
  const [active, setActive] = useState<number | null>(null);
  const hours = metrics?.hourly ?? [];
  const maximum = Math.max(1, ...hours.map(h => (h.success ?? 0) + (h.failed ?? 0)));
  const selected = active === null ? undefined : hours[active];
  const last = hours.length - 1;

  return (
    <section className="bot-trend" aria-label="近 24 小时发送趋势">
      <div className="bot-trend-heading">
        <span>近 24 小时</span>
        <span>{selected ? hourDescription(selected) : `今日 ${metrics?.today.toLocaleString("zh-CN") ?? "—"} 次`}</span>
      </div>
      {hours.length ? <>
        <div className="bot-hours" role="slider" tabIndex={0} aria-label="按北京时间查看发送记录"
          aria-valuemin={0} aria-valuemax={last} aria-valuenow={active ?? last}
          aria-valuetext={hourDescription(selected ?? hours[last])}
          onFocus={() => setActive(last)} onBlur={() => setActive(null)}
          onPointerLeave={event => { if (event.pointerType === "mouse") setActive(null); }}
          onKeyDown={event => {
            const i = active ?? last;
            const keys: Record<string, number> = { ArrowRight: i + 1, ArrowUp: i + 1, ArrowLeft: i - 1, ArrowDown: i - 1, Home: 0, End: last };
            if (event.key === "Escape") setActive(null);
            if (keys[event.key] == null) return;
            event.preventDefault();
            setActive(Math.min(last, Math.max(0, keys[event.key])));
          }}>
          {hours.map((h, i) => (
            <div key={h.at} aria-hidden="true" className="bot-hour" data-active={active === i}
              data-missing={h.success === null} onPointerEnter={() => setActive(i)} onClick={() => setActive(i)}>
              {h.failed ? <i className="bot-hour-failed" style={{ height: `${100 * h.failed / maximum}%` }} /> : null}
              {h.success ? <i style={{ height: `${100 * h.success / maximum}%` }} /> : null}
            </div>
          ))}
        </div>
        <div className="bot-axis" aria-hidden="true">
          {[0, 6, 12, 18, 23].map(i => hours[i] && <span key={i}>{timestamp(hours[i].at)}</span>)}
        </div>
      </> : <div className="bot-missing">暂无分时记录</div>}
    </section>
  );
}

export function BotDeliveryInsights({ metrics }: { metrics?: DeliveryMetrics | null }) {
  const last = metrics?.last_attempt_at;
  return <>
    <DeliveryChart metrics={metrics} />
    <dl className="bot-measures">
      <div><dt>平均延迟</dt><dd>{latency(metrics?.avg_latency_ms)}</dd></div>
      <div><dt>重试</dt><dd>{metrics?.retries.toLocaleString("zh-CN") ?? "—"}</dd></div>
      <div><dt>连续失败</dt><dd data-alert={!!metrics?.consecutive_failures}>{metrics?.consecutive_failures ?? "—"}</dd></div>
      <div><dt>最后发送</dt><dd title={last ? timestamp(last, true) : undefined}>{last ? timestamp(last) : "—"}</dd></div>
    </dl>
  </>;
}

export function LastDeliveryError({ metrics }: { metrics?: DeliveryMetrics | null }) {
  if (!metrics?.last_failure_at) return null;
  const Icon = metrics.consecutive_failures ? CircleAlert : History;
  const reason = errors[metrics.last_error ?? ""] ?? "发送失败";
  const at = timestamp(metrics.last_failure_at, true);
  return <span className="bot-last-error" title={`最近异常 · ${reason} · ${at}`}>
    <Icon aria-hidden="true" /><span className="sr-only">最近异常</span>{reason} {at}
  </span>;
}
