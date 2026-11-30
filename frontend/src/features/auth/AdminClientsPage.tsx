import { useCallback, useEffect, useMemo, useState } from "react";
import { Card, Descriptions, Drawer, Input, Pagination, Select, Space, Table, Tabs, Tag, Typography } from "@/components/ui";
import { Monitor as IconDesktop, LockKeyhole as IconLock } from "lucide-react";

import {
  KeyStatusTag,
  ManagementError,
  ManagementPageHeader,
  ManagementSummary,
} from "../../components/ManagementPage";
import { deriveClientHealth } from "../clients/clientHealth";
import { listAdminClients } from "./api";
import type {
  AdminClientHeartbeatRecord,
  AdminClientKeyUsage,
  AdminClientOwner,
  AdminClientsSnapshot,
  ApiKeyRecord,
} from "./types";

type OnlineFilter = "all" | "online" | "offline";
const PAGE_SIZE = 20;

export interface AdminClientFilters {
  search: string;
  clientType: string;
  online: OnlineFilter;
  userId: string;
}

interface TargetRecord {
  character_name?: string;
  client_id?: string;
  last_error?: string;
  monitoring?: boolean;
  runtime_status?: string;
  source_instance?: string;
  system_name?: string;
  window_title?: string;
}

const EMPTY_SNAPSHOT: AdminClientsSnapshot = {
  clients: { count: 0, heartbeats: [] },
  keys: [],
};

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object"
    ? value as Record<string, unknown>
    : {};
}

function clientOwner(client: AdminClientHeartbeatRecord): AdminClientOwner | undefined {
  return client.owner || undefined;
}

function clientKey(client: AdminClientHeartbeatRecord): ApiKeyRecord | undefined {
  return client.key || undefined;
}

function ownerName(owner: AdminClientOwner | undefined, fallback = ""): string {
  if (!owner) return fallback || "未关联用户";
  return owner.display_name || owner.username || owner.user_id;
}

function keyName(key: ApiKeyRecord | undefined): string {
  return key?.name || "未关联密钥";
}

function keyPrefix(key: ApiKeyRecord | undefined): string {
  return key?.key_prefix || "";
}

function clientTargets(client: AdminClientHeartbeatRecord): TargetRecord[] {
  const targets = client.details?.targets;
  if (!Array.isArray(targets)) return [];
  return targets
    .map((target) => asRecord(target) as TargetRecord)
    .filter((target) => Object.keys(target).length > 0);
}

function targetLabel(target: TargetRecord): string {
  const identity = String(
    target.character_name
    || target.source_instance
    || target.window_title
    || target.client_id
    || "未命名目标",
  );
  const system = String(target.system_name || "未知星系");
  return `${identity} · ${system}`;
}

function clientSearchText(client: AdminClientHeartbeatRecord): string {
  const owner = clientOwner(client);
  const key = clientKey(client);
  const details = client.details || {};
  return [
    client.client_id,
    client.label,
    client.client_type,
    client.status,
    owner?.user_id,
    owner?.username,
    owner?.display_name,
    client.user_id,
    key?.name,
    key?.key_prefix,
    client.api_key_id,
    client.remote_ip,
    details.client_version,
    details.host,
    details.last_action,
    details.last_error,
    ...clientTargets(client).map(targetLabel),
  ].join(" ").toLocaleLowerCase();
}

export function filterAdminClients(
  clients: AdminClientHeartbeatRecord[],
  filters: AdminClientFilters,
): AdminClientHeartbeatRecord[] {
  const search = filters.search.trim().toLocaleLowerCase();
  return clients.filter((client) => {
    if (filters.clientType !== "all" && client.client_type !== filters.clientType) {
      return false;
    }
    if (filters.online === "online" && client.online !== true) return false;
    if (filters.online === "offline" && client.online === true) return false;
    const owner = clientOwner(client);
    const userId = owner?.user_id || client.user_id || "";
    if (filters.userId !== "all" && userId !== filters.userId) return false;
    return !search || clientSearchText(client).includes(search);
  });
}

function formatDate(value: unknown): string {
  const text = String(value || "").trim();
  if (!text) return "从未";
  const date = new Date(text);
  return Number.isNaN(date.getTime())
    ? text
    : date.toLocaleString("zh-CN", { hour12: false });
}

function clientTypeLabel(value: unknown): string {
  const type = String(value || "client");
  return {
    detector_client: "监控端",
    alert_client: "预警端",
    channel_client: "频道端",
    integration_client: "集成端",
  }[type] || type;
}

function keyTypeLabel(value: ApiKeyRecord["key_type"]): string {
  return {
    desktop: "设备密钥",
    local_client: "独立版客户端密钥",
    seat: "SeAT 客户端密钥",
    service_readonly: "只读服务密钥",
  }[value];
}

function ClientStateTag({ client }: { client: AdminClientHeartbeatRecord }) {
  const health = deriveClientHealth(client).state;
  if (health === "warning") return <Tag color="red">异常</Tag>;
  if (client.online === true) return <Tag color="green">在线</Tag>;
  if (health === "stopped") return <Tag>已停止</Tag>;
  return <Tag color="orange">离线</Tag>;
}

function ClientRows({
  clients,
  loading,
  onOpen,
}: {
  clients: AdminClientHeartbeatRecord[];
  loading: boolean;
  onOpen: (client: AdminClientHeartbeatRecord) => void;
}) {
  return (
    <Table<AdminClientHeartbeatRecord> className="admin-record-table" data={clients} rowKey="client_id"
      loading={loading} noDataElement="没有符合筛选条件的客户端" pagination={false}
      columns={[
        { title: "客户端", render: (_, client) => {
          const name = client.label || client.client_id;
          return <button type="button" className="console-data-link" aria-label={`查看 ${name}`}
            onClick={() => onOpen(client)}>{name}</button>;
        } },
        { title: "所属用户", render: (_, client) => ownerName(clientOwner(client), client.user_id) },
        { title: "状态", render: (_, client) => <ClientStateTag client={client} /> },
      ]}
    />
  );
}

function linkedClientCount(usage: AdminClientKeyUsage): number {
  const clientCount = Number(usage.client_count);
  if (Number.isFinite(clientCount)) return clientCount;
  if (Array.isArray(usage.linked_clients)) return usage.linked_clients.length;
  const value = Number(usage.linked_clients || 0);
  return Number.isFinite(value) ? value : 0;
}

function lastClientLabel(value: AdminClientKeyUsage["last_client"]): string {
  if (!value) return "无";
  if (typeof value === "string") return value;
  return value.label || value.client_id || "无";
}

function keySearchText(usage: AdminClientKeyUsage): string {
  return [
    usage.key.name,
    usage.key.key_prefix,
    usage.key.key_type,
    usage.key.status,
    usage.owner?.display_name,
    usage.owner?.username,
    usage.owner?.user_id,
    lastClientLabel(usage.last_client),
    usage.last_ip,
  ].join(" ").toLocaleLowerCase();
}

function KeyRows({ keys, loading, onOpen }: {
  keys: AdminClientKeyUsage[];
  loading: boolean;
  onOpen: (id: string) => void;
}) {
  return (
    <Table<AdminClientKeyUsage> className="admin-record-table" data={keys} rowKey={(usage) => usage.key.key_id}
      loading={loading} noDataElement="没有符合筛选条件的密钥" pagination={false}
      columns={[
        { title: "密钥", render: (_, { key }) => (
          <button type="button" className="console-data-link" aria-label={`查看 ${key.name || key.key_id}`}
            onClick={() => onOpen(key.key_id)}>{key.name || key.key_id}</button>
        ) },
        { title: "在线 / 关联", render: (_, usage) => `${usage.online_count ?? 0} / ${linkedClientCount(usage)}` },
        { title: "状态", render: (_, usage) => <KeyStatusTag status={usage.key.status} /> },
      ]}
    />
  );
}

export function AdminClientsPage() {
  const [snapshot, setSnapshot] = useState<AdminClientsSnapshot>(EMPTY_SNAPSHOT);
  const [selectedClientId, setSelectedClientId] = useState<string>();
  const [selectedKeyId, setSelectedKeyId] = useState<string>();
  const [search, setSearch] = useState("");
  const [clientType, setClientType] = useState("all");
  const [online, setOnline] = useState<OnlineFilter>("all");
  const [userId, setUserId] = useState("all");
  const [clientPage, setClientPage] = useState(1);
  const [keySearch, setKeySearch] = useState("");
  const [keyStatus, setKeyStatus] = useState("all");
  const [keyPage, setKeyPage] = useState(1);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const load = useCallback(async (background = false) => {
    if (!background) setLoading(true);
    setError("");
    try {
      const next = await listAdminClients();
      setSnapshot({
        clients: next.clients || EMPTY_SNAPSHOT.clients,
        keys: Array.isArray(next.keys) ? next.keys : [],
      });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "客户端管理数据加载失败");
    } finally {
      if (!background) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const refreshTimer = window.setInterval(() => { void load(true); }, 15_000);
    return () => window.clearInterval(refreshTimer);
  }, [load]);

  const clients = snapshot.clients?.heartbeats || [];
  const selectedClient = clients.find((client) => client.client_id === selectedClientId);
  const selectedKey = snapshot.keys.find(({ key }) => key.key_id === selectedKeyId);
  const filteredClients = useMemo(
    () => filterAdminClients(clients, { search, clientType, online, userId }),
    [clientType, clients, online, search, userId],
  );
  const filteredKeys = useMemo(() => {
    const query = keySearch.trim().toLocaleLowerCase();
    return snapshot.keys.filter((usage) => (
      (keyStatus === "all" || usage.key.status === keyStatus)
      && (!query || keySearchText(usage).includes(query))
    ));
  }, [keySearch, keyStatus, snapshot.keys]);
  const activeClientPage = Math.min(clientPage, Math.max(1, Math.ceil(filteredClients.length / PAGE_SIZE)));
  const activeKeyPage = Math.min(keyPage, Math.max(1, Math.ceil(filteredKeys.length / PAGE_SIZE)));
  const visibleClients = filteredClients.slice(
    (activeClientPage - 1) * PAGE_SIZE,
    activeClientPage * PAGE_SIZE,
  );
  const visibleKeys = filteredKeys.slice(
    (activeKeyPage - 1) * PAGE_SIZE,
    activeKeyPage * PAGE_SIZE,
  );

  useEffect(() => { setClientPage(1); }, [clientType, online, search, userId]);
  useEffect(() => { setKeyPage(1); }, [keySearch, keyStatus]);

  const clientTypes = Array.from(new Set(clients.map((client) => client.client_type || "client")));
  const userOptions = Array.from(new Map(clients.map((client) => {
    const owner = clientOwner(client);
    const id = owner?.user_id || client.user_id || "";
    return [id, { id, label: ownerName(owner, id) }] as const;
  }).filter(([id]) => Boolean(id))).values());
  const onlineCount = clients.filter((client) => client.online === true).length;
  const exceptionCount = clients.filter((client) => deriveClientHealth(client).isException).length;
  const targetCount = clients.reduce((total, client) => total + clientTargets(client).length, 0);

  const detailItems = selectedClient ? (() => {
    const owner = clientOwner(selectedClient);
    const key = clientKey(selectedClient);
    const targets = clientTargets(selectedClient);
    const reportedTargets = Number(selectedClient.details?.target_count);
    return [
      { label: "客户端 ID", value: <code>{selectedClient.client_id}</code> },
      { label: "类型", value: clientTypeLabel(selectedClient.client_type) },
      { label: "所属用户", value: ownerName(owner, selectedClient.user_id) },
      { label: "使用密钥", value: `${keyName(key)}${keyPrefix(key) ? ` · ${keyPrefix(key)}...` : ""}` },
      { label: "版本 / 主机", value: `${String(selectedClient.details?.client_version || "未知版本")} / ${String(selectedClient.details?.host || "未知主机")}` },
      { label: "状态", value: <ClientStateTag client={selectedClient} /> },
      { label: "最后动作", value: String(selectedClient.details?.last_action || "暂无") },
      { label: "最后异常", value: String(selectedClient.details?.last_error || "无") },
      { label: "最后心跳", value: formatDate(selectedClient.seen_at) },
      { label: "来源 IP", value: selectedClient.remote_ip || "未记录" },
      {
        label: "监控目标",
        value: targets.length ? (
          <Space direction="vertical" size={4}>
            {targets.map((target, index) => (
              <span className="admin-client-drawer-target" key={`${target.client_id || target.character_name || "target"}-${index}`}>
                <strong>{targetLabel(target)}</strong>
                <small>{target.runtime_status || (target.monitoring === false ? "未监控" : "监控中")}{target.last_error ? ` · ${target.last_error}` : ""}</small>
              </span>
            ))}
          </Space>
        ) : reportedTargets > 0 ? `${reportedTargets} 个` : "无",
      },
    ];
  })() : [];

  return (
    <div className="admin-shell admin-clients-page">
      <ManagementPageHeader loading={loading} refreshLabel="刷新客户端" title="客户端管理" onRefresh={() => void load()} />
      <ManagementError error={error} />
      <div className="client-availability" aria-label="客户端状态">
        <span>当前在线 <strong>{onlineCount}</strong> / {clients.length}</span>
        <span data-alert={exceptionCount > 0}>异常客户端 <strong>{exceptionCount}</strong></span>
      </div>
      <Card className="ui-management-card admin-clients-card">
        <Tabs.Root defaultValue="clients">
          <Tabs.List aria-label="客户端管理分类">
            <Tabs.Trigger value="clients"><Space><IconDesktop size={16} />客户端实例</Space></Tabs.Trigger>
            <Tabs.Trigger value="keys"><Space><IconLock size={16} />密钥使用</Space></Tabs.Trigger>
          </Tabs.List>
          <Tabs.Content value="clients">
            <div className="admin-client-toolbar" aria-label="客户端筛选">
              <Input.Search aria-label="搜索客户端" allowClear placeholder="搜索客户端、用户、密钥、主机或目标" value={search} onChange={setSearch} />
              <Select label="客户端类型" value={clientType} onValueChange={setClientType}
                options={[{ value: "all", label: "全部类型" }, ...clientTypes.map((value) => ({ value, label: clientTypeLabel(value) }))]} />
              <Select label="在线状态" value={online} onValueChange={(value) => setOnline(value as OnlineFilter)}
                options={[{ value: "all", label: "全部状态" }, { value: "online", label: "在线" }, { value: "offline", label: "离线" }]} />
              <Select label="所属用户" value={userId} onValueChange={setUserId}
                options={[{ value: "all", label: "全部用户" }, ...userOptions.map(({ id, label }) => ({ value: id, label }))]} />
              <Typography.Text type="secondary">{filteredClients.length} / {clients.length} 个实例</Typography.Text>
            </div>
            <ClientRows clients={visibleClients} loading={loading} onOpen={(client) => setSelectedClientId(client.client_id)} />
            {filteredClients.length > PAGE_SIZE ? (
              <Pagination
                className="admin-client-pagination"
                current={activeClientPage}
                pageSize={PAGE_SIZE}
                total={filteredClients.length}
                onChange={setClientPage}
              />
            ) : null}
          </Tabs.Content>
          <Tabs.Content value="keys">
            <div className="admin-client-toolbar admin-key-toolbar" aria-label="密钥筛选">
              <Input.Search aria-label="搜索密钥使用" allowClear placeholder="搜索密钥、用户、客户端或来源 IP" value={keySearch} onChange={setKeySearch} />
              <Select label="密钥状态" value={keyStatus} onValueChange={setKeyStatus}
                options={[{ value: "all", label: "全部状态" }, { value: "active", label: "有效" }, { value: "revoked", label: "已吊销" }]} />
              <Typography.Text type="secondary">{filteredKeys.length} / {snapshot.keys.length} 个密钥</Typography.Text>
            </div>
            <KeyRows keys={visibleKeys} loading={loading} onOpen={setSelectedKeyId} />
            {filteredKeys.length > PAGE_SIZE ? (
              <Pagination
                className="admin-client-pagination"
                current={activeKeyPage}
                pageSize={PAGE_SIZE}
                total={filteredKeys.length}
                onChange={setKeyPage}
              />
            ) : null}
          </Tabs.Content>
        </Tabs.Root>
      </Card>
      <details className="console-fold">
        <summary><span className="fold-title">客户端统计</span></summary>
        <ManagementSummary ariaLabel="客户端管理摘要" items={[
          { label: "客户端实例", value: clients.length },
          { label: "监控目标", value: targetCount },
        ]} />
      </details>

      <Drawer
        className="management-drawer admin-client-drawer"
        footer={null}
        title={selectedClient ? selectedClient.label || "客户端详情" : "客户端详情"}
        open={Boolean(selectedClient)}
        width={580}
        onClose={() => setSelectedClientId(undefined)}
      >
        {selectedClient ? <Descriptions border column={1} data={detailItems} size="small" /> : null}
      </Drawer>
      <Drawer className="management-drawer admin-client-drawer" label="密钥使用详情"
        title={selectedKey?.key.name || "密钥使用详情"} open={Boolean(selectedKey)}
        onClose={() => setSelectedKeyId(undefined)} width={520}>
        {selectedKey && <Descriptions border column={1} size="small" data={[
          { label: "密钥前缀", value: selectedKey.key.key_prefix || "—" },
          { label: "所属用户", value: ownerName(selectedKey.owner, selectedKey.key.user_id) },
          { label: "用户名", value: selectedKey.owner?.username || "—" },
          { label: "类型", value: keyTypeLabel(selectedKey.key.key_type) },
          { label: "状态", value: <KeyStatusTag status={selectedKey.key.status} /> },
          { label: "在线 / 关联", value: `${selectedKey.online_count ?? 0} / ${linkedClientCount(selectedKey)}` },
          { label: "最后使用", value: formatDate(selectedKey.key.last_used_at) },
          { label: "最后来源", value: lastClientLabel(selectedKey.last_client) },
          { label: "来源 IP", value: selectedKey.last_ip || "未记录" },
        ]} />}
      </Drawer>
    </div>
  );
}
