import { useEffect, useState, type RefObject } from "react";
import { Button, ConfirmDialog, Field, Input, Modal } from "@/components/ui";
import { KeyStatusTag } from "@/components/ManagementPage";
import { useOperationFeedback } from "@/components/operationFeedback";
import { copyToClipboard } from "@/lib/clipboard";

import { createAdminDeviceKey, deleteKey, enableKey, fetchSeatIntegration, revokeKey } from "./api";
import type { AdminUser, ApiKeyRecord } from "./types";
import { useManagementDialogAction } from "./useManagementDialogAction";

const KEY_SOURCES: Record<ApiKeyRecord["key_type"], string> = {
  local_client: "独立版",
  seat: "SeAT",
  service_readonly: "只读服务",
  desktop: "历史客户端",
};

export function AdminUserKeysDialog({ user, updateOnly, close, reload, returnFocusRef, onIssued }: {
  user: AdminUser;
  updateOnly: boolean;
  close: () => void;
  reload: () => Promise<void>;
  returnFocusRef: RefObject<HTMLButtonElement | null>;
  onIssued: (keyId: string, secret: string) => void;
}) {
  const dialog = useManagementDialogAction();
  const feedback = useOperationFeedback();
  const [issuance, setIssuance] = useState<"loading" | "enabled" | "disabled" | "unavailable">("loading");
  const [replacement, setReplacement] = useState<{ previous: ApiKeyRecord; secret?: string; revoked?: boolean }>();
  const [confirmation, setConfirmation] = useState<{ action: "revoke" | "delete"; key: ApiKeyRecord }>();
  const hasLocalKeys = user.keys.some((key) => key.key_type === "local_client");
  const localIssuance = issuance === "enabled";
  const visibleKeys = updateOnly ? user.keys.filter((key) => key.status === "active" && (key.key_type === "local_client" || key.key_type === "seat")) : user.keys;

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
      const result = await createAdminDeviceKey(user.user_id, replacement.previous.name);
      setReplacement({ ...replacement, secret: result.secret });
      onIssued(result.key_id, result.secret);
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

  const finishReplacement = async () => {
    if (!replacement?.secret) return;
    if (!await dialog.submit(() => revokeKey(replacement.previous.key_id), "吊销旧密钥失败")) return;
    setReplacement({ ...replacement, revoked: true });
    feedback.success("旧密钥已吊销");
    await reload();
  };

  const confirmKeyAction = async () => {
    if (!confirmation) return;
    const { action, key } = confirmation;
    const label = action === "revoke" ? "吊销" : "删除";
    if (!await dialog.submit(() => action === "revoke" ? revokeKey(key.key_id) : deleteKey(key.key_id), `${label}密钥失败`)) return;
    setConfirmation(undefined);
    feedback.success(`密钥已${label}`);
    await reload();
  };

  const restoreKey = async (keyId: string) => {
    if (!await dialog.submit(() => enableKey(keyId), "重新启用密钥失败")) return;
    feedback.success("密钥已重新启用");
    await reload();
  };

  const error = dialog.error ? <p role="alert" className="ui-dialog-error">{dialog.error}</p> : null;

  if (confirmation) {
    const revoke = confirmation.action === "revoke";
    return <ConfirmDialog title={revoke ? "吊销密钥" : "永久删除密钥"}
      description={revoke ? `使用「${confirmation.key.name}」的设备将失去访问权限。` : `确定永久删除密钥「${confirmation.key.name}」？`}
      confirmLabel={revoke ? "吊销" : "删除"} busy={dialog.busy} error={dialog.error}
      onConfirm={() => void confirmKeyAction()} onClose={() => { dialog.setError(""); setConfirmation(undefined); }} />;
  }

  if (replacement) {
    const { previous, secret } = replacement;
    const oldKeyActive = !replacement.revoked && user.keys.some((key) => key.key_id === previous.key_id && key.status === "active");
    const back = () => { dialog.setError(""); setReplacement(undefined); };
    return <Modal title="更新密钥" size="compact" className="admin-key-dialog" busy={dialog.busy} close={back}
      returnFocusRef={returnFocusRef} footer={<>
        <Button variant="outline" onClick={back} disabled={dialog.busy}>返回</Button>
        {secret ? (
          oldKeyActive ? <Button variant="destructive" disabled={dialog.busy} onClick={() => void finishReplacement()}>吊销旧密钥</Button> : null
        ) : <Button disabled={dialog.busy} onClick={() => void issueReplacement()}>签发新密钥</Button>}
      </>}>
      <div className="admin-key-replacement">
        <p>{user.username} · {previous.name} · {previous.key_prefix}…</p>
        {secret ? <>
          <Field label="新密钥"><Input.Password value={secret} readOnly /></Field>
          <Button variant="outline" onClick={() => void copyReplacement(secret)}>复制新密钥</Button>
          <p>{oldKeyActive ? "设备换用新密钥后，再吊销旧密钥。" : "旧密钥已吊销。"}</p>
        </> : <p>先签发并复制新密钥。新密钥仅在本次弹窗中显示。</p>}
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

  return <Modal title={`${updateOnly ? "更新密钥" : "客户端密钥"} · ${user.username}`} className="admin-key-dialog" close={close} busy={dialog.busy} returnFocusRef={returnFocusRef}>
    <div className="admin-key-list">
      {visibleKeys.map((key) => (
        <div key={key.key_id} className="admin-key-row">
          <div className="admin-key-name">
            <strong>{key.name}</strong>
            <small>{KEY_SOURCES[key.key_type]} · {key.key_prefix}…</small>
          </div>
          <div className="admin-key-actions">
            <KeyStatusTag status={key.status} />
            {key.key_type === "seat" ? <small>在 SeAT「预警平台」更新</small> : (
              key.status === "active" ? <>
                {key.key_type === "local_client" && localIssuance && user.status === "active" ?
                  <Button aria-label={`更新 ${key.name}`} variant="outline" size="xs" disabled={dialog.busy} onClick={() => { dialog.setError(""); setReplacement({ previous: key }); }}>更新</Button> : null}
                {updateOnly ? issuanceStatus && <small>{issuanceStatus}</small> :
                  <Button aria-label={`吊销 ${key.name}`} variant="ghost" size="xs" disabled={dialog.busy} onClick={() => { dialog.setError(""); setConfirmation({ action: "revoke", key }); }}>吊销</Button>}
              </> : <>
                {["revoked by user", "revoked by administrator"].includes(key.revoked_reason || "") ?
                  <Button aria-label={`重新启用 ${key.name}`} variant="ghost" size="xs" disabled={dialog.busy} onClick={() => void restoreKey(key.key_id)}>重新启用</Button> : null}
                <Button aria-label={`删除 ${key.name}`} variant="ghost" size="xs" disabled={dialog.busy} onClick={() => { dialog.setError(""); setConfirmation({ action: "delete", key }); }}>删除</Button>
              </>
            )}
          </div>
        </div>
      ))}
      {visibleKeys.length === 0 ? <p className="admin-empty">暂无密钥</p> : null}
      {error}
    </div>
  </Modal>;
}
