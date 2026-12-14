import { useEffect, useState, type CSSProperties } from "react";
import { ChevronLeft, ChevronRight, RefreshCw } from "lucide-react";
import { Button, Drawer, Tooltip } from "@/components/ui";
import { apiRequest } from "./api";

const GROUPS = [
  ["在场", "当前在场"],
  ["24小时内", "离场 · 24 小时内"],
  ["1–7天", "1 至 7 天"],
  ["7–30天", "7 至 30 天"],
  ["30天+", "超过 30 天"],
] as const;

type ActivityPage = {
  items: { character_id: number; name: string; last_seen_at: number }[];
  next_cursor: string | null;
};

function ActivityList({ tier }: { tier: number }) {
  const [cursors, setCursors] = useState([""]);
  const [page, setPage] = useState<ActivityPage>();
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const cursor = cursors[cursors.length - 1];

  useEffect(() => {
    const controller = new AbortController();
    const query = new URLSearchParams({ tier: String(tier) });
    if (cursor) query.set("cursor", cursor);
    setPage(undefined);
    setFailed(false);
    apiRequest<ActivityPage>("/api/v1/admin/personnel-activity?" + query, { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setPage(result); })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [cursor, tier, retry]);

  const previous = cursors.length > 1;
  const next = page?.next_cursor;
  return <div className="esi-roster">
    <div className="esi-roster-heading">
      <span>角色</span><span>最近出现</span>
    </div>
    <div className="esi-roster-scroll" key={cursor} aria-busy={!page && !failed}>
      {failed ? <div role="alert">名单加载失败
        <Button variant="ghost" onClick={() => setRetry(n => n + 1)} icon={<RefreshCw />}>重试</Button>
      </div> : !page ? <span role="status">加载中…</span>
        : !page.items.length ? <span role="status">暂无人员</span>
        : <ul>{page.items.map(item => {
          const seen = new Date(item.last_seen_at * 1000);
          return <li key={item.character_id}>
            <span>{item.name}<small>ID {item.character_id}</small></span>
            {item.last_seen_at > 0 && Number.isFinite(seen.getTime()) ? <time dateTime={seen.toISOString()}>
              {seen.toLocaleString("zh-CN", { hour12: false })}
            </time> : "—"}
          </li>;
        })}</ul>}
    </div>
    {(previous || next) && <nav aria-label="人员名单分页">
      <Button variant="outline" size="icon-sm" aria-label="上一页" disabled={!previous}
        onClick={() => setCursors(values => values.slice(0, -1))} icon={<ChevronLeft />} />
      <span aria-live="polite">第 {cursors.length} 页</span>
      <Button variant="outline" size="icon-sm" aria-label="下一页" disabled={!next}
        onClick={() => next && setCursors(values => [...values, next])} icon={<ChevronRight />} />
    </nav>}
  </div>;
}

export function PersonnelActivity({ counts }: { counts: number[] }) {
  const [selected, setSelected] = useState<number | null>(null);
  if (counts.length !== GROUPS.length || !counts.every(n => Number.isSafeInteger(n) && n >= 0)) return null;
  const total = counts.reduce((sum, n) => sum + n, 0);
  const details = counts.map((n, index) => {
    const share = total ? n / total * 100 : 0;
    const rate = n > 0 && share < 0.1 ? "<0.1%" : share.toLocaleString("zh-CN", { maximumFractionDigits: 1 }) + "%";
    return GROUPS[index][1] + " · " + n.toLocaleString("zh-CN") + " 人 · " + rate;
  });

  return <>
    <div className="esi-activity" role="group" aria-label="按最后出现时间统计人数">
      {GROUPS.map(([short], index) => {
        const start = counts.slice(0, index).reduce((sum, n) => sum + n, 0);
        const style = {
          "--start": (total ? start / total * 100 : 0) + "%",
          "--share": (total ? counts[index] / total * 100 : 0) + "%",
        } as CSSProperties;
        return <Tooltip key={short} content={details[index]}>
          <button type="button" style={style} aria-label={details[index]} aria-haspopup="dialog"
            onClick={() => setSelected(index)}>
            <span className="esi-activity-slice" aria-hidden="true" />
            <span className="esi-activity-key">{short}</span>
            <strong>{counts[index].toLocaleString("zh-CN")}</strong>
          </button>
        </Tooltip>;
      })}
    </div>
    <Drawer title={selected === null ? "人员名单" : details[selected]} className="esi-drawer esi-roster-drawer"
      open={selected !== null} onClose={() => setSelected(null)}>
      {selected !== null && <ActivityList key={selected} tier={selected + 1} />}
    </Drawer>
  </>;
}
