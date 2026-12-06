import { useCallback, useEffect, useState } from "react";
import { Button, Field, FormDialog, Input, Select, Tag } from "@/components/ui";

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

  async function runCheck(save: boolean) {
    if (!settings || busy) return;
    setBusy(true);
    setSaveFailed(false);
    try {
      if (save) {
        const result = await apiRequest<{ settings: GatewaySettings }>(SETTINGS_PATH, {
          method: "POST",
          body: JSON.stringify({ url, revision: settings.revision, ...(token.trim() && { token: token.trim() }) }),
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

  const canSave = Boolean(url && (token.trim().length >= 32 ||
    (!token.trim() && url === settings?.url && settings.token_configured)));

  return (
    <div className="esi-settings" role="group" aria-label="网关设置" aria-busy={loading}>
      <ManagementError error={editing ? "" : error} />
      {settings ? <>
        <dl className="esi-settings-facts">
          <div><dt>网关地址</dt><dd>{settings.url || "未配置"}</dd></div>
          <div>
            <dt>服务令牌</dt>
            <dd><Tag color={settings.token_configured ? "green" : "gray"}>
              {settings.token_configured ? "已配置" : "未配置"}
            </Tag></dd>
          </div>
        </dl>
        {settings.editable && <div className="esi-settings-actions">
          <Button disabled={busy || loading} aria-haspopup="dialog" onClick={() => {
            setUrl(settings.url);
            setEditing(true);
            setError("");
          }}>编辑设置</Button>
          <Button loading={busy} disabled={loading || !settings.url || !settings.token_configured}
            onClick={() => void runCheck(false)}>测试连接</Button>
        </div>}
      </> : loading ? <span role="status">加载中…</span>
        : error && <Button onClick={() => void load()}>重新读取</Button>}
      {editing && settings ? (
        <FormDialog
          title="ESI 网关设置"
          close={() => { setEditing(false); setToken(""); setSaveFailed(false); }}
          className="management-dialog-form"
          busy={busy || loading}
          disabled={!canSave}
          submitLabel="测试并保存"
          onSubmit={() => void runCheck(true)}
          extraActions={saveFailed || error ? <Button type="button" disabled={busy || loading} onClick={() => void load()}>重新读取</Button> : null}
        >
          <div className="ui-form-item">
            <span className="ui-form-label-item">网关地址</span>
            <Select label="网关地址" placeholder="选择网关地址" value={url}
              options={settings.allowed_urls.map((address) => ({ value: address, label: address }))} onValueChange={setUrl} disabled={busy || loading} />
          </div>
          <Field label="服务令牌">
            <Input.Password autoComplete="new-password" maxLength={512} value={token} onChange={setToken} disabled={busy || loading} />
          </Field>
          <ManagementError error={error} />
        </FormDialog>
      ) : null}
    </div>
  );
}
