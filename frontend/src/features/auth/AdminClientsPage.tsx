import {
  AlertDescription,
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardSurface as MiraCard,
  Empty,
  InlineAlert as Alert,
  Input,
  Pagination,
  Select,
  Spin,
  Table,
  Tag,
  Typography,
} from "@/components/ui";
import "@/components/records.css";
import "./admin-client-details.css";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { useRecordPage, useRecordPageSize } from "@/components/useRecordPagination";
import { SnapshotTime } from "../dashboard/QuickIntelLinks";

import { ArrowLeft, ChevronDown, CircleAlert, Monitor as IconDesktop, SlidersHorizontal } from "lucide-react";

import {
  ManagementError,
  ManagementPageHeader,
  ManagementSummary,
} from "../../components/ManagementPage";
import { deriveClientHealth } from "../clients/clientHealth";
import { listAdminClients } from "./api";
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

export function filterAdminClients(
  clients: AdminClientHeartbeatRecord[],
  filters: AdminClientFilters,
): AdminClientHeartbeatRecord[] {
  const search = filters.search.trim().toLocaleLowerCase();
  return clients.filter((client) => {
    if (filters.clientType !== "all" && (client.client_type || "client") !== filters.clientType) {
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
  return CLIENT_TYPE_LABELS.get(type) ?? type;
}

function ClientTypeBadge({ type }: { type?: string }) {
  const label = clientTypeLabel(type);
  return <Badge variant={type === "detector_client" ? "secondary" : "outline"} className="client-type-badge" title={label}>
    <span className="truncate">{label}</span>
  </Badge>;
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
  onOpen: (id: string, trigger: HTMLButtonElement) => void;
}) {
  return (
    <Table<AdminClientHeartbeatRecord> className="admin-record-table client-record-table" data={clients} rowKey="client_id"
      loading={loading} noDataElement="没有符合筛选条件的客户端" pagination={false}
      columns={[
        { title: "客户端", render: (_, client) => {
          const name = client.label || client.client_id;
          return <button type="button" className="console-data-link client-detail-link" aria-label={`查看 ${name}`}
            onClick={event => onOpen(client.client_id, event.currentTarget)}>
            <span className="record-glyph" aria-hidden="true"><IconDesktop size={16} /></span><span>{name}</span>
          </button>;
        } },
        { title: "类型", render: (_, client) => <ClientTypeBadge type={client.client_type} /> },
        { title: "状态", render: (_, client) => <ClientStateTag client={client} /> },
        { title: "最近心跳", render: (_, client) => <SnapshotTime value={client.seen_at} now={Date.now()} /> },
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

  return <MiraCard className="client-profile-card gap-0 py-0">
    <CardHeader className="client-profile-header">
      <div className="client-profile-identity">
        <span className="client-profile-icon" aria-hidden="true"><IconDesktop size={23} /></span>
        <div className="client-profile-title">
          <h2 tabIndex={-1}>{client.label || client.client_id}</h2>
          <div className="client-profile-status">
            <ClientTypeBadge type={client.client_type} />
            <ClientStateTag client={client} />
          </div>
        </div>
      </div>
      <dl className="client-detail-facts">
        <div><dt>所属账号</dt><dd>{ownerName(clientOwner(client), client.user_id)}</dd></div>
        <div><dt>最近心跳</dt><dd><time dateTime={client.seen_at || undefined}>{formatDate(client.seen_at)}</time></dd></div>
        <div><dt>主机</dt><dd>{details?.host || "未知主机"}</dd></div>
        <div><dt>版本</dt><dd>{details?.client_version || "未知版本"}</dd></div>
      </dl>
    </CardHeader>
    <CardContent className="client-profile-content px-0">
      {lastError && <Alert className="client-detail-error" variant="destructive" role="note">
        <CircleAlert aria-hidden="true" />
        <AlertDescription><strong className="block">最近异常</strong>{lastError}</AlertDescription>
      </Alert>}
      {(client.client_type === "detector_client" || targetCount > 0) && <section className="client-detail-section">
        <h3>监控目标 <span>{targetCount}</span></h3>
        {targets.length > 0 ? <ul className="client-detail-targets">
          {targets.map((target, index) => {
            const state = String(target.runtime_status || (target.monitoring === false ? "未监控" : "监控中"));
            return <li key={`${target.client_id || target.character_name || "target"}-${index}`}>
              <div className="client-detail-target-identity">
                <strong>{targetName(target)}</strong>
                <small>{target.system_name || "未知星系"}</small>
              </div>
              <span className="client-detail-target-state" title={state}
                data-monitoring={target.monitoring === true && !target.last_error || undefined}>{state}</span>
              {target.last_error && <small className="client-detail-target-error">{String(target.last_error)}</small>}
            </li>;
          })}
        </ul> : <p className="client-detail-empty">{targetCount ? "暂无目标详情" : "暂无监控目标"}</p>}
      </section>}
      <details className="client-detail-technical">
        <summary>技术信息 <ChevronDown size={16} aria-hidden="true" /></summary>
        <dl>
          <dt>客户端 ID</dt><dd><code>{client.client_id}</code></dd>
          <dt>来源 IP</dt><dd>{client.remote_ip || "未记录"}</dd>
          <dt>最后动作</dt><dd>{details?.last_action || "暂无"}</dd>
        </dl>
      </details>
    </CardContent>
  </MiraCard>;
}

export function AdminClientsPage() {
  const [clients, setClients] = useState<AdminClientHeartbeatRecord[]>([]);
  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const detailId = searchParams.get("client");
  const detailView = useRef<HTMLElement>(null);
  const listPosition = useRef<{ trigger: HTMLButtonElement; tableTop: number; pageTop: number }>(null);
  const [search, setSearch] = useState("");
  const [clientType, setClientType] = useState("all");
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [online, setOnline] = useState<OnlineFilter>("all");
  const [userId, setUserId] = useState("all");
  const activeFilters = [clientType, online, userId].filter(value => value !== "all").length;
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

  const filteredClients = useMemo(
    () => filterAdminClients(clients, { search, clientType, online, userId }),
    [clientType, clients, online, search, userId],
  );
  const { browser, pageSize } = useRecordPageSize(filteredClients.length);
  const clientPages = useRecordPage(filteredClients, pageSize);

  useEffect(() => { clientPages.resetPage(); }, [clientType, online, search, userId, clientPages.resetPage]);
  const selectedClient = detailId ? clients.find(client => client.client_id === detailId) : undefined;
  useLayoutEffect(() => {
    const page = document.scrollingElement;
    if (detailId) {
      if (page) page.scrollTop = 0;
      const view = detailView.current;
      const heading = view?.querySelector<HTMLElement>("h2") ?? view?.querySelector<HTMLElement>(".client-profile-back");
      heading?.focus({ preventScroll: true });
      return;
    }

    const previous = listPosition.current;
    if (!previous) return;
    const viewport = browser.current?.querySelector(".ui-table-container");
    if (viewport) viewport.scrollTop = previous.tableTop;
    if (page) page.scrollTop = previous.pageTop;
    if (previous.trigger.isConnected) previous.trigger.focus({ preventScroll: true });
  }, [browser, detailId]);

  const openClient = (id: string, trigger: HTMLButtonElement) => {
    listPosition.current = {
      trigger,
      tableTop: trigger.closest(".ui-table-container")?.scrollTop ?? 0,
      pageTop: document.scrollingElement?.scrollTop ?? 0,
    };
    const next = new URLSearchParams(searchParams);
    next.set("client", id);
    setSearchParams(next, { state: { fromClientList: true }, preventScrollReset: true });
  };

  const returnToList = () => {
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
  const onlineCount = clients.filter((client) => client.online === true).length;
  const exceptionCount = clients.filter((client) => deriveClientHealth(client).isException).length;
  const targetCount = clients.reduce((total, client) => total + clientTargets(client).length, 0);

  return (
    <div className="admin-shell admin-clients-page record-workspace">
      <ManagementPageHeader loading={loading} refreshLabel="刷新客户端" title="客户端管理" onRefresh={() => void load()} />
      <ManagementError error={error} />
      {detailId && <section className="client-profile-view" ref={detailView} aria-label="客户端详情">
        <Button type="button" variant="outline" size="lg" className="client-profile-back" onClick={returnToList}>
          <ArrowLeft data-icon="inline-start" aria-hidden="true" />返回列表
        </Button>
        {selectedClient
          ? <ClientDetails key={detailId} client={selectedClient} />
          : <MiraCard className="client-profile-card">
              <CardContent>{loading ? <Spin /> : <Empty description="未找到客户端" />}</CardContent>
            </MiraCard>}
      </section>}
      <div className="record-layout" hidden={Boolean(detailId)}>
        <div className="record-browser" ref={browser}>
          <Card className="ui-management-card admin-clients-card collection-panel">
            <div className="collection-command">
              <div className="admin-client-toolbar record-client-tools grow" role="group" aria-label="客户端筛选">
                <Input.Search aria-label="搜索客户端" allowClear placeholder="搜索客户端" value={search} onChange={setSearch} />
                <Button size="sm" icon={<SlidersHorizontal size={15} />} aria-expanded={filtersOpen}
                  aria-controls="client-filter-options" onClick={() => setFiltersOpen(!filtersOpen)}>
                  筛选{activeFilters > 0 ? `（${activeFilters}）` : ""}
                </Button>
                <Typography.Text type="secondary">{filteredClients.length} / {clients.length} 个实例</Typography.Text>
              </div>
            </div>
            <div className="record-filter-options" id="client-filter-options" hidden={!filtersOpen}>
              <Select label="客户端类型" value={clientType} onValueChange={setClientType}
                options={[{ value: "all", label: "全部类型" }, ...clientTypes.map((value) => ({ value, label: clientTypeLabel(value) }))]} />
              <Select label="在线状态" value={online} onValueChange={(value) => setOnline(value as OnlineFilter)}
                options={[{ value: "all", label: "全部状态" }, { value: "online", label: "在线" }, { value: "offline", label: "离线" }]} />
              <Select label="所属用户" value={userId} onValueChange={setUserId}
                options={[{ value: "all", label: "全部用户" }, ...userOptions.map(({ id, label }) => ({ value: id, label }))]} />
            </div>
            <ClientRows clients={clientPages.rows} loading={loading} onOpen={openClient} />
            {filteredClients.length > pageSize ? (
              <Pagination
                className="admin-client-pagination"
                current={clientPages.page}
                pageSize={pageSize}
                total={filteredClients.length}
                onChange={clientPages.setPage}
              />
            ) : null}
          </Card>
          <div className="client-availability" aria-label="客户端状态">
            <span>当前在线 <strong>{onlineCount}</strong> / {clients.length}</span>
            <span data-alert={exceptionCount > 0}>异常客户端 <strong>{exceptionCount}</strong></span>
          </div>
          <details className="console-fold">
            <summary><span className="fold-title">客户端统计</span></summary>
            <ManagementSummary ariaLabel="客户端管理摘要" items={[
              { label: "客户端实例", value: clients.length },
              { label: "监控目标", value: targetCount },
            ]} />
          </details>

        </div>
      </div>
    </div>
  );
}
