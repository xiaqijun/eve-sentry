import "@/components/records.css";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { ActionMenu, ActionMenuItem, Button, Card, ConfirmDialog, Field, FormDialog, Input, Pagination, Select, Space, Table } from "@/components/ui";
import { RecordInspector } from "../../components/RecordInspector";
import { useRecordPage, useRecordPageSize } from "@/components/useRecordPagination";
import { SnapshotTime } from "../dashboard/QuickIntelLinks";
import { Ellipsis as IconMore, Plus as IconPlus, Users as IconUserGroup } from "lucide-react";
import {
  Ban,
  RotateCcw,
  Trash2,
} from "lucide-react";

import {
  AccountStatusTag,
  ManagementError,
  ManagementPageHeader,
  ManagementSummary,
} from "../../components/ManagementPage";
import { useOperationFeedback } from "../../components/operationFeedback";
import {
  createUser,
  deleteKey,
  deleteUser,
  enableKey,
  listAdminUsers,
  resetUserPassword,
  revokeKey,
  setUserActive,
} from "./api";
import { useAuth } from "./AuthContext";
import type { AdminUser, ApiKeyRecord } from "./types";
import { useManagementDialogAction } from "./useManagementDialogAction";

type UserStatusFilter = "all" | "active" | "disabled";
type UserAction =
  | { type: "delete-user"; target: AdminUser }
  | { type: "reset-password"; target: AdminUser }
  | { type: "delete-key"; target: ApiKeyRecord };

export function AdminUsersPage() {
  const feedback = useOperationFeedback();
  const { user: currentUser } = useAuth();
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [selectedUserId, setSelectedUserId] = useState("");
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<UserStatusFilter>("all");
  const [createRole, setCreateRole] = useState<"admin" | "member">("member");
  const [createOpen, setCreateOpen] = useState(false);
  const [actionsOpen, setActionsOpen] = useState(false);
  const actionsTrigger = useRef<HTMLButtonElement>(null);
  const inspectorTrigger = useRef<HTMLButtonElement>(null);
  const [pendingAction, setPendingAction] = useState<UserAction | null>(null);
  const dialog = useManagementDialogAction();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const load = async () => {
    setLoading(true);
    setError("");
    try {
      const nextUsers = await listAdminUsers();
      setUsers(nextUsers);
      setSelectedUserId((current) => nextUsers.some((user) => user.user_id === current) ? current : "");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "用户数据加载失败");
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => { void load(); }, []);

  const selectedUser = users.find((item) => item.user_id === selectedUserId);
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

  const openUser = (userId: string) => {
    setSelectedUserId(userId);
    setActionsOpen(false);
  };

  const canEnableKey = (key: ApiKeyRecord) => [
    "revoked by user",
    "revoked by administrator",
  ].includes(key.revoked_reason || "");

  const confirmDeletion = async () => {
    if (!pendingAction || pendingAction.type === "reset-password") return;
    if (pendingAction.type === "delete-user") {
      if (pendingAction.target.user_id === currentUser?.user_id) return;
      const userId = pendingAction.target.user_id;
      if (!await dialog.submit(() => deleteUser(userId), "删除用户失败")) return;
      setSelectedUserId("");
    } else if (pendingAction.type === "delete-key") {
      const keyId = pendingAction.target.key_id;
      if (!await dialog.submit(() => deleteKey(keyId), "删除密钥失败")) return;
    }
    setPendingAction(null);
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

  const runSelectedUserAction = (action: string) => {
    if (!selectedUser) return;
    setActionsOpen(false);
    if (action === "toggle-status") {
      void run(() => setUserActive(
        selectedUser.user_id,
        selectedUser.status !== "active",
        "管理员操作",
      ));
      return;
    }
    if (action === "reset-password" && selectedUser.role === "admin") {
      setPendingAction({ type: "reset-password", target: selectedUser });
    }
    if (action === "delete-user" && selectedUser.user_id !== currentUser?.user_id) {
      setPendingAction({ type: "delete-user", target: selectedUser });
    }
  };

  const columns = [
    { title: "用户", render: (_: unknown, user: AdminUser) => (
      <button type="button" className="console-data-link" aria-label={`查看 ${user.username}`}
        aria-expanded={selectedUserId === user.user_id}
        onClick={event => { inspectorTrigger.current = event.currentTarget; openUser(user.user_id); }}><span className="record-glyph record-initial" aria-hidden="true">{user.username.slice(0, 1).toUpperCase()}</span><span>{user.username}</span></button>
    ) },
    { title: "备注", dataIndex: "display_name", render: (_: unknown, user: AdminUser) => {
      const note = user.display_name?.trim();
      return note && note !== user.username ? <span className="user-record-note" title={note}>{note}</span> : "—";
    } },
    { title: "状态", dataIndex: "status", width: 80, render: (status: AdminUser["status"]) => <AccountStatusTag status={status} /> },
    { title: "最近更新", width: 120, render: (_: unknown, user: AdminUser) => <SnapshotTime value={user.updated_at} now={Date.now()} /> },
  ];

  return (
    <div className="admin-shell record-workspace">
      <ManagementPageHeader loading={loading} refreshLabel="刷新数据" title="用户管理" onRefresh={() => void load()}
        extra={<Button icon={<IconPlus />} variant="default" onClick={() => setCreateOpen(true)}>新建用户</Button>} />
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
          size="form"
          title="创建平台用户"
          submitLabel="创建用户"
          close={() => { setCreateRole("member"); setCreateOpen(false); }}
          onSubmit={submitUser}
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

        <RecordInspector
          className="management-user-drawer"
          label="用户详情"
          title={selectedUser ? (
            <div className="management-drawer-header-content">
              <div className="admin-user-heading">
                <span className="admin-user-avatar">{(selectedUser.display_name || selectedUser.username).slice(0, 1).toUpperCase()}</span>
                <div><span className="admin-user-heading-meta">用户详情</span><h2>{selectedUser.display_name || selectedUser.username}</h2><p>@{selectedUser.username} · {selectedUser.role === "admin" ? "管理员" : "普通用户"}</p></div>
              </div>
              <ActionMenu label="用户操作菜单" open={actionsOpen} onOpenChange={setActionsOpen}
                trigger={<button type="button" ref={actionsTrigger} aria-label="用户操作" title="用户操作"
                  className="ui-btn ui-btn-text management-icon-button" data-slot="button" data-size="icon-sm"><IconMore /></button>}>
                <ActionMenuItem onSelect={() => runSelectedUserAction("toggle-status")}>{selectedUser.status === "active" ? "禁用用户" : "解禁用户"}</ActionMenuItem>
                {selectedUser.role === "admin" ? <ActionMenuItem onSelect={() => runSelectedUserAction("reset-password")}>重置密码</ActionMenuItem> : null}
                {selectedUser.user_id !== currentUser?.user_id ? <ActionMenuItem destructive onSelect={() => runSelectedUserAction("delete-user")}><Trash2 size={14} aria-hidden="true" />删除用户</ActionMenuItem> : null}
              </ActionMenu>
            </div>
          ) : "用户详情"}
          recordId={selectedUser?.user_id} trigger={inspectorTrigger}
          onClose={() => { setActionsOpen(false); setSelectedUserId(""); }}
        >
          {selectedUser ? (
            <div className="management-drawer-body">
                <div className="management-drawer-status"><span>账号状态</span><AccountStatusTag status={selectedUser.status} /></div>
                <div className="management-drawer-status"><span>最近更新</span><SnapshotTime value={selectedUser.updated_at} now={Date.now()} /></div>
                <section className="management-drawer-section">
                  <div className="admin-section-heading"><h3>Seat 客户端密钥</h3><span>{selectedUser.keys.length} 个 · 有效 {selectedUser.keys.filter((key) => key.status === "active").length} 个</span></div>
                  <div className="compact-list">
                    {selectedUser.keys.map((key) => (
                      <div key={key.key_id}>
                        <span>{key.name}<small>{key.key_prefix}… · {key.key_type}</small></span>
                        <span className="compact-key-actions">
                          <em className={`status-text ${key.status}`}>{key.status === "active" ? "有效" : "已吊销"}</em>
                          {key.key_type !== "seat" && key.status === "active" ? <Button aria-label={`吊销 ${key.name}`} icon={<Ban size={14} />} shape="circle" size="xs" title="吊销密钥" variant="ghost" onClick={() => void run(() => revokeKey(key.key_id))} /> : null}
                          {key.key_type !== "seat" && key.status === "revoked" && canEnableKey(key) ? <Button aria-label={`重新启用 ${key.name}`} icon={<RotateCcw size={14} />} shape="circle" size="xs" title="重新启用密钥" variant="ghost" onClick={() => void run(() => enableKey(key.key_id))} /> : null}
                          {key.key_type !== "seat" && key.status === "revoked" ? <Button aria-label={`删除 ${key.name}`} icon={<Trash2 size={14} />} shape="circle" size="xs" status="danger" title="永久删除密钥" variant="ghost" onClick={() => setPendingAction({ type: "delete-key", target: key })} /> : null}
                        </span>
                      </div>
                    ))}
                    {selectedUser.keys.length === 0 ? <p className="admin-empty">暂无密钥</p> : null}
                  </div>
                </section>
            </div>
          ) : null}
        </RecordInspector>
      </div>

      {pendingAction?.type === "reset-password" ? (
        <FormDialog title="重置密码" submitLabel="重置密码" className="management-dialog-form" busy={dialog.busy} close={closeAction} onSubmit={submitPassword} returnFocusRef={actionsTrigger}>
          <Field label="新密码">
            <Input.Password name="password" placeholder="至少 12 位" required minLength={12} autoComplete="new-password" disabled={dialog.busy} />
          </Field>
          {dialog.error ? <p role="alert" className="ui-dialog-error">{dialog.error}</p> : null}
        </FormDialog>
      ) : pendingAction ? (
        <ConfirmDialog
          title={pendingAction.type === "delete-user" ? "删除用户" : "永久删除密钥"}
          description={pendingAction.type === "delete-user"
            ? `确定删除用户“${pendingAction.target.display_name || pendingAction.target.username}”吗？该用户的密钥和角色记录也会删除。`
            : `确定永久删除密钥“${pendingAction.target.name}”吗？`}
          confirmLabel="删除" busy={dialog.busy} error={dialog.error} onClose={closeAction} onConfirm={() => void confirmDeletion()}
          returnFocusRef={pendingAction.type === "delete-user" ? actionsTrigger : undefined}
        />
      ) : null}
    </div>
  );
}
