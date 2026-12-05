import { useEffect, useState } from "react";
import { Button, ConfirmDialog, Field, Input } from "@/components/ui";
import { KeyStatusTag } from "@/components/ManagementPage";
import { useOperationFeedback } from "@/components/operationFeedback";
import { copyToClipboard } from "@/lib/clipboard";

import { createMyKey, deleteKey, enableKey, listMyKeys, revokeKey } from "./api";
import type { ApiKeyRecord } from "./types";
import { useManagementDialogAction } from "./useManagementDialogAction";

type KeyAction = "revoke" | "enable" | "delete";
type KeySnapshot = Awaited<ReturnType<typeof listMyKeys>>;

export function AccountDeviceKeys({ accountName, disabled, onBusyChange }: {
  accountName: string;
  disabled: boolean;
  onBusyChange: (busy: boolean) => void;
}) {
  const [snapshot, setSnapshot] = useState<KeySnapshot>();
  const [loadFailed, setLoadFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [secret, setSecret] = useState("");
  const [confirmation, setConfirmation] = useState<{ key: ApiKeyRecord; action: "revoke" | "delete" }>();
  const operation = useManagementDialogAction();
  const feedback = useOperationFeedback();

  useEffect(() => {
    let current = true;
    void listMyKeys().then((keys) => {
      if (current) setSnapshot(keys);
    }).catch(() => {
      if (current) setLoadFailed(true);
    });
    return () => { current = false; };
  }, [attempt]);

  const keys = snapshot?.keys.filter((key) => key.key_type !== "seat") ?? [];
  const hasActiveKey = keys.some((key) => key.key_type === "local_client" && key.status === "active");
  const busy = disabled || operation.busy;

  async function run(action: () => Promise<void>, error: string) {
    if (busy) return false;
    onBusyChange(true);
    try {
      return await operation.submit(action, error);
    } finally {
      onBusyChange(false);
    }
  }

  async function create() {
    if (!snapshot?.localIssuance || hasActiveKey || secret) return;
    await run(async () => {
      const { secret: issued, ...key } = await createMyKey(accountName);
      setSecret(issued);
      setSnapshot((current) => current && { ...current, keys: [key, ...current.keys] });
    }, "签发密钥失败");
  }

  async function copy() {
    try {
      await copyToClipboard(secret);
      feedback.success("密钥已复制");
    } catch (reason) {
      feedback.operationError(reason, "复制密钥失败");
    }
  }

  async function update(key: ApiKeyRecord, action: KeyAction) {
    const label = action === "delete" ? "删除" : action === "enable" ? "重新启用" : "吊销";
    const request = action === "delete" ? deleteKey : action === "enable" ? enableKey : revokeKey;
    if (action === "enable" && key.key_type === "local_client" && hasActiveKey) return;
    if (!await run(() => request(key.key_id), label + "密钥失败")) return;
    setSnapshot((current) => current && {
      ...current,
      keys: current.keys.flatMap((item) => {
        if (item.key_id !== key.key_id) return [item];
        if (action === "delete") return [];
        if (action === "enable") return [{ ...item, status: "active", revoked_reason: "", revoked_at: "" }];
        return [{ ...item, status: "revoked", revoked_reason: "revoked by user" }];
      }),
    });
    setConfirmation(undefined);
    feedback.success("密钥已" + label);
  }

  if (loadFailed) {
    return <Button type="button" size="sm" variant="outline" disabled={disabled}
      onClick={() => { setLoadFailed(false); setAttempt((current) => current + 1); }}>重新读取设备密钥</Button>;
  }
  if (!snapshot || (!snapshot.localIssuance && !keys.length)) return null;

  return (
    <section className="grid gap-3" aria-label="设备密钥">
      <h3 className="text-sm font-semibold">设备密钥</h3>
      {keys.length > 0 && <ul className="m-0 grid list-none gap-2 p-0">
        {keys.map((key) => {
          const canEnable = (key.key_type !== "local_client" || !hasActiveKey)
            && ["revoked by user", "revoked by administrator"].includes(key.revoked_reason || "");
          return <li key={key.key_id} className="flex flex-wrap items-center justify-between gap-2">
            <div className="min-w-0">
              <div className="break-words text-sm font-medium">{key.name}</div>
              <code className="text-xs text-muted-foreground">{key.key_prefix}…</code>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <KeyStatusTag status={key.status} />
              {key.status === "active" ? (
                <Button type="button" size="xs" variant="ghost" aria-label={"吊销 " + key.name} disabled={busy}
                  onClick={() => { operation.setError(""); setConfirmation({ action: "revoke", key }); }}>吊销</Button>
              ) : <>
                {canEnable && <Button type="button" size="xs" variant="ghost" aria-label={"重新启用 " + key.name} disabled={busy}
                  onClick={() => void update(key, "enable")}>启用</Button>}
                <Button type="button" size="xs" variant="ghost" aria-label={"删除 " + key.name} disabled={busy}
                  onClick={() => { operation.setError(""); setConfirmation({ action: "delete", key }); }}>删除</Button>
              </>}
            </div>
          </li>;
        })}
      </ul>}
      {secret ? (
        <div className="grid gap-2">
          <Field label="新设备密钥">
            <Input.Password value={secret} readOnly autoComplete="off" />
          </Field>
          <div className="flex flex-wrap gap-2">
            <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => void copy()}>复制</Button>
            <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => setSecret("")}>完成</Button>
          </div>
        </div>
      ) : snapshot.localIssuance && !hasActiveKey && (
        <Button type="button" size="sm" variant="outline" className="justify-self-start" loading={operation.busy}
          disabled={busy} onClick={() => void create()}>创建设备密钥</Button>
      )}
      {operation.error && !confirmation && <p role="alert" className="ui-dialog-error">{operation.error}</p>}
      {confirmation && <ConfirmDialog
        title={confirmation.action === "delete" ? "永久删除密钥" : "吊销密钥"}
        description={confirmation.action === "delete"
          ? "确定永久删除「" + confirmation.key.name + "」？"
          : "使用「" + confirmation.key.name + "」的客户端将失去访问权限。"}
        confirmLabel={confirmation.action === "delete" ? "删除" : "吊销"}
        busy={operation.busy}
        error={operation.error}
        onClose={() => { operation.setError(""); setConfirmation(undefined); }}
        onConfirm={() => void update(confirmation.key, confirmation.action)}
      />}
    </section>
  );
}
