import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Bot, MessageCircle } from "lucide-react";

import { ManagementError, ManagementPageHeader } from "@/components/ManagementPage";
import { Button, Card, Descriptions, Empty, Modal, Space, Spin, Tag } from "@/components/ui";
import { apiRequest } from "./api";
import "./bot-integrations.css";

interface BotPlatform {
  id: string;
  enabled: boolean;
  credentials_configured: boolean;
  running: boolean;
}

const platformsById = new Map([
  ["qq", {
    title: "QQ 机器人",
    icon: MessageCircle,
    settings: [
      ["启用 QQ", "EVE_SENTRY_SERVER_QQ_BOT_ENABLED=1"],
      ["App ID", "EVE_SENTRY_SERVER_QQ_BOT_APP_ID"],
      ["App Secret", "EVE_SENTRY_SERVER_QQ_BOT_APP_SECRET"],
      ["数据库", "EVE_SENTRY_SERVER_QQ_BOT_DATABASE_URL"],
      ["Redis", "EVE_SENTRY_SERVER_QQ_BOT_REDIS_URL"],
    ],
  }],
]);

function BotPlatformCard({ platform }: { platform: BotPlatform }) {
  const [showSetup, setShowSetup] = useState(false);
  const metadata = platformsById.get(platform.id);
  const title = metadata?.title ?? platform.id;
  const Icon = metadata?.icon ?? Bot;
  const closeSetup = () => setShowSetup(false);

  return (
    <Card
      className="ui-management-card bot-platform-card"
      title={<Space><Icon size={18} aria-hidden="true" /><span>{title}</span></Space>}
      extra={metadata && (
        <Button aria-label={`${title}接入方式`} aria-haspopup="dialog" onClick={() => setShowSetup(true)}>接入方式</Button>
      )}
    >
      <Descriptions column={{ xs: 1, sm: 2, lg: 3 }} data={[
        { label: "启用状态", value: <Tag color={platform.enabled ? "blue" : "gray"}>{platform.enabled ? "已启用" : "未启用"}</Tag> },
        { label: "应用凭据", value: <Tag color={platform.credentials_configured ? "green" : "gray"}>{platform.credentials_configured ? "已配置" : "未配置"}</Tag> },
        { label: "机器人进程", value: <Tag color={platform.running ? "green" : platform.enabled ? "orange" : "gray"}>{platform.running ? "运行中" : "未运行"}</Tag> },
      ]} />
      {showSetup && metadata && (
        <Modal title={`${title}接入方式`} close={closeSetup} className="bot-platform-setup">
          <p>在 Sentry 服务端的环境配置中填写以下变量，保存后重启服务。</p>
          <dl>
            {metadata.settings.map(([label, variable]) => (
              <div key={variable}><dt>{label}</dt><dd><code>{variable}</code></dd></div>
            ))}
          </dl>
        </Modal>
      )}
    </Card>
  );
}

export function AdminBotIntegrationsPage() {
  const { data, isPending, isFetching, isError, refetch } = useQuery({
    queryKey: ["admin", "bot-integrations"],
    queryFn: ({ signal }) => apiRequest<{ platforms: BotPlatform[] }>("/api/v1/admin/bot-integrations", { signal }),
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
