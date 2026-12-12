import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, Bot, CircleAlert, MessageCircle, Send, Settings2 } from "lucide-react";

import { ManagementError, ManagementPageHeader } from "@/components/ManagementPage";
import { useOperationFeedback } from "@/components/operationFeedback";
import { Button, Empty, Field, FormDialog, Input, Spin, Switch, Tag } from "@/components/ui";
import { ApiError, apiRequest } from "./api";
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

function BotPlatformCard({ platform }: { platform: BotPlatform }) {
  const [editing, setEditing] = useState<BotPlatform | null>(null);
  const Icon = platform.id === "qq" ? MessageCircle : platform.id === "feishu" ? Send : Bot;

  return (
    <li className="bot-platform-row">
      <span className="bot-platform-icon" aria-hidden="true"><Icon /></span>
      <div className="bot-platform-identity">
        <div className="bot-platform-title">
          <h3>{platform.title}</h3>
          <Tag color={platform.running ? "green" : platform.enabled ? "orange" : "gray"}>
            {platform.running ? "运行中" : "未运行"}
          </Tag>
        </div>
        <div className="bot-platform-details">
          {platform.configuration_error ? "配置状态未知" : <>
            <span>{platform.enabled ? "已启用" : "未启用"}</span>
            <span>凭据{platform.credentials_configured ? "已配置" : "未配置"}</span>
          </>}
        </div>
      </div>
      {platform.editable
        ? <Button size="sm" icon={<Settings2 />} aria-label={`配置${platform.title}`}
            aria-haspopup="dialog" onClick={() => setEditing(platform)}>配置</Button>
        : <Tag>只读</Tag>}
      <div className="bot-platform-body">
        <section aria-label="发送统计">
          <h4>发送统计</h4>
          {platform.delivery_stats ? (
            <dl className="bot-delivery-counts workspace-stat-values">
              <div><dt>成功</dt><dd>{platform.delivery_stats.success.toLocaleString("zh-CN")}</dd></div>
              <div><dt>失败</dt><dd className={platform.delivery_stats.failed > 0 ? "bot-count-failed" : undefined}>
                {platform.delivery_stats.failed.toLocaleString("zh-CN")}
              </dd></div>
            </dl>
          ) : <p className="bot-stats-empty">暂无统计</p>}
        </section>
        {platform.fields.length > 0 && !platform.configuration_error && (
          <section aria-label="配置明细">
            <h4>配置明细</h4>
            <dl className="bot-config-facts">
              {platform.fields.map(field => (
                <div key={field.key}>
                  <dt>{field.label}</dt>
                  <dd>{field.configured ? (!field.secret && field.value) || "已配置" : "未配置"}</dd>
                </div>
              ))}
            </dl>
          </section>
        )}
      </div>
      {editing && <BotSettingsDialog platform={editing} close={() => setEditing(null)} />}
    </li>
  );
}

function platformIssues(platform: BotPlatform) {
  const reasons: string[] = [];
  if (platform.configuration_error) reasons.push("配置读取失败");
  if (platform.delivery_failed) reasons.push("最近投递失败");
  if (!platform.configuration_error && platform.enabled && !platform.running) reasons.push("已启用，进程未运行");
  return reasons;
}

export function AdminBotIntegrationsPage() {
  const { data, isPending, isFetching, isError, refetch } = useQuery({
    queryKey,
    queryFn: ({ signal }) => apiRequest<BotIntegrations>(path, { signal }),
    retry: false,
  });

  const platforms = data?.platforms;
  const issues = (platforms ?? []).flatMap(platform => {
    const reasons = platformIssues(platform);
    return reasons.length ? [{ platform, reasons }] : [];
  });

  return (
    <section className="content-page account-page ui-management-page bot-integrations-page">
      <ManagementPageHeader title="BOT 接入" loading={isFetching} refreshLabel="刷新状态" onRefresh={() => void refetch()} />
      {isError && <ManagementError error={platforms ? "刷新失败，当前显示上次读取的状态。" : "读取 BOT 接入状态失败，请刷新重试。"} />}
      <div className="bot-panels">
        <section className="workspace-panel bot-panel bot-overview" aria-label="接入概况">
          <div className="bot-overview-primary">
            <span className="bot-overview-icon" aria-hidden="true"><Bot /></span>
            <div><h2>运行中</h2><strong>{platforms ? platforms.filter(platform => platform.running).length : "—"}</strong></div>
          </div>
          <dl className="bot-overview-facts">
            <div><dt>通知平台</dt><dd>{platforms?.length ?? "—"}</dd></div>
            <div><dt>异常平台</dt><dd>{platforms ? issues.length : "—"}</dd></div>
          </dl>
        </section>
        <section className="workspace-panel bot-panel bot-issues" aria-labelledby="bot-issues-title">
          <h2 className="workspace-panel-heading bot-panel-heading" id="bot-issues-title"><Activity aria-hidden="true" />当前异常</h2>
          {issues.length > 0 ? <ul className="bot-issue-list">{issues.map(({ platform, reasons }) => (
            <li key={platform.id}>
              <CircleAlert aria-hidden="true" />
              <strong>{platform.title}</strong>
              <span>{reasons.join("、")}</span>
            </li>
          ))}</ul> : <Empty description={isPending ? "正在读取状态" : platforms ? "暂无异常" : "暂无状态数据"} />}
        </section>
        <section className="workspace-panel bot-panel bot-platforms" aria-labelledby="bot-platforms-title">
          <h2 className="workspace-panel-heading bot-panel-heading" id="bot-platforms-title"><Settings2 aria-hidden="true" />平台配置</h2>
          {isPending ? <Spin tip="正在读取接入状态" /> : platforms?.length
            ? <ul className="bot-platform-list">{platforms.map(platform => <BotPlatformCard key={platform.id} platform={platform} />)}</ul>
            : <Empty description={platforms ? "暂无通知平台" : "暂无平台数据"} />}
        </section>
      </div>
    </section>
  );
}
