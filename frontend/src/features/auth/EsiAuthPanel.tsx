import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Button, Card, Descriptions, Space, Tag, Typography } from "@/components/ui";
import { ShieldCheck } from "lucide-react";
import { useOperationFeedback } from "../../components/operationFeedback";
import { fetchEsiLoginStatus, fetchEsiStatus, startEsiLogin } from "./api";
import type { EsiAuthStatus, EsiLoginSnapshot } from "./types";

function formatExpiry(value?: number): string {
  if (!value) return "未知";
  const date = new Date(value * 1000);
  return Number.isNaN(date.getTime()) ? "未知" : date.toLocaleString("zh-CN", { hour12: false });
}

export function EsiAuthPanel() {
  const feedback = useOperationFeedback();
  const [status, setStatus] = useState<EsiAuthStatus | null>(null);
  const [login, setLogin] = useState<EsiLoginSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");
  const mounted = useRef(true);

  const load = useCallback(async () => {
    try {
      const next = await fetchEsiStatus();
      if (mounted.current) { setStatus(next); setError(""); }
    } catch (reason) {
      if (mounted.current) setError(reason instanceof Error ? reason.message : "ESI 授权状态读取失败");
    } finally {
      if (mounted.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    void load();
    return () => { mounted.current = false; };
  }, [load]);

  useEffect(() => {
    if (login?.status !== "pending") return undefined;
    const timer = window.setInterval(async () => {
      try {
        const next = await fetchEsiLoginStatus();
        if (!mounted.current) return;
        setLogin(next);
        if (next.status === "authenticated") await load();
      } catch (reason) {
        if (mounted.current) setError(reason instanceof Error ? reason.message : "ESI 登录状态读取失败");
      }
    }, 3000);
    return () => window.clearInterval(timer);
  }, [login?.status, load]);

  const beginLogin = async () => {
    setStarting(true);
    setError("");
    try {
      const next = await startEsiLogin();
      if (!mounted.current) return;
      setLogin(next);
      if (next.authorization_url) window.open(next.authorization_url, "_blank", "noopener,noreferrer");
    } catch (reason) {
      if (mounted.current) feedback.operationError(reason, "无法启动 ESI 登录");
    } finally {
      if (mounted.current) setStarting(false);
    }
  };

  const authenticated = !!status?.authenticated;
  const disabled = loading || starting || !status?.config?.client_id_configured;

  return (
    <Card className="ui-management-card" title={<Space><ShieldCheck aria-hidden="true" size={17} /><span>EVE ESI 授权（组织声望）</span></Space>}
      extra={<Tag color={authenticated ? "green" : "orange"}>{authenticated ? "已连接" : login?.status === "pending" ? "等待 EVE 授权" : "未连接"}</Tag>}>
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        {error ? <Alert type="error" content={error} /> : null}
        {status && !status.config?.client_id_configured ? (
          <Alert type="warning" content="服务端尚未配置 EVE OAuth2 Client ID；配置后才能读取组织联系人声望。" />
        ) : null}
        {status?.expired ? <Tag color="orange">访问令牌已过期，将使用刷新令牌续期</Tag> : null}
        <Descriptions size="small" column={{ xs: 1, sm: 2 }} data={[
          { label: "组织声望读取", value: authenticated ? "服务端已启用" : "等待授权" },
          { label: "角色 ID", value: authenticated && status?.character_id ? status.character_id : "—" },
          { label: "令牌到期", value: formatExpiry(status?.expires_at) },
        ]} />
        <Button variant="default" loading={starting} disabled={disabled} onClick={() => void beginLogin()}>
          {authenticated ? "重新授权 EVE 账号" : "连接 EVE 账号"}
        </Button>
        <details className="gateway-fold">
          <summary>授权详情</summary>
          <Descriptions column={1} data={[
            { label: "令牌存储", value: status?.config?.token_storage || "服务端配置" },
            { label: "回调地址", value: status?.config?.redirect_uri || "未配置" },
          ]} />
          <Typography.Paragraph type="secondary">授权仅用于服务端读取联系人关系。令牌保存在服务端。</Typography.Paragraph>
        </details>
      </Space>
    </Card>
  );
}
