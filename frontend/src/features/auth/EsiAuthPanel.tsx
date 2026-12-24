import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Button, Descriptions, Drawer, Tag } from "@/components/ui";
import { AppWindow, Clock3, Info, KeyRound, Link2, RefreshCw, ShieldCheck, UserRound, UsersRound } from "lucide-react";
import { useOperationFeedback } from "../../components/operationFeedback";
import { fetchEsiLoginStatus, fetchEsiStatus, startEsiLogin } from "./api";
import type { EsiAuthStatus, EsiLoginSnapshot } from "./types";

function configurationState(value?: boolean | string): string {
  if (value == null) return "—";
  return value ? "已配置" : "未配置";
}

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
  const [infoOpen, setInfoOpen] = useState(false);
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

  const pending = login?.status === "pending";
  const state = error ? "读取失败" : loading ? "加载中" : pending ? "等待授权"
    : status?.expired ? "令牌过期" : authenticated ? "已连接" : "未连接";
  const config = status?.config;
  const callback = config?.redirect_uri?.trim();
  const renewal = status?.refreshable == null ? "—" : status.refreshable ? "可续期" : "不可续期";
  const facts = authenticated ? [
    { icon: UserRound, label: "角色 ID", value: status?.character_id ?? "—" },
    { icon: Clock3, label: "令牌到期", value: formatExpiry(status?.expires_at) },
    { icon: RefreshCw, label: "令牌续期", value: renewal },
  ] : [
    { icon: AppWindow, label: "应用 ID", value: configurationState(config?.client_id_configured) },
    { icon: Link2, label: "回调地址", value: configurationState(callback) },
  ];

  return (
    <section id="gateway-connection" className="esi-service" aria-label="ESI 授权">
      <div className="esi-service-body">
        <h2>
          <ShieldCheck aria-hidden="true" />ESI 授权
          <Tag color={authenticated && !error && !pending && !status?.expired ? "green" : "orange"}>{state}</Tag>
          <button type="button" className="esi-tool" title="授权详情" aria-label="授权详情"
            aria-haspopup="dialog" onClick={() => setInfoOpen(true)}><Info aria-hidden="true" /></button>
        </h2>
        {error ? <Alert type="error" content={error} /> : status && (
          <dl className="esi-auth-facts" data-connected={authenticated}>
            {facts.map(({ icon: Icon, label, value }) => (
              <div key={label}>
                <dt><Icon aria-hidden="true" /><span>{label}</span></dt>
                <dd>{value}</dd>
              </div>
            ))}
            <div className="esi-auth-purpose">
              <dt><UsersRound aria-hidden="true" /><span>授权用途</span></dt>
              <dd>组织声望</dd>
            </div>
          </dl>
        )}
      </div>
      <Button variant="outline" icon={<KeyRound />} loading={starting} disabled={disabled}
        onClick={() => void beginLogin()}>{authenticated ? "重新授权" : "连接 EVE"}</Button>
      <Drawer title="授权详情" open={infoOpen} onClose={() => setInfoOpen(false)} className="esi-drawer">
        <Descriptions column={1} data={[
          { label: "用途", value: "读取组织联系人声望" },
          { label: "令牌存储", value: status?.config?.token_storage || "服务端配置" },
          { label: "回调地址", value: callback || configurationState(callback) },
          ...(authenticated ? [{ label: "令牌续期", value: renewal }] : []),
        ]} />
        {status?.expired && <Alert type="warning" content={status.refreshable === false
          ? "令牌已过期，请重新授权。" : "访问令牌已过期。"} />}
        {config?.client_id_configured === false && <Alert type="warning" content="请在服务端配置 EVE OAuth2 Client ID。" />}
      </Drawer>
    </section>
  );
}
