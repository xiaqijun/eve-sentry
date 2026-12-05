import { type FormEvent, useEffect, useRef, useState } from "react";
import { Avatar, Button, Descriptions, Field, FormDialog, Input, Tag } from "@/components/ui";
import { LogOut, UserRound } from "lucide-react";
import { useLocation, useNavigate } from "react-router-dom";

import { useOperationFeedback } from "../../components/operationFeedback";
import { AccountDeviceKeys } from "../auth/AccountDeviceKeys";
import { changePassword } from "../auth/api";
import { useAuth } from "../auth/AuthContext";

export function AccountMenu() {
  const feedback = useOperationFeedback();
  const { logout, refresh, user } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const trigger = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [keysBusy, setKeysBusy] = useState(false);
  const dialogBusy = busy || keysBusy;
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
    setOpen(false);
  };

  const updatePassword = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!administrator || dialogBusy) return;
    setBusy(true);
    try {
      await changePassword(currentPassword, newPassword);
      setCurrentPassword("");
      setNewPassword("");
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
        <FormDialog title="账号设置" close={close} returnFocusRef={trigger} busy={dialogBusy} submitLabel="更新密码"
          className="sentry-account-form" showSubmit={administrator} onSubmit={updatePassword}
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
              <Field label="新密码">
                <Input.Password autoComplete="new-password" minLength={12} required value={newPassword} onChange={setNewPassword} />
              </Field>
            </fieldset>
          ) : null}
        </FormDialog>
      ) : null}
    </>
  );
}
