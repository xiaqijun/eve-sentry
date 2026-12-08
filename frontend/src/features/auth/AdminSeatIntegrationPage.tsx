import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Button, Card, ConfirmDialog, FieldControl, FieldLabel, Modal, Space, Switch, Tabs, TabsContent, TabsList, TabsTrigger, Tag, Typography } from "@/components/ui";
import { Activity, Copy as IconCopy, History, KeyRound, Link2, RefreshCw, Settings2 } from "lucide-react";
import { copyToClipboard } from "../../lib/clipboard";

import { ManagementError, ManagementPageHeader } from "../../components/ManagementPage";
import { useOperationFeedback } from "../../components/operationFeedback";
import { apiPath, fetchCurrentSeatServiceToken, fetchSeatActivity, fetchSeatErrors, fetchSeatIntegration, fetchSeatUsage, saveSeatServiceToken, updateSeatIntegration } from "./api";
import type { SeatActivity, SeatErrorEntry, SeatIntegrationSettings, SeatUsage } from "./types";

const activityKinds: Record<string, { label: string; icon: typeof KeyRound }> = {
  "seat.integration.enabled": { label: "启用 SeAT 接入", icon: Settings2 },
  "seat.integration.disabled": { label: "关闭 SeAT 接入", icon: Settings2 },
  "seat.integration.token_updated": { label: "更新服务令牌", icon: KeyRound },
  "seat.integration.token_copy": { label: "复制服务令牌", icon: IconCopy },
  "seat_key.created": { label: "签发客户端密钥", icon: KeyRound },
  "seat_key.revoked": { label: "撤销客户端密钥", icon: KeyRound },
};

const localDateTime = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
});

function SeatTime({ value }: { value: string }) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? <>—</> : <time dateTime={value}>{localDateTime.format(date)}</time>;
}

function SeatAuthBadge({ settings }: { settings: SeatIntegrationSettings | null }) {
  if (!settings) return <>—</>;
  if (!settings.enabled) return <Tag>未启用</Tag>;
  if (!settings.token_configured) return <Tag color="orange">缺少令牌</Tag>;
  return settings.last_authenticated_at ? <Tag color="green">鉴权成功</Tag> : <Tag>等待鉴权</Tag>;
}

function SeatActivityPeople({ entry }: { entry: SeatActivity }) {
  const serviceAction = entry.action === "seat_key.created" || entry.action === "seat_key.revoked";
  return <dl className="seat-activity-people">
    {serviceAction ? <>
      <div><dt>来源</dt><dd>SeAT 服务</dd></div>
      <div><dt>关联账号</dt><dd>{entry.account_name || "未记录"}</dd></div>
    </> : <div><dt>操作人</dt><dd>{entry.actor_name || "未记录"}</dd></div>}
  </dl>;
}

type LogColumn<T> = { label: string; value: (entry: T) => ReactNode };
const logLabels = { activity: "接入日志", usage: "消费日志", errors: "异常日志" } as const;
type SeatLogTab = keyof typeof logLabels;

const usageColumns: LogColumn<SeatUsage>[] = [
  { label: "预警账号", value: entry => entry.account_name },
  { label: "星系", value: entry => entry.system_name || entry.system_id || "未记录" },
  { label: "开始时间", value: entry => <SeatTime value={entry.started_at} /> },
  { label: "结束时间", value: entry => <SeatTime value={entry.ended_at} /> },
  { label: "预警时长", value: entry => `${entry.duration_seconds} 秒` },
];

const errorColumns: LogColumn<SeatErrorEntry>[] = [
  { label: "发生时间", value: entry => <SeatTime value={entry.created_at} /> },
  { label: "操作", value: entry => entry.operation },
  { label: "失败原因", value: entry => entry.reason },
  { label: "关联账号", value: entry => entry.account_name ?? "—" },
];

function SeatLogList<T extends { id: string }>({ entries, columns, kind }: {
  entries: T[];
  columns: LogColumn<T>[];
  kind: "usage" | "errors";
}) {
  return <div className="seat-log-records" data-kind={kind}>
    <div className="seat-log-columns" aria-hidden="true">
      {columns.map(column => <span key={column.label}>{column.label}</span>)}
    </div>
    <ol>
      {entries.map(entry => <li key={entry.id}>
        <dl className="seat-log-record">
          {columns.map(column => <div key={column.label}><dt>{column.label}</dt><dd>{column.value(entry)}</dd></div>)}
        </dl>
      </li>)}
    </ol>
  </div>;
}

function useSeatLog<T>(fetchEntries: () => Promise<T[]>, active: boolean) {
  const [entries, setEntries] = useState<T[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const latest = useRef(0);

  const reload = useCallback(async () => {
    const request = ++latest.current;
    setLoading(true);
    try {
      const rows = await fetchEntries();
      if (latest.current === request) {
        setEntries(rows);
        setFailed(false);
      }
    } catch {
      if (latest.current === request) setFailed(true);
    } finally {
      if (latest.current === request) setLoading(false);
    }
  }, [fetchEntries]);

  useEffect(() => {
    if (active) void reload();
    return () => { latest.current += 1; };
  }, [active, reload]);

  return { entries, loading, failed, reload };
}

export function AdminSeatIntegrationPage() {
  const feedback = useOperationFeedback();
  const [settings, setSettings] = useState<SeatIntegrationSettings | null>(null);
  const [enabled, setEnabled] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [copying, setCopying] = useState(false);
  const [modeOpen, setModeOpen] = useState(false);
  const [confirmUpdate, setConfirmUpdate] = useState(false);
  const modeTrigger = useRef<HTMLButtonElement>(null);
  const modeSwitchId = useId();
  const updateTrigger = useRef<HTMLButtonElement>(null);
  const [error, setError] = useState("");
  const [logTab, setLogTab] = useState<SeatLogTab>("activity");
  const activity = useSeatLog(fetchSeatActivity, logTab === "activity");
  const usage = useSeatLog(fetchSeatUsage, logTab === "usage");
  const errors = useSeatLog(fetchSeatErrors, logTab === "errors");
  const logs = { activity, usage, errors };
  const activeLog = logs[logTab];
  const loadActivity = activity.reload;
  const sentryOrigin = new URL(apiPath("/"), window.location.origin).origin;

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const next = await fetchSeatIntegration();
      setSettings(next);
      setEnabled(next.enabled);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "读取 SeAT 设置失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  async function save() {
    if (!settings || saving) return;
    setSaving(true);
    setError("");
    try {
      const next = await updateSeatIntegration(enabled, settings.revision);
      setSettings(next);
      setEnabled(next.enabled);
      setModeOpen(false);
      feedback.success(next.enabled ? "已切换至 SeAT 版" : "已切换至独立版");
      void loadActivity();
    } catch (reason) {
      feedback.operationError(reason, "保存 SeAT 设置失败");
    } finally {
      setSaving(false);
    }
  }

  async function saveToken() {
    if (!settings || saving) return;
    setSaving(true);
    setError("");
    try {
      setSettings(await saveSeatServiceToken(settings.revision));
      setConfirmUpdate(false);
      feedback.success("令牌已更新");
      void loadActivity();
    } catch (reason) {
      feedback.operationError(reason, "保存服务令牌失败");
    } finally {
      setSaving(false);
    }
  }

  async function copyToken() {
    setCopying(true);
    setError("");
    try {
      const token = await fetchCurrentSeatServiceToken();
      void loadActivity();
      await copyToClipboard(token);
      feedback.success("令牌已复制");
    } catch (reason) {
      feedback.operationError(reason instanceof DOMException ? undefined : reason, "复制令牌失败");
    } finally {
      setCopying(false);
    }
  }

  async function copyAddress() {
    try {
      await copyToClipboard(sentryOrigin);
      feedback.success("Sentry 地址已复制");
    } catch {
      feedback.operationError(undefined, "复制地址失败");
    }
  }

  const busy = loading || saving || copying;
  const canSave = settings?.editable
    && (settings.enabled !== enabled || (!enabled && !settings.local_issuance))
    && (!enabled || settings.token_configured);

  return (
    <section className="content-page account-page ui-management-page seat-integration-page">
      <ManagementPageHeader
        title="SeAT 接入"
        loading={loading}
        extra={<Button disabled={busy} icon={<RefreshCw />} onClick={() => { void load(); void activeLog.reload(); }}>刷新状态</Button>}
      />
      <ManagementError error={error} />
      <div className="seat-overview">
        <header className="connection-identity" aria-label="接入状态">
          <span className="connection-symbol" aria-hidden="true"><Link2 size={20} /></span>
          <div className="connection-mode">
            <div className="seat-mode-current">
              <span>运行模式</span>
              <h2>{settings ? (settings.enabled ? "SeAT 版" : settings.local_issuance ? "独立版" : "启动配置")
                : (loading ? "加载中…" : "—")}</h2>
            </div>
            {settings && !settings.editable ? <Tag>只读</Tag> : <Button ref={modeTrigger}
              variant="outline" size="sm" aria-haspopup="dialog" disabled={busy || !settings}
              onClick={() => { setEnabled(settings?.enabled ?? false); setModeOpen(true); }}>
              切换模式
            </Button>}
          </div>
          <dl className="seat-auth-facts">
            <div><dt>服务鉴权</dt><dd><SeatAuthBadge settings={settings} /></dd></div>
            <div><dt>最近成功鉴权</dt><dd>{settings?.last_authenticated_at
              ? <SeatTime value={settings.last_authenticated_at} /> : settings?.enabled ? "尚无记录" : "—"}</dd></div>
          </dl>
        </header>
        <div className="seat-panels">
          <section className="connection-preferences" aria-labelledby="seat-config-title">
            <h2 id="seat-config-title" className="seat-panel-heading"><Settings2 aria-hidden="true" />接入配置</h2>
            <div className="sentry-settings-sheet">
              <Card className="ui-management-card" title="Sentry 地址">
                <Space wrap size={4}>
                  <Typography.Text code>{sentryOrigin}</Typography.Text>
                  <Button aria-label="复制地址" title="复制地址" variant="ghost" size="xs" icon={<IconCopy />}
                    onClick={() => void copyAddress()} />
                </Space>
              </Card>
              <Card
                className="ui-management-card"
                title="服务令牌"
                extra={settings && <Tag color={settings.token_copy_available ? "green" : settings.token_configured ? "orange" : "gray"}>
                  {settings.token_copy_available ? "已配置" : settings.token_configured ? "待恢复" : "未配置"}
                </Tag>}
              >
                <div className="connection-token-actions">
                  <Typography.Text code className="connection-token-value" aria-label={settings?.token_configured ? "已隐藏的服务令牌" : undefined}>
                    {settings?.token_configured ? "••••••••" : "—"}
                  </Typography.Text>
                  <Button variant="default" disabled={busy || !settings?.editable || !settings.token_copy_available}
                    loading={copying} onClick={() => void copyToken()}>
                    复制令牌
                  </Button>
                  <Button ref={updateTrigger} disabled={busy || !settings?.editable}
                    onClick={() => settings?.token_configured ? setConfirmUpdate(true) : void saveToken()}>
                    更新令牌
                  </Button>
                </div>
              </Card>
            </div>
          </section>
          <Tabs className="seat-activity seat-log-tabs" value={logTab} onValueChange={value => setLogTab(value as SeatLogTab)} role="region" aria-label="SeAT 日志">
            <header className="seat-activity-heading">
              <div className="seat-panel-heading">
                <History aria-hidden="true" />
                <TabsList aria-label="日志类型">
                  {Object.entries(logLabels).map(([value, label]) => <TabsTrigger key={value} value={value}>{label}</TabsTrigger>)}
                </TabsList>
              </div>
            </header>
            {activeLog.failed && <div className="seat-activity-feedback" role="alert">
              <span>加载失败</span>
              <Button size="sm" disabled={activeLog.loading} onClick={() => void activeLog.reload()}>重试</Button>
            </div>}
            <TabsContent className="seat-log-panel" value="activity" aria-busy={activity.loading}>
              {activity.entries?.length ? <ol className="seat-activity-list">
                {activity.entries.map(entry => {
                  const { icon: Icon, label } = activityKinds[entry.action] ?? { icon: Activity, label: "SeAT 操作" };
                  return <li key={entry.id}>
                    <span className="seat-event-icon"><Icon size={15} aria-hidden="true" /></span>
                    <span>{label}</span>
                    <SeatActivityPeople entry={entry} />
                    <SeatTime value={entry.created_at} />
                  </li>;
                })}
              </ol> : !activity.failed && <div className="seat-activity-feedback" role="status">
                {activity.loading ? "加载中…" : "暂无记录"}
              </div>}
            </TabsContent>
            <TabsContent className="seat-log-panel" value="usage" aria-busy={usage.loading}>
              {usage.entries?.length ? <SeatLogList entries={usage.entries} columns={usageColumns} kind="usage" />
                : !usage.failed && <div className="seat-activity-feedback" role="status">
                  {usage.loading ? "加载中…" : "暂无记录"}
                </div>}
            </TabsContent>
            <TabsContent className="seat-log-panel" value="errors" aria-busy={errors.loading}>
              {errors.entries?.length ? <SeatLogList entries={errors.entries} columns={errorColumns} kind="errors" />
                : !errors.failed && <div className="seat-activity-feedback" role="status">
                  {errors.loading ? "加载中…" : "暂无记录"}
                </div>}
            </TabsContent>
          </Tabs>
        </div>
      </div>
      {modeOpen && settings?.editable && <Modal title="切换运行模式" size="compact" busy={saving}
        returnFocusRef={modeTrigger} close={() => setModeOpen(false)}
        footer={<>
          <Button variant="outline" disabled={saving} onClick={() => setModeOpen(false)}>取消</Button>
          <Button variant="default" disabled={busy || !canSave} loading={saving} onClick={() => void save()}>
            保存模式
          </Button>
        </>}>
        <FieldControl orientation="horizontal">
          <FieldLabel htmlFor={modeSwitchId}>启用 SeAT</FieldLabel>
          <Switch id={modeSwitchId} checked={enabled} disabled={busy} onChange={setEnabled} />
        </FieldControl>
        <p className="text-muted-foreground">切换后将重新校验在线客户端的密钥。</p>
        {enabled && !settings.token_configured && <Typography.Text type="warning">请先更新令牌</Typography.Text>}
      </Modal>}
      {confirmUpdate && <ConfirmDialog title="更新服务令牌？" confirmLabel="更新令牌"
        description="更新后，SeAT 需要填入新令牌才能继续接入。"
        returnFocusRef={updateTrigger} busy={saving} onClose={() => setConfirmUpdate(false)} onConfirm={() => void saveToken()} />}
    </section>
  );
}
