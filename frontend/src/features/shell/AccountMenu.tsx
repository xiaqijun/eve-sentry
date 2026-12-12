import { type FormEvent, useEffect, useId, useRef, useState } from "react";
import { Avatar, Button, Descriptions, Field, FieldControl, FieldLabel, FormDialog, Input, Tag } from "@/components/ui";
import { LogOut, UserRound } from "lucide-react";
import { useLocation, useNavigate } from "react-router-dom";

import { useOperationFeedback } from "../../components/operationFeedback";
import { AccountDeviceKeys } from "../auth/AccountDeviceKeys";
import { changePassword } from "../auth/api";
import { useAuth } from "../auth/AuthContext";

const MIN_PASSWORD_LENGTH = 10;

export function AccountMenu() {
  const feedback = useOperationFeedback();
  const { logout, refresh, user } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const trigger = useRef<HTMLButtonElement>(null);
  const newPasswordId = useId();
  const newPasswordHintId = `${newPasswordId}-hint`;
  const confirmationId = useId();
  const confirmationErrorId = `${confirmationId}-error`;
  const [open, setOpen] = useState(false);
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmedPassword, setConfirmedPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [keysBusy, setKeysBusy] = useState(false);
  const dialogBusy = busy || keysBusy;
  const newPasswordLength = Array.from(newPassword).length;
  const passwordTooShort = newPasswordLength > 0 && newPasswordLength < MIN_PASSWORD_LENGTH;
  const passwordMismatch = confirmedPassword.length > 0 && confirmedPassword !== newPassword;
  const canUpdatePassword = currentPassword.length > 0 && newPasswordLength >= MIN_PASSWORD_LENGTH
    && confirmedPassword === newPassword;
  const requested = location.state?.openAccountSettings === true;

  useEffect(() => {
    if (!requested || !user) return;
    setOpen(true);
    void navigate(location.pathname + location.search + location.hash, { replace: true, state: null });
  }, [location.hash, location.pathname, location.search, navigate, requested, user]);

  if (!user) return null;
  const administrator = user.role === "admin";

  const close = () => {
    setCurrentPassword("");
    setNewPassword("");
    setConfirmedPassword("");
    setOpen(false);
  };

  const updatePassword = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!administrator || dialogBusy || !canUpdatePassword) return;
    setBusy(true);
    try {
      await changePassword(currentPassword, newPassword);
      setCurrentPassword("");
      setNewPassword("");
      setConfirmedPassword("");
      feedback.success("密码已更新");
      await refresh().catch((reason) => feedback.operationError(reason, "账号状态刷新失败"));
    } catch (reason) {
      feedback.operationError(reason, "密码更新失败");
    } finally {
      setBusy(false);
    }
  };

  const signOut = async () => {
    if (dialogBusy) return;
    setBusy(true);
    try {
      await logout();
      navigate("/login", { replace: true });
    } catch (reason) {
      feedback.operationError(reason, "退出登录失败");
      setBusy(false);
    }
  };

  return (
    <>
      <Button
        ref={trigger}
        aria-expanded={open}
        aria-haspopup="dialog"
        aria-label="账号设置"
        className="sentry-account-trigger"
        variant="ghost"
        onClick={() => setOpen(true)}
      >
        <Avatar size={30}>{(user.display_name || user.username).slice(0, 1).toUpperCase()}</Avatar>
        <span className="sentry-account-name">
          <strong>{user.display_name || user.username}</strong>
        </span>
      </Button>

      {open ? (
        <FormDialog title="账号设置" close={close} returnFocusRef={trigger} busy={dialogBusy} disabled={!canUpdatePassword} submitLabel="更新密码"
          className="sentry-account-form workspace-controls" showSubmit={administrator} onSubmit={updatePassword}
          extraActions={<Button type="button" icon={<LogOut size={15} />} disabled={dialogBusy} status="danger" variant="outline"
            onClick={() => void signOut()}>退出登录</Button>}>
          <div className="sentry-account-heading">
            <Avatar size={36}><UserRound size={16} /></Avatar>
            <div><strong>{user.display_name || user.username}</strong><small>@{user.username}</small></div>
            <Tag color={user.status === "active" ? "green" : "red"}>{user.status === "active" ? "正常" : "已禁用"}</Tag>
          </div>
          <Descriptions data={[
            { label: "账号角色", value: administrator ? "管理员" : "普通用户" },
            { label: "登录方式", value: "账号密码" },
          ]} />
          <AccountDeviceKeys key={user.user_id} accountName={user.username} disabled={busy} onBusyChange={setKeysBusy} />
          {administrator ? (
            <fieldset disabled={dialogBusy} className="sentry-password-fields">
              <legend>修改登录密码</legend>
              <Field label="当前密码">
                <Input.Password autoComplete="current-password" required value={currentPassword} onChange={setCurrentPassword} />
              </Field>
              <FieldControl className="ui-form-item" data-invalid={passwordTooShort || undefined}>
                <FieldLabel className="ui-form-label-item" htmlFor={newPasswordId}>新密码</FieldLabel>
                <Input.Password
                  id={newPasswordId}
                  autoComplete="new-password"
                  minLength={MIN_PASSWORD_LENGTH}
                  required
                  value={newPassword}
                  onChange={setNewPassword}
                  aria-invalid={passwordTooShort || undefined}
                  aria-describedby={newPasswordHintId}
                />
                <p id={newPasswordHintId} data-invalid={passwordTooShort || undefined}
                  className="text-xs text-muted-foreground data-[invalid=true]:text-(--danger-text)">
                  至少 {MIN_PASSWORD_LENGTH} 个字符
                </p>
              </FieldControl>
              <FieldControl className="ui-form-item" data-invalid={passwordMismatch || undefined}>
                <FieldLabel className="ui-form-label-item" htmlFor={confirmationId}>确认新密码</FieldLabel>
                <Input.Password
                  id={confirmationId}
                  autoComplete="new-password"
                  required
                  value={confirmedPassword}
                  onChange={setConfirmedPassword}
                  aria-invalid={passwordMismatch || undefined}
                  aria-describedby={passwordMismatch ? confirmationErrorId : undefined}
                />
                {passwordMismatch && (
                  <p id={confirmationErrorId} role="status" className="text-xs text-(--danger-text)">两次输入的新密码不一致</p>
                )}
              </FieldControl>
            </fieldset>
          ) : null}
        </FormDialog>
      ) : null}
    </>
  );
}
