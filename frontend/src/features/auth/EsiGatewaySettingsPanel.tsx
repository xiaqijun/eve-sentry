import { useCallback, useEffect, useId, useRef, useState } from "react";
import { Cable, KeyRound, Pencil } from "lucide-react";
import { Button, Field, Input, Select, Tag } from "@/components/ui";

import { ManagementError } from "../../components/ManagementPage";
import { useOperationFeedback } from "../../components/operationFeedback";
import { apiRequest } from "./api";

const SETTINGS_PATH = "/api/v1/admin/esi-gateway/settings";

interface GatewaySettings {
  url: string;
  token_configured: boolean;
  revision: string;
  allowed_urls: string[];
  editable: boolean;
}

export function EsiGatewaySettingsPanel({ onSaved }: { onSaved: () => void }) {
  const feedback = useOperationFeedback();
  const [settings, setSettings] = useState<GatewaySettings | null>(null);
  const [editing, setEditing] = useState(false);
  const [url, setUrl] = useState("");
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [saveFailed, setSaveFailed] = useState(false);
  const formRef = useRef<HTMLFormElement>(null);
  const editButtonRef = useRef<HTMLButtonElement>(null);
  const wasEditing = useRef(false);
  const tokenErrorId = useId();

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    setSaveFailed(false);
    try {
      const result = await apiRequest<{ settings: GatewaySettings }>(SETTINGS_PATH);
      setSettings(result.settings);
      setEditing(false);
      setToken("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "读取网关设置失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  useEffect(() => {
    if (editing) formRef.current?.querySelector<HTMLButtonElement>('[role="combobox"]')?.focus();
    else if (wasEditing.current) editButtonRef.current?.focus();
    wasEditing.current = editing;
  }, [editing]);

  const keepToken = settings?.token_configured && url === settings.url;
  const submittedToken = token.trim();
  const invalidToken = Boolean(submittedToken) && !/^[!-~]{32,512}$/.test(submittedToken);
  const canSave = Boolean(url && !invalidToken && (submittedToken || keepToken));

  async function runCheck(save: boolean) {
    if (!settings?.editable || busy || loading || (save && !canSave)) return;
    setBusy(true);
    setSaveFailed(false);
    try {
      if (save) {
        const result = await apiRequest<{ settings: GatewaySettings }>(SETTINGS_PATH, {
          method: "POST",
          body: JSON.stringify({ url, revision: settings.revision, ...(submittedToken && { token: submittedToken }) }),
        });
        setSettings(result.settings);
        setEditing(false);
        setToken("");
        feedback.success("网关设置已保存");
        onSaved();
      } else {
        await apiRequest("/api/v1/admin/esi-gateway/test", { method: "POST" });
        feedback.success("连接与鉴权通过");
      }
    } catch (reason) {
      setSaveFailed(save);
      feedback.operationError(reason, save ? "保存网关设置失败" : "验证网关连接失败");
    } finally {
      setBusy(false);
    }
  }

  function cancelEdit() {
    setEditing(false);
    setToken("");
    setSaveFailed(false);
  }

  return (
    <div className="esi-settings" role="group" aria-label="网关设置" aria-busy={loading}>
      <ManagementError error={error} />
      {settings && !editing && <div className="esi-settings-current">
        <div className="esi-settings-endpoint">
          <div className="esi-settings-caption">
            <span className="sr-only">网关地址</span>
            <Tag color={settings.token_configured ? "green" : "gray"}>
              <span className="esi-key" title={settings.token_configured ? "令牌已配置" : "令牌未配置"}>
                <KeyRound size={14} aria-hidden="true" />
                <span className={settings.token_configured ? "sr-only" : undefined}>
                  {settings.token_configured ? "令牌已配置" : "令牌未配置"}
                </span>
              </span>
            </Tag>
          </div>
          <code title={settings.url}>{settings.url || "未配置"}</code>
        </div>
        {settings.editable && <>
          <Button variant="outline" title="测试连接" aria-label="测试连接" icon={<Cable />} loading={busy}
            disabled={loading || !settings.url || !settings.token_configured}
            onClick={() => void runCheck(false)}><span className="esi-action-label">测试连接</span></Button>
          <Button ref={editButtonRef} variant="ghost" title="编辑设置" aria-label="编辑设置" icon={<Pencil />} disabled={busy || loading} onClick={() => {
            setUrl(settings.url);
            setEditing(true);
            setError("");
          }}><span className="esi-action-label">编辑设置</span></Button>
        </>}
      </div>}
      {!settings && (loading ? <span role="status">加载中…</span>
        : error && <Button onClick={() => void load()}>重新读取</Button>)}
      {editing && settings && (
        <form ref={formRef} className="esi-settings-form" aria-label="ESI 网关设置"
          onSubmit={event => { event.preventDefault(); void runCheck(true); }}
          onKeyDown={event => {
            if (event.key === "Escape" && !event.defaultPrevented && !busy && !loading &&
                !(event.target as HTMLElement).closest('[role="listbox"], [data-state="open"]')) cancelEdit();
          }}>
          <div className="ui-form-item">
            <span className="ui-form-label-item">网关地址</span>
            <Select label="网关地址" placeholder="选择网关地址" value={url}
              options={settings.allowed_urls.map((address) => ({ value: address, label: address }))} onValueChange={setUrl} disabled={busy || loading} />
          </div>
          <Field label="服务令牌">
            <Input.Password autoComplete="new-password" maxLength={512} value={token} onChange={setToken}
              placeholder={keepToken ? "留空沿用当前令牌" : "输入网关服务令牌"} disabled={busy || loading}
              aria-required={!keepToken} aria-invalid={invalidToken || undefined}
              aria-describedby={invalidToken ? tokenErrorId : undefined} />
          </Field>
          <div className="esi-settings-actions">
            {(saveFailed || error) && <Button variant="outline" disabled={busy || loading} onClick={() => void load()}>重新读取</Button>}
            <Button variant="ghost" disabled={busy || loading} onClick={cancelEdit}>取消</Button>
            <Button type="submit" variant="default" loading={busy} disabled={loading || !canSave}>测试并保存</Button>
          </div>
          {invalidToken && <span id={tokenErrorId} className="esi-token-error">令牌须为 32–512 个可见 ASCII 字符</span>}
        </form>
      )}
    </div>
  );
}
