import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, MessageCircle, Send } from "lucide-react";

import { ManagementError, ManagementPageHeader } from "@/components/ManagementPage";
import { useOperationFeedback } from "@/components/operationFeedback";
import { Button, Card, Descriptions, Empty, Field, FormDialog, Input, Space, Spin, Switch, Tag } from "@/components/ui";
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
      size="form" className="bot-platform-setup" onSubmit={() => void save()}>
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
    <Card
      className="ui-management-card bot-platform-card"
      title={<Space><Icon size={18} aria-hidden="true" /><span>{platform.title}</span></Space>}
      extra={platform.editable && (
        <Button aria-label={`配置${platform.title}`} aria-haspopup="dialog" onClick={() => setEditing(platform)}>配置</Button>
      )}
    >
      <Descriptions column={{ xs: 1, sm: 2, lg: 3 }} data={[
        { label: "启用状态", value: <Tag color={platform.enabled ? "blue" : "gray"}>{platform.enabled ? "已启用" : "未启用"}</Tag> },
        { label: "应用凭据", value: <Tag color={platform.credentials_configured ? "green" : "gray"}>{platform.credentials_configured ? "已配置" : "未配置"}</Tag> },
        { label: "机器人进程", value: <Tag color={platform.running ? "green" : platform.enabled ? "orange" : "gray"}>{platform.running ? "运行中" : "未运行"}</Tag> },
      ]} />
      <ManagementError error={platform.configuration_error ? "BOT 配置暂不可读取" : ""} />
      {platform.delivery_failed && <Tag color="orange">最近投递失败</Tag>}
      {editing && <BotSettingsDialog platform={editing} close={() => setEditing(null)} />}
    </Card>
  );
}

export function AdminBotIntegrationsPage() {
  const { data, isPending, isFetching, isError, refetch } = useQuery({
    queryKey,
    queryFn: ({ signal }) => apiRequest<BotIntegrations>(path, { signal }),
    retry: false,
  });

  return (
    <section className="admin-shell bot-integrations-page">
      <ManagementPageHeader title="BOT 接入" loading={isFetching} refreshLabel="刷新状态" onRefresh={() => void refetch()} />
      {isError ? <ManagementError error="读取 BOT 接入状态失败，请刷新重试。" /> :
        isPending ? <Spin tip="正在读取接入状态" /> :
        data.platforms.length === 0 ? <Empty description="暂无通知平台" /> :
        <div className="bot-platform-list">
          {data.platforms.map(platform => <BotPlatformCard key={platform.id} platform={platform} />)}
        </div>}
    </section>
  );
}
