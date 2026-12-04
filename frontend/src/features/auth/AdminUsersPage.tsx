import "@/components/records.css";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { ActionMenu, ActionMenuItem, Button, Card, ConfirmDialog, Field, FormDialog, Input, Pagination, Select, Table } from "@/components/ui";
import { useRecordPage, useRecordPageSize } from "@/components/useRecordPagination";
import { SnapshotTime } from "../dashboard/QuickIntelLinks";
import { Ellipsis as IconMore, Plus as IconPlus, Users as IconUserGroup } from "lucide-react";
import {
  Copy,
  KeyRound,
  Pencil,
  RefreshCw,
  Trash2,
} from "lucide-react";
import { copyToClipboard } from "@/lib/clipboard";

import {
  AccountStatusTag,
  ManagementError,
  ManagementPageHeader,
  ManagementSummary,
} from "../../components/ManagementPage";
import { useOperationFeedback } from "../../components/operationFeedback";
import {
  createUser,
  deleteUser,
  listAdminUsers,
  resetUserPassword,
  setUserActive,
  updateUserProfile,
} from "./api";
import { useAuth } from "./AuthContext";
import type { AdminUser } from "./types";
import { useManagementDialogAction } from "./useManagementDialogAction";
import { AdminUserKeysDialog } from "./AdminUserKeysDialog";
import "./admin-user-dialogs.css";

type UserStatusFilter = "all" | "active" | "disabled";
type UserAction =
  | { type: "edit-user"; target: AdminUser }
  | { type: "delete-user"; target: AdminUser }
  | { type: "reset-password"; target: AdminUser };

function userNote(user: AdminUser): string {
  const note = user.display_name?.trim();
  return note && note !== user.username ? note : "";
}

export function AdminUsersPage() {
  const feedback = useOperationFeedback();
  const { user: currentUser, refresh: refreshAuth } = useAuth();
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [keyDialog, setKeyDialog] = useState<{ userId: string; updateOnly: boolean }>();
  const issuedKeys = useRef(new Map<string, { keyId: string; secret: string }>());
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<UserStatusFilter>("all");
  const [createRole, setCreateRole] = useState<"admin" | "member">("member");
  const [createOpen, setCreateOpen] = useState(false);
  const dialogTrigger = useRef<HTMLButtonElement>(null);
  const [pendingAction, setPendingAction] = useState<UserAction | null>(null);
  const dialog = useManagementDialogAction();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const load = async () => {
    setLoading(true);
    setError("");
    try {
      const nextUsers = await listAdminUsers();
      for (const [userId, issued] of issuedKeys.current) {
        const owner = nextUsers.find((user) => user.user_id === userId);
        if (!owner?.keys.some((key) => key.key_id === issued.keyId && key.status === "active")) {
          issuedKeys.current.delete(userId);
        }
      }
      setUsers(nextUsers);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "用户数据加载失败");
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => { void load(); }, []);

  const keyOwner = users.find((user) => user.user_id === keyDialog?.userId);
  const activeUsers = users.filter((item) => item.status === "active").length;
  const activeKeys = users.reduce(
    (total, item) => total + item.keys.filter((key) => key.status === "active").length,
    0,
  );
  const filteredUsers = useMemo(() => {
    const query = search.trim().toLocaleLowerCase();
    return users.filter((user) => {
      if (statusFilter !== "all" && user.status !== statusFilter) return false;
      if (!query) return true;
      return [user.username, user.display_name, user.role]
        .some((value) => String(value || "").toLocaleLowerCase().includes(query));
    });
  }, [search, statusFilter, users]);
  const { browser, pageSize } = useRecordPageSize(filteredUsers.length);
  const { page, setPage, resetPage, rows: pagedUsers } = useRecordPage(filteredUsers, pageSize);
  useEffect(() => { resetPage(); }, [search, statusFilter, resetPage]);

  const run = async (action: () => Promise<unknown>): Promise<boolean> => {
    setError("");
    try {
      await action();
      await load();
      return true;
    } catch (reason) {
      feedback.operationError(reason, "操作失败");
      return false;
    }
  };

  const submitUser = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    void run(() => createUser({
      username: String(fields.get("username") || ""),
      display_name: String(fields.get("display_name") || ""),
      password: String(fields.get("password") || ""),
      role: createRole,
    })).then((success) => {
      if (success) {
        setCreateRole("member");
        setCreateOpen(false);
      }
    });
  };

  const confirmDeletion = async () => {
    if (pendingAction?.type !== "delete-user" || pendingAction.target.user_id === currentUser?.user_id) return;
    if (!await dialog.submit(() => deleteUser(pendingAction.target.user_id), "删除用户失败")) return;
    setPendingAction(null);
    await load();
  };

  const submitProfile = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (pendingAction?.type !== "edit-user") return;
    const userId = pendingAction.target.user_id;
    const fields = new FormData(event.currentTarget);
    const saved = await dialog.submit(async () => {
      const updated = await updateUserProfile(userId, {
        username: String(fields.get("username") ?? "").trim(),
        display_name: String(fields.get("display_name") ?? "").trim(),
      });
      setUsers((current) => current.map((user) => user.user_id === userId ? { ...user, ...updated } : user));
    }, "保存用户失败");
    if (!saved) return;
    setPendingAction(null);
    feedback.success("用户资料已保存");
    if (userId === currentUser?.user_id) {
      void refreshAuth().catch(() => feedback.warning("当前账号资料暂未刷新"));
    }
    await load();
  };

  const submitPassword = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (pendingAction?.type !== "reset-password") return;
    const password = String(new FormData(event.currentTarget).get("password") ?? "");
    if (password.length < 12) {
      dialog.setError("新密码至少 12 位");
      return;
    }
    const userId = pendingAction.target.user_id;
    if (!await dialog.submit(() => resetUserPassword(userId, password), "重置密码失败")) return;
    setPendingAction(null);
    await load();
  };

  const closeAction = () => {
    dialog.setError("");
    setPendingAction(null);
  };

  const copyUserKey = async (user: AdminUser) => {
    const issued = issuedKeys.current.get(user.user_id);
    if (issued && user.keys.some((key) => key.key_id === issued.keyId && key.status === "active")) {
      try {
        await copyToClipboard(issued.secret);
        feedback.success("密钥已复制");
      } catch (reason) {
        feedback.operationError(reason, "复制密钥失败");
      }
      return;
    }
    if (user.keys.some((key) => key.key_type === "local_client" && key.status === "active")) {
      feedback.warning("请通过「更新密钥」签发后复制新密钥");
    } else if (user.keys.some((key) => key.key_type === "seat" && key.status === "active")) {
      feedback.warning("请在 SeAT「预警平台」复制密钥");
    } else {
      feedback.warning("暂无可复制的客户端密钥");
    }
  };

  const columns = [
    { title: "用户", render: (_: unknown, user: AdminUser) => {
      const name = <><span className="record-glyph record-initial" aria-hidden="true">{user.username.slice(0, 1).toUpperCase()}</span><span>{user.username}</span></>;
      return user.role === "admin" || user.role === "member" ? (
        <button type="button" className="console-data-link" aria-label={`编辑 ${user.username}`}
          onClick={(event) => {
            dialogTrigger.current = event.currentTarget;
            setPendingAction({ type: "edit-user", target: user });
          }}>{name}</button>
      ) : <span className="console-data-link">{name}</span>;
    } },
    { title: "备注", dataIndex: "display_name", render: (_: unknown, user: AdminUser) => {
      const note = userNote(user);
      return note ? <span className="user-record-note" title={note}>{note}</span> : "—";
    } },
    { title: "状态", dataIndex: "status", width: "var(--user-status-width, 80px)", render: (status: AdminUser["status"]) => <AccountStatusTag status={status} /> },
    { title: "最近更新", width: 120, render: (_: unknown, user: AdminUser) => <SnapshotTime value={user.updated_at} now={Date.now()} /> },
    { title: "操作", width: "var(--user-actions-width, 158px)", render: (_: unknown, user: AdminUser) => {
      const editable = user.role === "admin" || user.role === "member";
      return <div className="user-row-controls">
        {editable ? <Button variant="ghost" size="icon-sm" icon={<Pencil />} title="编辑" aria-label={`编辑用户 ${user.username}`} onClick={(event) => {
          dialogTrigger.current = event.currentTarget;
          setPendingAction({ type: "edit-user", target: user });
        }} /> : null}
        <Button variant="ghost" size="icon-sm" icon={<Copy />} title="复制" aria-label={`复制密钥 ${user.username}`} onClick={() => void copyUserKey(user)} />
        <Button variant="ghost" size="icon-sm" icon={<RefreshCw />} title="更新" aria-label={`更新密钥 ${user.username}`} onClick={(event) => {
          if (!user.keys.some((key) => key.status === "active" && (key.key_type === "local_client" || key.key_type === "seat"))) {
            feedback.warning("暂无可更新的客户端密钥");
            return;
          }
          dialogTrigger.current = event.currentTarget;
          setKeyDialog({ userId: user.user_id, updateOnly: true });
        }} />
        <ActionMenu label="用户操作菜单" trigger={
          <button type="button" aria-label={`${user.username} 的操作`} className="ui-btn ui-btn-text management-icon-button" data-slot="button" data-size="icon-sm"
            onFocus={(event) => { dialogTrigger.current = event.currentTarget; }}
            onPointerDown={(event) => { dialogTrigger.current = event.currentTarget; }}><IconMore /></button>
        }>
          {user.keys.length > 0 ? <ActionMenuItem onSelect={() => setKeyDialog({ userId: user.user_id, updateOnly: false })}><KeyRound size={14} aria-hidden="true" />客户端密钥</ActionMenuItem> : null}
          {editable ? <>
            <ActionMenuItem onSelect={() => void run(() => setUserActive(user.user_id, user.status !== "active", "管理员操作"))}>{user.status === "active" ? "禁用用户" : "解禁用户"}</ActionMenuItem>
            {user.role === "admin" ? <ActionMenuItem onSelect={() => setPendingAction({ type: "reset-password", target: user })}>重置密码</ActionMenuItem> : null}
            {user.user_id !== currentUser?.user_id ? <ActionMenuItem destructive onSelect={() => setPendingAction({ type: "delete-user", target: user })}><Trash2 size={14} aria-hidden="true" />删除用户</ActionMenuItem> : null}
          </> : null}
        </ActionMenu>
      </div>;
    } },
  ];

  return (
    <div className="admin-shell record-workspace">
      <ManagementPageHeader loading={loading} refreshLabel="刷新数据" title="用户管理" onRefresh={() => void load()}
        extra={<Button icon={<IconPlus />} variant="default" onClick={event => {
          dialogTrigger.current = event.currentTarget;
          setCreateOpen(true);
        }}>新建用户</Button>} />
      <ManagementError error={error} />
      <div className="record-layout">
        <div className="record-browser" ref={browser}>
          <Card className="management-table-panel ui-management-card collection-panel">
            <div className="collection-command">
              <h2 className="collection-title"><IconUserGroup size={17} aria-hidden="true" />用户列表<small>共 {filteredUsers.length} 个结果</small></h2>
              <div className="sentry-user-filters" role="group" aria-label="用户筛选">
                <Input.Search aria-label="搜索用户" placeholder="搜索用户" value={search} onChange={setSearch} />
                <Select label="筛选用户状态" value={statusFilter} onValueChange={(value) => setStatusFilter(value as UserStatusFilter)}
                  options={[{ value: "all", label: "全部状态" }, { value: "active", label: "正常" }, { value: "disabled", label: "已禁用" }]} />
              </div>
            </div>
            <Table<AdminUser> className="admin-record-table user-record-table" border={false} columns={columns} data={pagedUsers} loading={loading} noDataElement="没有符合条件的用户" pagination={false} rowKey="user_id" />
            {filteredUsers.length > pageSize ? <Pagination current={page} pageSize={pageSize} showTotal total={filteredUsers.length} onChange={setPage} /> : null}
          </Card>

          <details className="console-fold">
            <summary><span className="fold-title">用户统计</span></summary>
            <ManagementSummary ariaLabel="用户管理摘要" items={[
              { label: "平台用户", value: users.length },
              { label: "正常用户", value: activeUsers },
              { label: "有效密钥", value: activeKeys },
            ]} />
          </details>

        </div>
        {createOpen ? <FormDialog
          className="admin-create-user-form"
          layout="record"
          size="form"
          title="创建平台用户"
          submitLabel="创建用户"
          close={() => { setCreateRole("member"); setCreateOpen(false); }}
          onSubmit={submitUser}
          returnFocusRef={dialogTrigger}
        >
          <Field label="用户名"><Input name="username" placeholder="用于登录" required /></Field>
          <Field label="初始密码"><Input.Password name="password" placeholder="至少 12 位" required minLength={12} autoComplete="new-password" /></Field>
          <div className="admin-create-user-details">
            <div className="ui-form-item">
              <span className="ui-form-label-item">权限角色</span>
              <Select label="权限角色" value={createRole} onValueChange={(value) => setCreateRole(value === "admin" ? "admin" : "member")}
                options={[{ value: "member", label: "普通用户" }, { value: "admin", label: "管理员" }]} />
            </div>
            <Field label="备注"><Input name="display_name" placeholder="选填" /></Field>
          </div>
        </FormDialog> : null}

      </div>

      {keyOwner && keyDialog ? <AdminUserKeysDialog user={keyOwner} updateOnly={keyDialog.updateOnly} close={() => setKeyDialog(undefined)} reload={load} returnFocusRef={dialogTrigger}
        onIssued={(keyId, secret) => issuedKeys.current.set(keyOwner.user_id, { keyId, secret })} /> : null}

      {pendingAction?.type === "edit-user" ? (
        <FormDialog title="编辑用户" layout="record" busy={dialog.busy} close={closeAction} onSubmit={submitProfile} returnFocusRef={dialogTrigger}>
          <Field label="用户名">
            <Input name="username" defaultValue={pendingAction.target.username} required minLength={3} maxLength={64} disabled={dialog.busy} />
          </Field>
          <Field label="备注">
            <Input name="display_name" defaultValue={userNote(pendingAction.target)} placeholder="选填" disabled={dialog.busy} />
          </Field>
          {dialog.error ? <p role="alert" className="ui-dialog-error">{dialog.error}</p> : null}
        </FormDialog>
      ) : pendingAction?.type === "reset-password" ? (
        <FormDialog title="重置密码" submitLabel="重置密码" layout="record" busy={dialog.busy} close={closeAction} onSubmit={submitPassword} returnFocusRef={dialogTrigger}>
          <Field label="新密码">
            <Input.Password name="password" placeholder="至少 12 位" required minLength={12} autoComplete="new-password" disabled={dialog.busy} />
          </Field>
          {dialog.error ? <p role="alert" className="ui-dialog-error">{dialog.error}</p> : null}
        </FormDialog>
      ) : pendingAction ? (
        <ConfirmDialog
          title="删除用户"
          description={`确定删除用户“${pendingAction.target.display_name || pendingAction.target.username}”吗？该用户的密钥和角色记录也会删除。`}
          confirmLabel="删除" busy={dialog.busy} error={dialog.error} onClose={closeAction} onConfirm={() => void confirmDeletion()}
          returnFocusRef={dialogTrigger}
        />
      ) : null}
    </div>
  );
}
