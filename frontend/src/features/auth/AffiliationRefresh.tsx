import type { EsiGatewaySnapshot } from "./types";

type Archive = NonNullable<NonNullable<EsiGatewaySnapshot["resolver_cache"]>["archive"]>;

function refreshTime(epoch: number | null, sampledAt: number) {
  if (epoch === null) return "—";
  const date = new Date(epoch * 1000);
  if (date.toDateString() === new Date(sampledAt * 1000).toDateString()) {
    return date.toLocaleTimeString("zh-CN", { hour12: false });
  }
  return date.toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
}

export function AffiliationRefresh({ archive, checkedAt, failed }: {
  archive: Archive; checkedAt?: string; failed: boolean;
}) {
  const sample = archive.affiliation_refresh;
  const total = archive.profiles;
  if (!sample || total == null) return null;
  const { sampled_at: at, last_at: last, next_due_at: due, pending, last_minute: recent } = sample;
  const stale = failed || Date.parse(checkedAt ?? "") > (at + 90) * 1000;
  const valid = total - pending;
  // Rounding a nearly complete archive up to 100% would hide the remaining work.
  const percent = total ? Math.floor(valid * 1000 / total) / 10 : null;
  let status = "等待刷新";
  if (stale) status = "统计已过期";
  else if (!total) status = "暂无档案";
  else if (archive.scheduling?.background_refresh === false) status = "仅实时";
  else if (archive.degraded) status = "等待重试";
  else if (!pending) status = due && due > at ? `到期 ${refreshTime(due, at)}` : "全部有效";
  else if (archive.background_slots === 0) status = "等待空闲";
  else if (recent > 0) status = `${valid.toLocaleString("zh-CN")} 人`;

  return <section className="esi-affiliation" aria-label="军团归属刷新">
    <div className="esi-affiliation-coverage">
      <div className="esi-affiliation-ring" role="progressbar" aria-label="军团归属有效占比" aria-valuenow={percent ?? undefined}
        aria-valuetext={total ? `共 ${total} 人，${valid} 人的军团归属仍有效` : "暂无档案"}
        title={`共 ${total.toLocaleString("zh-CN")} 人，${valid.toLocaleString("zh-CN")} 人的军团归属仍有效`}>
        <i aria-hidden="true" style={{ background: `conic-gradient(var(--primary) ${percent ?? 0}%, var(--pane-line) 0)` }} />
        {percent === null ? "0" : `${percent}%`}
      </div>
      <div title="军团归属仍有效的人数占比"><strong>归属有效</strong><span data-warning={stale || archive.degraded}>{status}</span></div>
    </div>
    <div title="归属过期或缺失的人数"><span>待刷新</span><strong>{pending.toLocaleString("zh-CN")}</strong></div>
    <div title="近 60 秒刷新归属的人数，含实时和后台刷新"><span>刷新/分</span><strong>{recent.toLocaleString("zh-CN")}</strong></div>
    <div title="最近一次归属刷新"><span>上次刷新</span><strong>{refreshTime(last, at)}</strong></div>
  </section>;
}
