import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, Bot, CircleAlert, CircleCheck, CircleX, Clock3, Eye, KeyRound, MessageCircle, Power, RefreshCw, Send, Settings2 } from "lucide-react";

import { ManagementError, ManagementPageHeader } from "@/components/ManagementPage";
import { useOperationFeedback } from "@/components/operationFeedback";
import { Button, Empty, Field, FormDialog, Input, MetricValue, Modal, Spin, Switch, Tag } from "@/components/ui";
import { ApiError, apiRequest } from "./api";
import { BotDeliveryInsights, LastDeliveryError, overviewMetrics, type DeliveryMetrics } from "./BotDeliveryInsights";
import "./bot-integrations.css";

const path = "/api/v1/admin/bot-integrations";
const queryKey = ["admin", "bot-integrations"] as const;

interface BotField {
  key: string;
  label: string;
  secret: boolean;
  max_length: number;
  configured: boolean;
  clearable?: boolean;
  value?: string;
}

interface BotPlatform {
  id: string;
  title: string;
  enabled: boolean;
  credentials_configured: boolean;
  running: boolean;
  delivery_failed?: boolean;
  delivery_metrics?: DeliveryMetrics | null;
  event_delivery?: {
    total: number;
    delivered: number;
    expired: number;
    rejected: number;
    superseded: number;
    oldest_pending_seconds: number | null;
  } | null;
  runtime_error?: string | null;
  delivery_stats?: { success: number; failed: number } | null;
  editable: boolean;
  configuration_error: boolean;
  revision: string;
  fields: BotField[];
}

interface BotIntegrations { platforms: BotPlatform[] }

function BotSettingsDialog({ platform, close }: { platform: BotPlatform; close: () => void }) {
  const client = useQueryClient();
  const feedback = useOperationFeedback();
  const [enabled, setEnabled] = useState(platform.enabled);
  const [fields, setFields] = useState<Record<string, string | null>>({});
  const [saving, setSaving] = useState(false);

  async function save() {
    setSaving(true);
    try {
      const next = await apiRequest<BotIntegrations>(path, {
        method: "POST",
        body: JSON.stringify({ id: platform.id, revision: platform.revision, enabled, fields }),
      });
      await client.cancelQueries({ queryKey });
      client.setQueryData(queryKey, next);
      const updated = next.platforms.find(item => item.id === platform.id);
      if (updated?.enabled && !updated.running) feedback.warning("已保存，机器人未运行");
      else feedback.success("BOT 配置已保存");
      close();
    } catch (error) {
      feedback.operationError(error, "BOT 配置保存失败");
      if (error instanceof ApiError && error.code === "settings_conflict") {
        await client.invalidateQueries({ queryKey });
        close();
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <FormDialog title={`配置${platform.title}`} close={close} busy={saving}
      size="form" className="bot-platform-setup workspace-controls" onSubmit={() => void save()}>
      <div className="bot-platform-switch">
        <span>启用机器人</span>
        <Switch aria-label="启用机器人" checked={enabled} onChange={setEnabled} disabled={saving} />
      </div>
      {platform.fields.map(field => {
        const Control = field.secret ? Input.Password : Input;
        const removing = fields[field.key] === null;
        return (
          <div key={field.key}>
            <Field label={field.label}>
              <Control value={fields[field.key] ?? (field.secret ? "" : field.value ?? "")}
                placeholder={removing ? "保存时移除" : field.secret && field.configured ? "已配置，留空保留" : undefined}
                autoComplete={field.secret ? "new-password" : "off"} maxLength={field.max_length}
                disabled={saving}
                onChange={value => setFields(current => ({ ...current, [field.key]: value }))} />
            </Field>
            {field.clearable && field.configured && (
              <Button variant="ghost" type="button" size="sm" disabled={saving}
                onClick={() => setFields(current => ({ ...current, [field.key]: removing ? "" : null }))}>
                {removing ? "保留密钥" : "移除密钥"}
              </Button>
            )}
          </div>
        );
      })}
    </FormDialog>
  );
}

function PlatformArt({ id }: { id: string }) {
  if (id !== "qq" && id !== "feishu") return <Bot className="bot-art" aria-hidden="true" />;

  return (
    <svg className="bot-art" viewBox="0 0 240 170" fill="none" aria-hidden="true">
      <circle cx="132" cy="86" r="75" fill="currentColor" opacity=".06" />
      <circle cx="132" cy="86" r="61" fill="currentColor" opacity=".09" />
      <g stroke="currentColor" strokeLinecap="round" strokeWidth="2" opacity=".65">
        <path d="M46 42h10m-5-5v10m149 77h12m-6-6v12M181 14h6m-3-3v6" />
        <circle cx="212" cy="66" r="3" />
        <circle cx="77" cy="139" r="2" />
      </g>
      {id === "qq" ? <>
        <ellipse cx="126" cy="88" rx="109" ry="38" transform="rotate(-22 126 88)"
          stroke="currentColor" strokeDasharray="3 5" opacity=".45" />
        <g transform="rotate(9 150 98)">
          <path fill="currentColor" opacity=".3" d="M130 68h39a29 29 0 0 1 13 55l4 13-21-10h-35a29 29 0 0 1 0-58" />
          <path stroke="var(--pane-surface)" strokeWidth="5" strokeLinecap="round" d="M141 93h36m-36 12h24" />
        </g>
        <g transform="rotate(-8 112 78)">
          <path fill="currentColor" d="M101 37h25a37 37 0 0 1 0 74h-21l-25 13 5-17a37 37 0 0 1 16-70" />
          <g fill="var(--pane-surface)">
            <circle cx="94" cy="74" r="5" /><circle cx="114" cy="74" r="5" /><circle cx="134" cy="74" r="5" />
          </g>
        </g>
      </> : <>
        <path d="M12 115c43 20 79-24 53-32-28-9-33 53 25 41 14-3 22-9 32-19"
          stroke="currentColor" strokeDasharray="5 5" strokeWidth="2" strokeLinecap="round" opacity=".65" />
        <path d="m68 69 124-42-30 108-37-30-15 18-6-39Z" fill="currentColor" opacity=".3" />
        <path d="M68 69 192 27l-88 57Z" fill="currentColor" opacity=".7" />
        <path d="M110 123 119 91 192 27Z" fill="currentColor" opacity=".55" />
        <path d="M110 123 119 91l14 10Z" fill="currentColor" />
        <path d="M119 91 192 27l-30 108Z" fill="currentColor" />
      </>}
    </svg>
  );
}

function deliveryRateLabel(success: number, total: number) {
  const rate = total ? (success / total) * 100 : null;
  let label = "—";
  if (rate !== null) {
    if (rate > 0 && rate < 0.1) label = "<0.1%";
    else if (rate < 100 && rate > 99.9) label = ">99.9%";
    else label = `${Number(rate.toFixed(1))}%`;
  }

  return label;
}

function DeliveryStats({ platform }: { platform: BotPlatform }) {
  const stats = platform.delivery_stats;
  const total = stats ? stats.success + stats.failed : 0;
  const label = deliveryRateLabel(stats?.success ?? 0, total);
  const events = platform.event_delivery;
  const delay = events?.oldest_pending_seconds;
  return (
    <section className="bot-delivery" aria-label="发送统计">
      <div className="bot-rate">
        <div>
          <span>{!stats ? "暂无统计" : total ? "发送成功率" : "暂无发送"}</span>
          <strong>{label}</strong>
          {stats && <span className="bot-total">共 {total.toLocaleString("zh-CN")} 次</span>}
        </div>
        {events && <div title="平台接受的事件数 / 已处理的可通知事件数，重试不重复计数">
          <span>事件覆盖率</span>
          <strong>{deliveryRateLabel(events.delivered, events.total)}</strong>
          <span className="bot-total">{events.delivered.toLocaleString("zh-CN")} / {events.total.toLocaleString("zh-CN")} 条</span>
        </div>}
        <PlatformArt id={platform.id} />
      </div>
      <div className="bot-results">
        <div className="workspace-stat-strip bot-delivery-counts">
          <MetricValue icon={<CircleCheck />} label="成功" value={stats?.success.toLocaleString("zh-CN") ?? "—"} />
          <MetricValue icon={<CircleX />} label="失败" value={stats?.failed.toLocaleString("zh-CN") ?? "—"}
            tone={stats?.failed ? "danger" : undefined} />
        </div>
      </div>
      {events && <dl className="bot-measures bot-outcomes" aria-label="事件投递明细">
        <div><dt>过期</dt><dd data-alert={events.expired > 0}>{events.expired.toLocaleString("zh-CN")}</dd></div>
        <div><dt>拒收</dt><dd data-alert={events.rejected > 0}>{events.rejected.toLocaleString("zh-CN")}</dd></div>
        <div title="恢复时已有更新的星系状态"><dt>已替代</dt><dd>{events.superseded.toLocaleString("zh-CN")}</dd></div>
        <div><dt>最久待发</dt><dd data-alert={delay != null && delay >= 30}>{delay == null ? "—" : String(delay) + " s"}</dd></div>
      </dl>}
      <BotDeliveryInsights metrics={platform.delivery_metrics} />
    </section>
  );
}

function BotPlatformCard({ platform, issues }: { platform: BotPlatform; issues: string[] }) {
  const [editing, setEditing] = useState<BotPlatform | null>(null);
  const Icon = platform.id === "qq" ? MessageCircle : platform.id === "feishu" ? Send : Bot;
  const action = platform.editable ? `配置${platform.title}` : `查看${platform.title}配置`;
  const canView = !platform.configuration_error && platform.fields.length > 0;

  return (
    <li className="workspace-panel bot-platform-row" data-platform={platform.id}>
      <header className="workspace-panel-heading bot-platform-title">
        <span className="bot-platform-icon" aria-hidden="true"><Icon /></span>
        <h2>{platform.title}</h2>
        <Tag color={platform.running ? "green" : platform.enabled ? "orange" : "gray"}>
          {platform.running ? "运行中" : "未运行"}
        </Tag>
        {platform.editable || canView ? (
          <Button size="icon" variant="ghost" aria-label={action} title={action}
            aria-haspopup="dialog" onClick={() => setEditing(platform)}>
            {platform.editable ? <Settings2 aria-hidden="true" /> : <Eye aria-hidden="true" />}
          </Button>
        ) : <Tag>只读</Tag>}
      </header>
      {issues.length > 0 && (
        <div className="bot-platform-alert" role="status">
          <CircleAlert aria-hidden="true" />{issues.join("、")}
        </div>
      )}
      <DeliveryStats platform={platform} />
      <footer className="bot-platform-details">
        {platform.configuration_error ? "配置状态未知" : <>
          <span><Power aria-hidden="true" />{platform.enabled ? "已启用" : "未启用"}</span>
          <span><KeyRound aria-hidden="true" />凭据{platform.credentials_configured ? "已配置" : "未配置"}</span>
        </>}
        <LastDeliveryError metrics={platform.delivery_metrics} />
      </footer>
      {editing && (editing.editable ? <BotSettingsDialog platform={editing} close={() => setEditing(null)} /> : (
        <Modal title={`${editing.title}配置（只读）`} close={() => setEditing(null)}>
          <dl className="bot-config-facts" aria-label="配置明细">
            {editing.fields.map(field => (
              <div key={field.key}>
                <dt>{field.label}</dt>
                <dd>{field.configured ? (!field.secret && field.value) || "已配置" : "未配置"}</dd>
              </div>
            ))}
          </dl>
        </Modal>
      ))}
    </li>
  );
}

function platformIssues(platform: BotPlatform) {
  const reasons: string[] = [];
  if (platform.configuration_error) reasons.push("配置读取失败");
  if (platform.delivery_failed) reasons.push("最近投递失败");
  if (platform.runtime_error) reasons.push(platform.runtime_error === "source_missing" ? "机器人目录缺失" : "最近运行异常");
  if (!platform.configuration_error && platform.enabled && !platform.running) reasons.push("已启用，进程未运行");
  return reasons;
}

export function AdminBotIntegrationsPage() {
  const { data, isPending, isFetching, isError, refetch } = useQuery({
    queryKey,
    queryFn: ({ signal }) => apiRequest<BotIntegrations>(path, { signal }),
    retry: false,
    refetchInterval: 60_000,
  });

  const platforms = data?.platforms;
  const overview = overviewMetrics(platforms?.map(p => p.delivery_metrics) ?? []);
  const cards = platforms?.map(platform => ({ platform, issues: platformIssues(platform) }));
  const affected = cards?.filter(card => card.issues.length > 0).length;

  return (
    <section className="content-page account-page ui-management-page bot-integrations-page">
      <ManagementPageHeader title="BOT 接入" extra={
        <Button className="bot-refresh" variant="ghost" size="icon" title="刷新状态" aria-label="刷新状态"
          loading={isFetching} icon={<RefreshCw aria-hidden="true" />} onClick={() => void refetch()}>
          <span className="sr-only">刷新状态</span>
        </Button>
      } />
      {isError && <ManagementError error={platforms ? "刷新失败，当前显示上次读取的状态。" : "读取 BOT 接入状态失败，请刷新重试。"} />}
      <section className="workspace-panel bot-overview" aria-label="接入概况">
        <MetricValue icon={<Activity />} label="运行中" value={platforms?.filter(p => p.running).length ?? "—"} />
        <MetricValue icon={<Bot />} label="通知平台" value={platforms?.length ?? "—"} />
        <MetricValue icon={<Send />} label="今日发送" value={overview.today} />
        <MetricValue icon={<Clock3 />} label="平均延迟" value={overview.average} />
        <MetricValue icon={<CircleAlert />} label="异常平台" value={affected ?? "—"} tone={affected ? "danger" : undefined} />
      </section>
      {cards?.length ? (
        <ul className="bot-platform-list" aria-label="通知平台">
          {cards.map(({ platform, issues }) => <BotPlatformCard key={platform.id} platform={platform} issues={issues} />)}
        </ul>
      ) : (
        <div className="workspace-panel workspace-panel-state bot-platform-state">
          {isPending ? <Spin tip="正在读取接入状态" /> : <Empty description={platforms ? "暂无通知平台" : "暂无平台数据"} />}
        </div>
      )}
    </section>
  );
}
