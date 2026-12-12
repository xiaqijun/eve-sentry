import {
  AlertDescription,
  Badge,
  Button,
  Card,
  Empty,
  InlineAlert as Alert,
  Input,
  Pagination,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectRoot,
  SelectTrigger,
  SelectValue,
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  Spin,
  Table,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Tag,
} from "@/components/ui";
import "@/components/records.css";
import "./admin-client-details.css";
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { useRecordPage, useRecordPageSize } from "@/components/useRecordPagination";
import { SnapshotTime } from "../dashboard/QuickIntelLinks";
import { accountName, isSeatAccount } from "./accountName";

import { ChevronDown, ChevronRight, CircleAlert, Monitor as IconDesktop } from "lucide-react";

import {
  ManagementError,
  ManagementPageHeader,
  ManagementSummary,
} from "../../components/ManagementPage";
import { deriveClientHealth } from "../clients/clientHealth";
import { useDesktopWindow } from "../shell/WindowToolbar";
import { listAdminClients } from "./api";
import { adminClientDeviceId, groupAdminClientDevices, type AdminClientDevice } from "./adminClientDevices";
import type { AdminClientHeartbeatRecord, AdminClientOwner } from "./types";

type OnlineFilter = "all" | "online" | "offline";

const CLIENT_TYPE_LABELS = new Map([
  ["detector_client", "监控端"],
  ["alert_client", "预警端"],
  ["channel_client", "频道端"],
  ["integration_client", "集成端"],
  ["client", "未分类"],
]);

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

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object"
    ? value as Record<string, unknown>
    : {};
}

function clientOwner(client: AdminClientHeartbeatRecord): AdminClientOwner | undefined {
  return client.owner || undefined;
}

function ownerName(owner: AdminClientOwner | undefined, fallback = ""): string {
  if (!owner) return fallback || "未关联用户";
  if (isSeatAccount(owner.user_id)) return accountName(owner);
  return owner.display_name || owner.username || owner.user_id;
}

function clientTargets(client: AdminClientHeartbeatRecord): TargetRecord[] {
  const targets = client.details?.targets;
  if (!Array.isArray(targets)) return [];
  return targets
    .map((target) => asRecord(target) as TargetRecord)
    .filter((target) => Object.keys(target).length > 0);
}

function targetName(target: TargetRecord): string {
  return String(
    target.character_name
    || target.source_instance
    || target.window_title
    || target.client_id
    || "未命名目标",
  );
}

function targetLabel(target: TargetRecord): string {
  return `${targetName(target)} · ${target.system_name || "未知星系"}`;
}

function clientSearchText(client: AdminClientHeartbeatRecord): string {
  const owner = clientOwner(client);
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
    client.remote_ip,
    details.client_version,
    details.host,
    details.last_action,
    details.last_error,
    ...clientTargets(client).map(targetLabel),
  ].join(" ").toLocaleLowerCase();
}

function managementClientHealth(client: AdminClientHeartbeatRecord) {
  const isOnline = client.health_status ? client.health_status === "online" : client.online === true;
  const health = deriveClientHealth({ ...client, online: isOnline });
  if (health.state === "stopped") return { ...health, isOnline: false };
  if (client.health_status === "degraded") {
    return { state: "degraded" as const, isException: true, isOnline: false };
  }

  const status = String(client.status || client.details?.status || "").trim().toLowerCase();
  const idleOffline = health.state === "offline_recent" && status === "idle";
  // An idle client can disconnect normally. Keep failures it actually reported.
  const isException = idleOffline
    ? deriveClientHealth({ ...client, online: true }).isException
    : health.isException;
  return { ...health, isException, isOnline };
}

export function filterAdminClients(
  clients: AdminClientHeartbeatRecord[],
  filters: AdminClientFilters,
): AdminClientHeartbeatRecord[] {
  const search = filters.search.trim().toLocaleLowerCase();
  return clients.filter((client) => {
    if (filters.clientType !== "all" && (client.client_type || "client") !== filters.clientType) {
      return false;
    }
    if (filters.online !== "all") {
      const { state, isOnline } = managementClientHealth(client);
      if (state === "degraded" || isOnline !== (filters.online === "online")) return false;
    }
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
  return CLIENT_TYPE_LABELS.get(type) ?? type;
}

function ClientTypeBadge({ type }: { type?: string }) {
  const label = clientTypeLabel(type);
  return <Badge variant={type === "detector_client" ? "secondary" : "outline"} className="client-type-badge" title={label}>
    <span className="truncate">{label}</span>
  </Badge>;
}

function managementDeviceHealth(device: AdminClientDevice): ReturnType<typeof managementClientHealth> {
  const roles = device.clients.map(managementClientHealth);
  const online = roles.find((role) => role.isOnline);
  const failure = roles.find((role) => role.isException && role.state !== "degraded");
  if (online && failure) return { state: "warning", isOnline: true, isException: true, isRelevant: true };

  const state = failure ?? roles.find((role) => role.state === "degraded") ?? online ?? roles[0];
  return { ...state, isOnline: Boolean(online) };
}

function ClientStateTag({ health }: { health: ReturnType<typeof managementClientHealth> }) {
  const { state, isOnline, isException } = health;
  if (state === "stopped") return <Tag>已停止</Tag>;
  if (state === "degraded") return <Tag color="orange"><span title="心跳延迟">延迟</span></Tag>;
  if (state === "warning") return <Tag color="red">异常</Tag>;
  if (isOnline) return <Tag color="green">在线</Tag>;
  return <Tag color={isException ? "orange" : undefined}>离线</Tag>;
}

function ClientRows({
  devices,
  loading,
  selectedDeviceId,
  sheetId,
  onOpen,
}: {
  devices: AdminClientDevice[];
  loading: boolean;
  selectedDeviceId?: string;
  sheetId: string;
  onOpen: (id: string, trigger: HTMLButtonElement) => void;
}) {
  return (
    <Table<AdminClientDevice> className="admin-record-table client-record-table workspace-data-table" data={devices} rowKey="id"
      loading={loading} noDataElement="没有符合筛选条件的客户端" pagination={false}
      columns={[
        { title: "客户端", width: "var(--client-name-width)", render: (_, device) => {
          const expanded = selectedDeviceId === device.id;
          return <div className="record-row-primary">
            <Button type="button" variant="ghost" size="sm" className="client-row-button" aria-label={"查看 " + device.name}
              aria-haspopup="dialog" aria-expanded={expanded} aria-controls={expanded ? sheetId : undefined}
              onClick={event => onOpen(device.detailId ?? device.clients[0].client_id, event.currentTarget)}>
              <span className="record-glyph" aria-hidden="true"><IconDesktop size={16} /></span>
              <span className="client-row-name" title={device.name}>{device.name}</span>
              <ChevronRight aria-hidden="true" className="client-row-chevron" />
            </Button>
            <div className="client-row-time"><SnapshotTime value={device.clients[0].seen_at} now={Date.now()} /></div>
          </div>;
        } },
        { title: "类型", width: "var(--client-types-width)", render: (_, device) => <div className="client-type-list">
          {Array.from(new Set(device.clients.map((client) => client.client_type || "client"))).map((type) => (
            <ClientTypeBadge key={type} type={type} />
          ))}
        </div> },
        { title: "用户", width: "var(--client-owner-width)", render: (_, device) => {
          const client = device.clients[0];
          const owner = clientOwner(client);
          const label = (owner && accountName(owner)) || ownerName(owner, client.user_id);
          return <span className="block truncate" title={label}>{label}</span>;
        } },
        { title: "版本", width: "var(--inventory-context-width)", render: (_, device) => {
          const reported = device.clients[0].details?.client_version;
          const version = typeof reported === "string" ? reported.trim() : "";
          return version ? <span className="block truncate tabular-nums" title={version}>{version}</span> : "—";
        } },
        { title: "状态", width: "var(--client-status-width)", render: (_, device) => <ClientStateTag health={managementDeviceHealth(device)} /> },
        { title: "最近心跳", width: "var(--client-heartbeat-width)", render: (_, device) => <SnapshotTime value={device.clients[0].seen_at} now={Date.now()} /> },
      ]}
    />
  );
}

function ClientDetails({ client }: { client: AdminClientHeartbeatRecord }) {
  const details = client.details;
  const targets = clientTargets(client);
  const reportedTargets = Number(details?.target_count);
  const targetCount = targets.length || (reportedTargets > 0 ? reportedTargets : 0);
  const lastError = String(details?.last_error || "").trim();

  const showTargets = client.client_type === "detector_client" || targetCount > 0;

  return <>
    <dl className="client-detail-facts">
      <div><dt>所属账号</dt><dd>{ownerName(clientOwner(client), client.user_id)}</dd></div>
      <div><dt>最近心跳</dt><dd><time dateTime={client.seen_at || undefined}>{formatDate(client.seen_at)}</time></dd></div>
      <div><dt>主机</dt><dd>{details?.host || "未知主机"}</dd></div>
      <div><dt>版本</dt><dd>{details?.client_version || "未知版本"}</dd></div>
    </dl>
    {lastError && <Alert className="client-detail-error" variant="destructive" role="note">
      <CircleAlert aria-hidden="true" />
      <AlertDescription><strong className="block">最近异常</strong>{lastError}</AlertDescription>
    </Alert>}
    {showTargets && <section className="client-detail-section" aria-labelledby="client-monitoring-title">
      <h3 id="client-monitoring-title">监控目标 <Badge variant="secondary">{targetCount}</Badge></h3>
      {targets.length > 0 ? <ul className="client-detail-targets">
        {targets.map((target, index) => {
          const state = String(target.runtime_status || (target.monitoring === false ? "未监控" : "监控中"));
          return <li key={`${target.client_id || target.character_name || "target"}-${index}`}>
            <strong className="client-target-name">{targetName(target)}</strong>
            <small className="client-target-system">{target.system_name || "未知星系"}</small>
            <span className="client-target-state" title={state}>
              <Tag color={target.last_error ? "red" : target.monitoring === true ? "green" : undefined}>{state}</Tag>
            </span>
            {target.last_error && <small className="client-detail-target-error">{String(target.last_error)}</small>}
          </li>;
        })}
      </ul> : <Empty description={targetCount ? "暂无目标详情" : "暂无监控目标"} />}
    </section>}
    <details className="client-detail-technical">
      <summary>技术信息 <ChevronDown size={16} aria-hidden="true" /></summary>
      <dl>
        <dt>客户端 ID</dt><dd><code>{client.client_id}</code></dd>
        <dt>来源 IP</dt><dd>{client.remote_ip || "未记录"}</dd>
        <dt>最后动作</dt><dd>{details?.last_action || "暂无"}</dd>
      </dl>
    </details>
  </>;
}

function ClientFilter({
  label,
  summary,
  value,
  options,
  onValueChange,
}: {
  label: string;
  summary: string;
  value: string;
  options: { value: string; label: string }[];
  onValueChange: (value: string) => void;
}) {
  const selected = options.find((option) => option.value === value);
  const display = selected?.value === "all" ? summary : selected?.label;
  return (
    <SelectRoot value={selected?.value ?? ""} onValueChange={onValueChange}>
      <SelectTrigger className="ui-select-trigger client-list-filter" aria-label={label}
        data-filtered={selected && selected.value !== "all" ? "" : undefined}>
        <SelectValue placeholder={summary}>{display}</SelectValue>
      </SelectTrigger>
      <SelectContent className="ui-select-content client-list-filter-menu" position="popper"
        align="end" sideOffset={6} collisionPadding={12}>
        <SelectGroup>
          {options.map((option) => (
            <SelectItem key={option.value} value={option.value} className="ui-select-item">{option.label}</SelectItem>
          ))}
        </SelectGroup>
      </SelectContent>
    </SelectRoot>
  );
}

export function AdminClientsPage() {
  const [clients, setClients] = useState<AdminClientHeartbeatRecord[]>([]);
  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const detailId = searchParams.get("client");
  const desktop = useDesktopWindow();
  const sheetId = useId();
  const [tableRegion, setTableRegion] = useState<HTMLDivElement | null>(null);
  const detailTrigger = useRef<HTMLButtonElement>(null);
  const [search, setSearch] = useState("");
  const [clientType, setClientType] = useState("all");
  const [online, setOnline] = useState<OnlineFilter>("all");
  const [userId, setUserId] = useState("all");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const load = useCallback(async (background = false) => {
    if (!background) setLoading(true);
    setError("");
    try {
      const next = await listAdminClients();
      setClients(next.clients?.heartbeats ?? []);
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

  const devices = useMemo(() => groupAdminClientDevices(clients), [clients]);
  const filteredDevices = useMemo(() => {
    const matchingIds = new Set(
      filterAdminClients(clients, { search, clientType, online, userId }).map((client) => client.client_id),
    );
    return devices.flatMap((device) => {
      const matching = device.clients.filter((client) => matchingIds.has(client.client_id));
      return matching.length ? [{ ...device, clients: matching }] : [];
    });
  }, [clientType, clients, devices, online, search, userId]);
  const { browser, pageSize } = useRecordPageSize(filteredDevices.length);
  const devicePages = useRecordPage(filteredDevices, pageSize);

  useEffect(() => { devicePages.resetPage(); }, [clientType, online, search, userId, devicePages.resetPage]);
  const selectedRecord = detailId ? clients.find((client) => client.client_id === detailId) : undefined;
  const selectedDeviceId = selectedRecord ? adminClientDeviceId(selectedRecord) : detailId ?? undefined;
  const selectedDevice = devices.find((device) => device.id === selectedDeviceId);
  const selectedClient = selectedDevice?.clients.find((client) => client.client_id === detailId)
    ?? selectedDevice?.clients[0];
  const hasMultipleRoles = (selectedDevice?.clients.length ?? 0) > 1;
  const openClient = (id: string, trigger: HTMLButtonElement | null) => {
    detailTrigger.current = trigger;
    if (id === detailId) return;
    const next = new URLSearchParams(searchParams);
    next.set("client", id);
    setSearchParams(next, {
      replace: Boolean(detailId),
      state: detailId ? location.state : { fromClientList: true },
      preventScrollReset: true,
    });
  };

  const closeDetails = () => {
    if (location.state?.fromClientList) {
      void navigate(-1);
      return;
    }
    const next = new URLSearchParams(searchParams);
    next.delete("client");
    setSearchParams(next, { replace: true, preventScrollReset: true });
  };

  const clientTypes = Array.from(new Set(clients.map((client) => client.client_type || "client")));
  const userOptions = Array.from(new Map(clients.map((client) => {
    const owner = clientOwner(client);
    const id = owner?.user_id || client.user_id || "";
    return [id, { id, label: ownerName(owner, id) }] as const;
  }).filter(([id]) => Boolean(id))).values());
  const health = devices.map(managementDeviceHealth);
  const onlineCount = health.filter((item) => item.isOnline).length;
  const exceptionCount = health.filter((item) => item.isException).length;
  const targetCount = clients.reduce((total, client) => total + clientTargets(client).length, 0);

  return (
    <div className="admin-shell admin-clients-page record-workspace">
      <ManagementPageHeader loading={loading} refreshLabel="刷新客户端" title="客户端管理" onRefresh={() => void load()} />
      <ManagementError error={error} />
      <div className="record-layout">
        <div className="record-browser" ref={browser}>
          <Card className="ui-management-card admin-clients-card collection-panel workspace-panel workspace-panel-flush">
            <div className="collection-command collection-overview client-list-toolbar workspace-controls">
              <ManagementSummary ariaLabel="客户端状态" items={[
                { label: "在线", value: onlineCount },
                { label: "异常", value: exceptionCount },
                { label: "监控目标", value: targetCount },
              ]} />
              <div className="client-list-tools" role="group" aria-label="客户端筛选">
                <Input.Search aria-label="搜索客户端" allowClear placeholder="搜索" value={search} onChange={setSearch} />
                <div className="client-list-filter-group">
                  <ClientFilter label="客户端类型" summary="类型" value={clientType} onValueChange={setClientType}
                    options={[{ value: "all", label: "全部类型" }, ...clientTypes.map((value) => ({ value, label: clientTypeLabel(value) }))]} />
                  <ClientFilter label="在线状态" summary="状态" value={online} onValueChange={(value) => setOnline(value as OnlineFilter)}
                    options={[{ value: "all", label: "全部状态" }, { value: "online", label: "在线" }, { value: "offline", label: "离线" }]} />
                  <ClientFilter label="所属用户" summary="用户" value={userId} onValueChange={setUserId}
                    options={[{ value: "all", label: "全部用户" }, ...userOptions.map(({ id, label }) => ({ value: id, label }))]} />
                </div>
              </div>
            </div>
            <div className="client-list-body" ref={setTableRegion}>
              <ClientRows devices={devicePages.rows} loading={loading} selectedDeviceId={selectedDeviceId} sheetId={sheetId} onOpen={openClient} />
            </div>
            <footer className="client-list-footer">
              <span>{filteredDevices.length} / {devices.length} 台设备</span>
              {filteredDevices.length > pageSize && <Pagination
                className="client-list-pagination"
                current={devicePages.page}
                pageSize={pageSize}
                total={filteredDevices.length}
                onChange={devicePages.setPage}
              />}
            </footer>
          </Card>
        </div>
      </div>
      <Sheet open={Boolean(detailId) && (!desktop || tableRegion !== null)} modal={!desktop} onOpenChange={open => { if (!open) closeDetails(); }}>
        <SheetContent
          id={sheetId}
          container={desktop ? tableRegion : undefined}
          side={desktop ? "right" : "bottom"}
          className="client-detail-sheet"
          overlayClassName="client-detail-overlay"
          aria-describedby={undefined}
          onInteractOutside={event => { if (desktop) event.preventDefault(); }}
          onCloseAutoFocus={event => {
            event.preventDefault();
            const trigger = detailTrigger.current;
            const fallback = browser.current?.querySelector<HTMLInputElement>('input[aria-label="搜索客户端"]');
            (trigger?.isConnected ? trigger : fallback)?.focus({ preventScroll: true });
          }}
        >
          <SheetHeader className="client-detail-header">
            <span className="client-detail-icon" aria-hidden="true"><IconDesktop size={20} /></span>
            <div className="client-detail-heading">
              <SheetTitle>{selectedDevice?.name || "客户端详情"}</SheetTitle>
              {selectedClient && <div className="client-detail-badges">
                {!hasMultipleRoles && <ClientTypeBadge type={selectedClient.client_type} />}
                <ClientStateTag health={managementClientHealth(selectedClient)} />
              </div>}
            </div>
          </SheetHeader>
          <div className="client-detail-body" key={selectedDeviceId ?? detailId}>
            {selectedClient && selectedDevice && hasMultipleRoles ? (
              <Tabs value={selectedClient.client_id} onValueChange={(id) => openClient(id, detailTrigger.current)}>
                <TabsList className="client-detail-role-tabs" aria-label="客户端类型">
                  {selectedDevice.clients.map((client) => <TabsTrigger key={client.client_id} value={client.client_id}>
                    {clientTypeLabel(client.client_type)}
                  </TabsTrigger>)}
                </TabsList>
                {selectedDevice.clients.map((client) => <TabsContent className="client-detail-role-content" key={client.client_id} value={client.client_id}>
                  {client.client_id === detailId && <ClientDetails client={client} />}
                </TabsContent>)}
              </Tabs>
            ) : selectedClient ? (
              <ClientDetails client={selectedClient} />
            ) : loading ? <Spin /> : <Empty description="未找到客户端" />}
          </div>
        </SheetContent>
      </Sheet>
    </div>
  );
}
