import {
  ChartColumn, ChevronRight, ChevronDown, Coins, Crosshair, ExternalLink, LifeBuoy, MapPin, Orbit,
  Rocket, ShieldAlert, ShieldMinus, Swords, UsersRound, type LucideIcon,
} from "lucide-react";
import { useState, type ReactNode } from "react";

import {
  AvatarFallback, AvatarImage, AvatarRoot, Button, Card, Disclosure, Empty, Modal, Progress,
  Select, Table, Tag,
} from "@/components/ui";

type SystemMetric = { id: number | null; name: string; value: number };
type ShipMetric = {
  id: number;
  name: string;
  kill_count: number;
  loss_count: number;
  last_fit?: {
    killmail_id: number;
    killmail_time: string;
    partial: boolean;
    slots: Array<{ slot: string; modules: Array<{ type_id: number; name: string; quantity: number }> }>;
  } | null;
};
type FleetShip = { id?: number | null; name: string; role?: string; count: number };
type FleetSizeWindow = {
  label: string;
  sample_count: number;
  average_size?: number;
  median_size?: number;
  buckets: Array<{ label: string; count: number; share: number }>;
};
type Engagement = {
  started_at: string;
  last_seen?: string | null;
  system_name: string;
  solar_system_id: number;
  region_name?: string | null;
  fleet_size?: number;
  event_count?: number;
  destroyed_count: number;
  loss_count: number;
  result_detail?: string;
  destroyed_value?: number | null;
  lost_value?: number | null;
  stable_pilot_count?: number;
  temporary_pilot_count?: number;
  composition_confidence?: string;
  composition_basis?: string;
  ships?: FleetShip[];
  destroyed_ships?: FleetShip[];
  lost_ships?: FleetShip[];
};
type Report = {
  data_events: number;
  data_window_days: number;
  engagement_count: number;
  generated_at?: string | null;
  last_activity: string | null;
  activity_hours?: number[];
  activity_week_hours?: number[][];
  peak_activity: string;
  recent_7d_kills?: number;
  recent_7d_losses?: number;
  fleet_size_label: string;
  fleet_size_windows?: FleetSizeWindow[];
  threat_level: string;
  threat_score: number;
  threat_reasons: string[];
  profiles: Array<{
    name: string;
    character_id: number;
    corporation_name: string;
    alliance_name: string | null;
    kill_count: number;
    loss_count: number;
    confidence: string;
    primary_roles?: Array<{ name: string; value: number }>;
  }>;
  recent_engagements: Engagement[];
  pilot_ships: ShipMetric[];
  common_associates: Array<{ id: number; name: string; engagement_count: number; last_seen?: string | null }>;
  top_systems: SystemMetric[];
  warnings: string[];
};

export type CombatAnalysisResult = { report: Report; partial: boolean };

const timeZone = "Asia/Shanghai";
const date = new Intl.DateTimeFormat("zh-CN", {
  timeZone, month: "numeric", day: "numeric",
  hour: "2-digit", minute: "2-digit", hour12: false,
});
const day = new Intl.DateTimeFormat("zh-CN", { timeZone, year: "numeric", month: "numeric", day: "numeric" });
const clock = new Intl.DateTimeFormat("zh-CN", { timeZone, hour: "2-digit", minute: "2-digit", hour12: false });
const numbers = new Intl.NumberFormat("zh-CN");
const percentage = new Intl.NumberFormat("zh-CN", { style: "percent", maximumFractionDigits: 1 });
const isk = new Intl.NumberFormat("zh-CN", { notation: "compact", maximumFractionDigits: 1 });
const highThreat = ["高", "很高", "极高"];

function ReportIcon({ icon: Icon, tone = "info" }: { icon: LucideIcon; tone?: "info" | "ship" | "support" | "neutral" }) {
  return <span className="combat-icon" data-tone={tone}><Icon aria-hidden="true" /></span>;
}

function ShipName({ name, count, role, id }: Omit<FleetShip, "count"> & { count?: number }) {
  const support = role === "后勤";
  return <span className="combat-ship-name">
    <AvatarRoot className="combat-hull size-7 rounded-md">
      {!!id && <AvatarImage alt="" loading="lazy" src={"https://images.evetech.net/types/" + id + "/icon?size=64"} />}
      <AvatarFallback>
        <ReportIcon icon={support ? LifeBuoy : Rocket} tone={support ? "support" : "ship"} />
      </AvatarFallback>
    </AvatarRoot>
    <span>{name}</span>
    {count != null && <span className="combat-ship-count">× {numbers.format(count)}</span>}
  </span>;
}

function ShipList({ ships }: { ships: FleetShip[] }) {
  return <ul className="combat-ship-list">
    {ships.map(ship => <li key={ship.id ?? ship.name}><ShipName {...ship} /></li>)}
  </ul>;
}

function numberColumn(title: string, dataIndex: string, width: string) {
  return {
    title: <span className="workspace-number">{title}</span>,
    dataIndex,
    width,
    render: (value: unknown) => (
      <span className="workspace-number">{typeof value === "number" ? numbers.format(value) : "—"}</span>
    ),
  };
}

function ReportPanel({ title, icon, tone, children, extra, scrollable }: {
  title: string;
  icon: LucideIcon;
  tone?: "info" | "ship" | "support";
  children: ReactNode;
  extra?: ReactNode;
  scrollable?: boolean;
}) {
  return <Card className="workspace-panel workspace-panel-flush combat-panel" role="region" aria-label={title}>
    <header className="workspace-panel-heading combat-panel-heading">
      <ReportIcon icon={icon} tone={tone} />
      <h3>{title}</h3>
      {extra && <span className="combat-panel-extra">{extra}</span>}
    </header>
    {scrollable ? (
      <div className="combat-panel-scroll" role="region" aria-label={`${title}列表`} tabIndex={0}>
        {children}
      </div>
    ) : children}
  </Card>;
}

const weekdays = ["一", "二", "三", "四", "五", "六", "日"];

function ActivityChart({ hours, week, peak }: { hours?: number[]; week?: number[][]; peak: string }) {
  const matrix = week?.length === 7 && week.every(row => row?.length === 24) ? week : [];
  const highest = Math.max(0, ...matrix.flat());
  const values = hours?.length === 24 ? hours : [];
  const max = Math.max(0, ...values);
  const peakHour = Number.parseInt(peak, 10);
  return <figure className="combat-activity workspace-panel-inset">
    <figcaption className="combat-activity-title">
      <strong><ReportIcon icon={ChartColumn} />活跃时段</strong>
      {peak && <span>{peak}</span>}
    </figcaption>
    {highest > 0 ? <>
      <div className="combat-week" role="img" aria-label={"周一到周日每小时加权活跃度，北京时间，主要时段 " + peak}>
        {matrix.map((row, index) => <div key={index} className="combat-week-row">
          <span>{weekdays[index]}</span>
          {row.map((value, hour) => <span key={hour}
            title={"周" + weekdays[index] + " " + hour + ":00 · 活跃度 " + numbers.format(value)}
            style={{ backgroundColor: value > 0
              ? "color-mix(in srgb, var(--primary) " + (18 + value / highest * 82) + "%, var(--pane-well))"
              : undefined }}
          />)}
        </div>)}
        <div className="combat-week-axis">
          {[0, 6, 12, 18, 23].map(hour => <span key={hour}
            style={{ gridColumn: hour + 2 }}>{String(hour).padStart(2, "0")}</span>)}
        </div>
      </div>
      <div className="combat-week-key combat-note">
        <span>北京时间</span>低
        {[0, 25, 50, 75, 100].map(step => <i key={step} aria-hidden="true"
          style={{ background: "color-mix(in srgb, var(--primary) " + step + "%, var(--pane-well))" }} />)}
        高
      </div>
    </> : max > 0 ? <>
      <div className="combat-chart" role="img" aria-label={`公开战报加权活跃度，北京时间。主要活跃时段 ${peak}`}>
        <div aria-hidden="true" className="combat-chart-scale"><span>{numbers.format(max)}</span><span>0</span></div>
        <div aria-hidden="true" className="combat-chart-bars">
          {values.map((value, hour) => <span
            key={hour}
            data-peak={(hour - peakHour + 24) % 24 < 4}
            style={{ height: `${value / max * 100}%` }}
            title={`${String(hour).padStart(2, "0")}:00 · 加权活跃度 ${numbers.format(value)}`}
          />)}
        </div>
      </div>
      <div className="combat-chart-hours" aria-hidden="true">
        {["00:00", "06:00", "12:00", "18:00", "24:00"].map(hour => <span key={hour}>{hour}</span>)}
      </div>
      <p className="combat-note">每小时加权活跃度 · 北京时间</p>
    </> : !peak && <p className="combat-note">暂无活跃度数据</p>}
  </figure>;
}

// Legacy labels overlap. The analyzer counts attacking pilots up to 4, 8 and 12 inclusive.
const fleetRanges: Record<string, string> = {
  "0–4人": "1–4 人",
  "4–8人": "5–8 人",
  "8–12人": "9–12 人",
  "12人以上": "≥13 人",
};

function FleetSizes({ windows, current, fallback, onChange }: {
  windows: FleetSizeWindow[];
  current?: FleetSizeWindow;
  fallback: string;
  onChange: (value: string) => void;
}) {
  const maximum = Math.max(0, ...(current?.buckets ?? []).map(bucket => bucket.count));
  return <section className="combat-fleet workspace-panel-inset" aria-label="常见小队规模">
    <div className="combat-fleet-controls workspace-controls">
      <div>
        <h3><ReportIcon icon={UsersRound} tone="support" />常见小队规模</h3>
      </div>
      {current && <Select
        label="小队规模统计范围"
        value={current.label}
        onValueChange={onChange}
        options={windows.map(({ label }) => ({
          value: label, label: label === "最近 30 个 KM" ? "最近 30 份" : label,
        }))}
      />}
    </div>
    {current && maximum > 0 ? (
      <>
        <dl className="combat-fleet-ranges">
          {current.buckets.map(bucket => {
            const range = fleetRanges[bucket.label] ?? bucket.label;
            return <div key={bucket.label} data-peak={bucket.count === maximum}>
              <dt>{range}</dt>
              <dd>
                <Progress label={range + "战报占比"} percent={bucket.share * 100} />
                <strong>{percentage.format(bucket.share)}</strong>
                <span className="combat-note">{numbers.format(bucket.count)} 份</span>
              </dd>
            </div>;
          })}
        </dl>
        <p className="combat-note combat-fleet-summary">
          <span>攻击方战报 {numbers.format(current.sample_count)} 份</span>
          {current.average_size != null && <span>平均 {numbers.format(current.average_size)} 人</span>}
          {current.median_size != null && <span>中位 {numbers.format(current.median_size)} 人</span>}
        </p>
      </>
    ) : <p className="combat-note">{current ? "暂无小队规模样本" : fallback || "暂无小队规模样本"}</p>}
  </section>;
}

function engagementTime(event: Engagement) {
  const start = new Date(event.started_at);
  const from = date.format(start);
  if (!event.last_seen) return from;
  const end = new Date(event.last_seen);
  if (!(end > start)) return from;
  return from + "–" + (day.format(start) === day.format(end) ? clock.format(end) : date.format(end));
}

function valueLabel(value: number | null | undefined, count: number) {
  if (value == null || (value === 0 && count > 0)) return "—";
  return `${isk.format(value)} ISK`;
}

function EngagementDetail({ event }: { event: Engagement }) {
  const fleet = event.ships ?? [];
  const destroyed = event.destroyed_ships ?? [];
  const lost = event.lost_ships ?? [];
  const formation = [
    event.stable_pilot_count == null ? null : `稳定 ${event.stable_pilot_count} 人`,
    event.temporary_pilot_count == null ? null : `临时 ${event.temporary_pilot_count} 人`,
  ].filter(Boolean).join(" · ");
  const hasValue = event.destroyed_value != null || event.lost_value != null;
  const hasComposition = event.fleet_size != null || formation || fleet.length || destroyed.length || lost.length;
  return <div className="combat-battle-detail">
    {event.result_detail && <p className="combat-battle-overview">{event.result_detail}</p>}
    {hasComposition || hasValue ? <dl className="combat-battle-fields">
      {(event.fleet_size != null || formation) && <div>
        <dt><UsersRound aria-hidden="true" />观察编队</dt>
        {event.fleet_size != null && <dd>{numbers.format(event.fleet_size)} 人</dd>}
        {formation && <dd>{formation}</dd>}
      </div>}
      {hasValue && <div>
        <dt><Coins aria-hidden="true" />战报估值</dt>
        <dd>击毁 {valueLabel(event.destroyed_value, event.destroyed_count)}</dd>
        <dd>损失 {valueLabel(event.lost_value, event.loss_count)}</dd>
      </div>}
      {fleet.length > 0 && <div>
        <dt><Rocket aria-hidden="true" />参战舰船</dt>
        <dd><ShipList ships={fleet} /></dd>
      </div>}
      {(destroyed.length > 0 || lost.length > 0) && <div>
        <dt><Crosshair aria-hidden="true" />击毁／损失舰船</dt>
        {destroyed.length > 0 && <dd className="combat-ship-group"><span>击毁</span><ShipList ships={destroyed} /></dd>}
        {lost.length > 0 && <dd className="combat-ship-group"><span>损失</span><ShipList ships={lost} /></dd>}
      </div>}
    </dl> : <p className="combat-note">暂无编队或舰船明细</p>}
    {(event.composition_confidence || event.composition_basis) && <p className="combat-note combat-battle-source">
      {[event.composition_confidence && `编队置信度 ${event.composition_confidence}`, event.composition_basis]
        .filter(Boolean).join(" · ")}
    </p>}
  </div>;
}

function EngagementRow({ event, initial }: { event: Engagement; initial: boolean }) {
  const [expanded, setExpanded] = useState(initial);
  return <details className="combat-battle" open={expanded} onToggle={e => setExpanded(e.currentTarget.open)}>
    <summary>
      <ReportIcon icon={MapPin} />
      <span className="combat-battle-lead">
        <strong>{event.system_name || `星系 ${event.solar_system_id}`}</strong>
        <span className="combat-battle-meta">
          <time dateTime={event.started_at}>{engagementTime(event)}</time>
          {event.region_name && <span>{event.region_name}</span>}
          {event.fleet_size != null && <span>{numbers.format(event.fleet_size)} 人</span>}
          {event.event_count != null && <span>{numbers.format(event.event_count)} 份战报</span>}
        </span>
      </span>
      <span className="combat-battle-score">
        <Tag className="combat-score-tag" color="blue"><Crosshair aria-hidden="true" />击毁 {numbers.format(event.destroyed_count)}</Tag>
        <Tag className="combat-score-tag" color={event.loss_count > 0 ? "orange" : "gray"}><ShieldMinus aria-hidden="true" />损失 {numbers.format(event.loss_count)}</Tag>
      </span>
      <ChevronDown className="combat-battle-chevron" size={16} aria-hidden="true" />
    </summary>
    {expanded && <EngagementDetail event={event} />}
  </details>;
}

function EngagementList({ events }: { events: Engagement[] }) {
  if (!events.length) return <Empty description="暂无近期交战" />;
  return <ol className="combat-timeline">
    {events.map((event, index) => <li key={event.solar_system_id + "-" + event.started_at}>
      <EngagementRow event={event} initial={index === 0} />
    </li>)}
  </ol>;
}

export function PilotReport({ report, partial, observed, onAnalyze }: CombatAnalysisResult & {
  observed: ReadonlyMap<number, string>;
  onAnalyze: (name: string) => void;
}) {
  const [selected, setSelected] = useState("");
  const [fit, setFit] = useState<ShipMetric | null>(null);
  const pilot = report.profiles[0];
  if (!pilot) return <Card className="workspace-panel workspace-panel-state">
    <Empty description="报告中没有可显示的角色" />
  </Card>;

  const hasSamples = report.data_events > 0;
  const latest = report.recent_engagements[0];
  const latestLocation = latest?.system_name?.split(" / ")[0];
  const latestTime = latest?.started_at ?? report.last_activity;
  const windows = report.fleet_size_windows ?? [];
  const current = windows.find(item => item.label === selected)
    ?? windows.find(item => item.sample_count > 0) ?? windows[0];
  const most = Math.max(0, ...(current?.buckets ?? []).map(bucket => bucket.count));
  const peaks = current?.buckets.filter(bucket => bucket.count === most && most > 0) ?? [];
  const typical = peaks.length === 1 ? fleetRanges[peaks[0].label] ?? peaks[0].label : null;
  const style = typical === "1 人" ? "单人作战" : typical === "2–5 人" ? "小队作战 · 2–5 人" : typical && "常见 " + typical;
  const associates = [...report.common_associates].sort((a, b) => Number(observed.has(b.id)) - Number(observed.has(a.id)));
  const detected = associates.filter(person => observed.has(person.id)).length;
  const maxActivity = Math.max(1, ...report.top_systems.map(system => system.value));
  return <section aria-label="分析报告" className="combat-analysis-report" data-has-stats={hasSamples}>
    <Card className="workspace-panel workspace-panel-flush combat-report-overview">
      <header className="combat-profile-header workspace-panel-inset">
        <AvatarRoot className="combat-portrait size-16 rounded-xl">
          <AvatarImage alt="" src={`https://images.evetech.net/characters/${pilot.character_id}/portrait?size=128`} />
          <AvatarFallback>{pilot.name.slice(0, 2)}</AvatarFallback>
        </AvatarRoot>
        <div className="combat-profile-name">
          <div className="combat-profile-title">
            <h2>{pilot.name}</h2>
            {style && hasSamples && <Tag color="blue">{style}</Tag>}
            {partial ? <Tag color="orange">数据不完整 · 暂不评级</Tag> : hasSamples && (
              <Tag color={highThreat.includes(report.threat_level) ? "red" : "gray"}>
                <ShieldAlert size={14} aria-hidden="true" />历史威胁{report.threat_level} · {report.threat_score}
              </Tag>
            )}
          </div>
          <div className="combat-identity">
            <p>{[pilot.corporation_name, pilot.alliance_name].filter(Boolean).join(" · ")}</p>
            {pilot.primary_roles?.slice(0, 2).map(role => <Tag key={role.name} color="gray">{role.name}</Tag>)}
          </div>
        </div>
        <Button asChild variant="outline" size="sm" className="combat-profile-link">
          <a href={`https://zkillboard.com/character/${pilot.character_id}/`} target="_blank" rel="noreferrer" aria-label="zKillboard">
            <span>zKillboard</span><ExternalLink size={14} aria-hidden="true" />
          </a>
        </Button>
      </header>
      {hasSamples && <>
        <dl className="combat-stats workspace-panel-inset">
          <div>
            <dt><Crosshair />击毁</dt>
            <dd>{numbers.format(pilot.kill_count)}</dd>
            {report.recent_7d_kills != null && <dd>近 7 天 {report.recent_7d_kills}</dd>}
          </div>
          <div>
            <dt><ShieldMinus />损失</dt>
            <dd>{numbers.format(pilot.loss_count)}</dd>
            {report.recent_7d_losses != null && <dd>近 7 天 {report.recent_7d_losses}</dd>}
          </div>
          <div>
            <dt><Swords />交战</dt>
            <dd>{numbers.format(report.engagement_count)}</dd>
            <dd>近 {report.data_window_days} 天</dd>
          </div>
          <div>
            <dt><MapPin />{latest ? "最近交战" : "最近活动"}</dt>
            <dd title={latest?.system_name}>
              {latest ? latestLocation || "星系 " + latest.solar_system_id : "—"}
              {latestLocation && latestLocation !== latest?.system_name && <small> 等</small>}
            </dd>
            {latestTime && <dd><time dateTime={latestTime}>{date.format(new Date(latestTime))}</time></dd>}
          </div>
        </dl>
        <div className="combat-overview workspace-panel-divider">
          <FleetSizes windows={windows} current={current} fallback={report.fleet_size_label} onChange={setSelected} />
          <ActivityChart week={report.activity_week_hours} hours={report.activity_hours} peak={report.peak_activity} />
        </div>
      </>}
      <div className="combat-evidence workspace-panel-divider workspace-panel-inset">
        <span>{report.data_window_days} 天 · {numbers.format(report.data_events)} 份公开战报</span>
        {hasSamples && !partial && <span>置信度 {pilot.confidence}</span>}
        {report.generated_at && <span>报告生成 <time dateTime={report.generated_at}>{date.format(new Date(report.generated_at))}</time></span>}
        {!partial && hasSamples && report.threat_reasons.length > 0 && (
          <Disclosure title="评分依据" className="combat-evidence-detail">
            <ul className="m-0 list-disc ps-4">
              {report.threat_reasons.map((reason, index) => <li key={index}>{reason}</li>)}
            </ul>
          </Disclosure>
        )}
      </div>
      {report.warnings.length > 0 && <p role="status" className="combat-warning workspace-panel-divider workspace-panel-inset">
        {report.warnings.join("。")}
      </p>}
      {!hasSamples && <div className="workspace-panel-divider workspace-panel-state">
        <Empty description={partial ? "公开战报未全部返回" : "暂无公开战报"} />
      </div>}
    </Card>
    {hasSamples && <>
      <ReportPanel title="近期交战" icon={Swords} extra={`${report.recent_engagements.length} 场`}>
        <EngagementList events={report.recent_engagements} />
      </ReportPanel>
      <div className="combat-relationships" role="region" aria-label="舰船、队友和星系统计">
        <ReportPanel title="常用舰船" icon={Rocket} tone="ship" extra={`${report.pilot_ships.length} 种`} scrollable>
          <Table<ShipMetric> className="workspace-data-table combat-table" data={report.pilot_ships}
            rowKey="id" pagination={false} noDataElement="暂无舰船样本"
            columns={[
              { title: "舰船", render: (_, ship) => ship.last_fit?.slots.length
                ? <button type="button" className="combat-drilldown" aria-label={"查看装配 " + ship.name}
                    onClick={() => setFit(ship)}>
                    <ShipName name={ship.name} id={ship.id} /><ChevronRight size={14} aria-hidden="true" />
                  </button>
                : <ShipName name={ship.name} id={ship.id} /> },
              numberColumn("击毁", "kill_count", "22%"),
              numberColumn("损失", "loss_count", "22%"),
            ]}
          />
        </ReportPanel>
        <ReportPanel title="常见队友" icon={UsersRound} tone="support" scrollable
          extra={detected ? <Tag color="red">监控中发现 {detected} 人</Tag> : associates.length + " 人"}>
          {associates.length > 0 ? <ul className="combat-associates">
            {associates.map(associate => <li key={associate.id}>
              <AvatarRoot className="size-8">
                <AvatarImage alt="" loading="lazy" src={"https://images.evetech.net/characters/" + associate.id + "/portrait?size=64"} />
                <AvatarFallback>{associate.name.slice(0, 2)}</AvatarFallback>
              </AvatarRoot>
              <div>
                <button type="button" className="combat-drilldown" onClick={() => onAnalyze(associate.name)}
                  aria-label={"分析 " + associate.name}>
                  {associate.name}
                </button>
                {associate.last_seen && <p className="combat-note">
                  最近 <time dateTime={associate.last_seen}>{date.format(new Date(associate.last_seen))}</time>
                </p>}
              </div>
              <div className="combat-associate-count">
                {observed.has(associate.id) && <Tag color="red">{observed.get(associate.id)}</Tag>}
                <span className="combat-note">共同交战 {numbers.format(associate.engagement_count)} 次</span>
              </div>
            </li>)}
          </ul> : <Empty description="暂无共同交战样本" />}
        </ReportPanel>
        <ReportPanel title="作战星系" icon={Orbit} extra={`${report.top_systems.length} 个`} scrollable>
          <Table<SystemMetric> className="workspace-data-table combat-table" data={report.top_systems}
            rowKey={system => system.id ?? system.name} pagination={false} noDataElement="暂无星系样本"
            columns={[
              { title: "星系", render: (_, system) => <a className="combat-drilldown"
                href={"/?system=" + encodeURIComponent(system.name)} aria-label={"在星图查看 " + system.name}>
                {system.name}<ChevronRight size={14} aria-hidden="true" />
              </a> },
              {
                ...numberColumn("加权活跃度", "value", "56%"),
                render: (_, system) => <span className="combat-system-activity">
                  <span aria-hidden="true"><span style={{ width: `${system.value / maxActivity * 100}%` }} /></span>
                  <span className="workspace-number">{numbers.format(system.value)}</span>
                </span>,
              },
            ]}
          />
        </ReportPanel>
      </div>
      {fit?.last_fit && <Modal title={fit.name + " · 最近损失装配"} close={() => setFit(null)}>
        <div className="combat-fit-source">
          <time dateTime={fit.last_fit.killmail_time}>
            {day.format(new Date(fit.last_fit.killmail_time))} {clock.format(new Date(fit.last_fit.killmail_time))} 北京时间
          </time>
          {fit.last_fit.partial && <Tag color="orange">部分物品未解析</Tag>}
          <Button asChild size="sm" variant="outline">
            <a href={"https://zkillboard.com/kill/" + fit.last_fit.killmail_id + "/"} target="_blank" rel="noreferrer">
              战报 #{fit.last_fit.killmail_id} <ExternalLink aria-hidden="true" />
            </a>
          </Button>
        </div>
        <dl className="combat-fit">
          {fit.last_fit.slots.map(group => <div key={group.slot}>
            <dt>{group.slot}</dt>
            <dd>
              {group.modules.map(item => <ShipName key={item.type_id} id={item.type_id}
                name={item.name} count={item.quantity} />)}
            </dd>
          </div>)}
        </dl>
      </Modal>}
    </>}
  </section>;
}
