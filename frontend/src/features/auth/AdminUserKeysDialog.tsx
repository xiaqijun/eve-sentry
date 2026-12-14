import { useEffect, useRef, useState, type RefObject } from "react";
import { Button, Field, Input, Modal } from "@/components/ui";
import { KeyStatusTag } from "@/components/ManagementPage";
import { useOperationFeedback } from "@/components/operationFeedback";
import { copyToClipboard } from "@/lib/clipboard";
import { Copy, KeyRound } from "lucide-react";

import { createAdminDeviceKey, fetchSeatIntegration } from "./api";
import type { AdminUser, ApiKeyRecord } from "./types";
import { useManagementDialogAction } from "./useManagementDialogAction";

function KeyIdentity({ record, context }: { record: ApiKeyRecord; context: string }) {
  return <div className="admin-key-identity">
    <span className="admin-key-icon" aria-hidden="true"><KeyRound size={16} /></span>
    <div className="admin-key-name">
      <strong>{record.name}</strong>
      <small>{context}<span aria-hidden="true"> · </span><code>{record.key_prefix}…</code></small>
    </div>
  </div>;
}

export function AdminUserKeysDialog({ user, close, reload, returnFocusRef }: {
  user: AdminUser;
  close: () => void;
  reload: () => Promise<void>;
  returnFocusRef: RefObject<HTMLButtonElement | null>;
}) {
  const dialog = useManagementDialogAction();
  const feedback = useOperationFeedback();
  const [issuance, setIssuance] = useState<"loading" | "enabled" | "disabled" | "unavailable">("loading");
  const [replacement, setReplacement] = useState<{ previous: ApiKeyRecord; secret?: string }>();
  const restoreKey = useRef<string | null>(null);
  const visibleKeys = user.keys.filter((key) => key.status === "active" && (key.key_type === "local_client" || key.key_type === "seat"));
  const hasLocalKeys = visibleKeys.some((key) => key.key_type === "local_client");
  const localIssuance = issuance === "enabled";

  useEffect(() => {
    if (!hasLocalKeys) return;
    let current = true;
    void fetchSeatIntegration().then(({ local_issuance }) => {
      if (current) setIssuance(local_issuance ? "enabled" : "disabled");
    }).catch(() => {
      if (current) setIssuance("unavailable");
    });
    return () => { current = false; };
  }, [hasLocalKeys]);

  const issueReplacement = async () => {
    if (!localIssuance || !replacement || replacement.secret) return;
    if (!await dialog.submit(async () => {
      const result = await createAdminDeviceKey(user.user_id, replacement.previous.name, replacement.previous.key_id);
      setReplacement({ ...replacement, secret: result.secret });
    }, "签发新密钥失败")) return;
    await reload();
  };

  const copyReplacement = async (secret: string) => {
    try {
      await copyToClipboard(secret);
      feedback.success("密钥已复制");
    } catch (reason) {
      feedback.operationError(reason, "复制密钥失败");
    }
  };

  const error = dialog.error ? <p role="alert" className="ui-dialog-error">{dialog.error}</p> : null;

  if (replacement) {
    const { previous, secret } = replacement;
    const back = () => {
      restoreKey.current = previous.key_id;
      dialog.setError("");
      setReplacement(undefined);
    };
    return <Modal title="更新密钥" size="compact" layout="record" className="admin-key-dialog" busy={dialog.busy} close={back}
      returnFocusRef={returnFocusRef} footer={<>
        <Button type="button" variant="secondary" data-dialog-action="secondary" autoFocus onClick={back} disabled={dialog.busy}>返回</Button>
        {!secret && <Button type="button" variant="destructive" data-dialog-action="destructive" disabled={dialog.busy} onClick={() => void issueReplacement()}>更新密钥</Button>}
      </>}>
      <div className="admin-key-replacement">
        <div className="admin-key-target"><KeyIdentity record={previous} context={user.username} /></div>
        {secret ? <>
          <div className="admin-key-secret">
            <Field label="新密钥"><Input.Password value={secret} readOnly /></Field>
            <Button type="button" variant="secondary" size="sm" data-dialog-action="secondary" icon={<Copy size={14} aria-hidden="true" />} aria-label="复制新密钥" onClick={() => void copyReplacement(secret)}>复制</Button>
          </div>
          <p className="admin-key-hint" role="status">旧密钥已失效，请将新密钥填入客户端。</p>
        </> : <p className="admin-key-hint">更新后旧密钥立即失效。</p>}
        {error}
      </div>
    </Modal>;
  }

  const issuanceStatus = user.status !== "active" ? "账号已禁用" : {
    loading: "正在检查签发设置",
    enabled: "",
    disabled: "独立版签发已关闭",
    unavailable: "签发设置暂不可用",
  }[issuance];

  return <Modal title={`更新密钥 · ${user.username}`} layout="record" className="admin-key-dialog" close={close} busy={dialog.busy} returnFocusRef={returnFocusRef}>
    <div className="admin-key-list">
      {visibleKeys.length > 0 ? <div className="admin-key-items">{visibleKeys.map((key) => (
        <div key={key.key_id} className="admin-key-row">
          <KeyIdentity record={key} context={key.key_type === "seat" ? "SeAT" : "独立版"} />
          <div className="admin-key-actions">
            <KeyStatusTag status={key.status} />
            {key.key_type === "seat" ? <small>在 SeAT「预警平台」更新</small> : issuanceStatus ? (
              <small>{issuanceStatus}</small>
            ) : (
              <Button type="button" aria-label={`更新 ${key.name}`} variant="secondary" size="sm" data-dialog-action="secondary" disabled={dialog.busy}
                ref={node => {
                  if (node && restoreKey.current === key.key_id) {
                    restoreKey.current = null;
                    node.focus();
                  }
                }}
                onClick={() => { dialog.setError(""); setReplacement({ previous: key }); }}>更新</Button>
            )}
          </div>
        </div>
      ))}</div> : <p className="admin-key-hint">暂无密钥</p>}
      {error}
    </div>
  </Modal>;
}
