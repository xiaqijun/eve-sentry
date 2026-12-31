import {
  AlertDescription,
  Button,
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
  FieldControl as Field,
  FieldGroup,
  FieldLabel,
  InlineAlert as Alert,
  Input,
  MultiSelect,
  Spinner,
  SwitchControl as Switch,
} from "@/components/ui";
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleAlert } from "lucide-react";
import { useOperationFeedback } from "../../components/operationFeedback";
import { apiRequest } from "../auth/api";
import { useAuth } from "../auth/AuthContext";
import { REGION_NAMES_ZH } from "./regionNamesZh";

type ScopeSystem = { id: number; name: string; region_id: number | null };

interface MapSettings {
  enabled: boolean;
  version: string;
  region_ids: number[];
  system_ids: number[];
  excluded_system_ids: number[];
  regions: Array<{ id: number; name: string; system_count?: number }>;
  systems: ScopeSystem[];
  catalogue_revision?: string;
  eligible_system_count?: number;
}

const PREFETCH_TTL_MS = 60_000;
const SETTINGS_PATH = "/api/v1/admin/map-settings";

function scopeCount(draft: MapSettings) {
  const regions = new Set(draft.region_ids);
  const included = new Set(draft.system_ids);
  const excluded = new Set(draft.excluded_system_ids);
  // Older servers ignore the view parameter and return the full list.
  const summary = draft.catalogue_revision !== undefined;
  let count = summary ? draft.regions.reduce((n, r) => n + (regions.has(r.id) ? r.system_count ?? 0 : 0), 0) : 0;
  for (const system of draft.systems) {
    const inRegion = system.region_id !== null && regions.has(system.region_id);
    if (summary && inRegion) {
      if (excluded.has(system.id)) count--;
    } else if ((inRegion || included.has(system.id)) && !excluded.has(system.id)) count++;
  }
  return count;
}

function ScopeSystemOptions({ label, revision, value, onChange, onReload, onStale }: {
  label: string;
  revision: string;
  value: number[];
  onChange: (ids: number[], added?: ScopeSystem) => void;
  onReload: () => void;
  onStale: (message: string) => void;
}) {
  const { user } = useAuth();
  const [search, setSearch] = useState("");
  const [page, setPage] = useState({ q: "", offset: 0 });
  const waiting = page.q !== search.trim();
  useEffect(() => {
    if (!waiting) return;
    const timer = setTimeout(() => setPage({ q: search.trim(), offset: 0 }), 180);
    return () => clearTimeout(timer);
  }, [search, waiting]);
  const { data, isPending, error, refetch } = useQuery({
    queryKey: ["map-system-options", user?.user_id, revision, page],
    queryFn: ({ signal }) => {
      const params = new URLSearchParams({ view: "systems", revision, q: page.q, offset: String(page.offset) });
      return apiRequest<{ systems: ScopeSystem[]; next_offset: number | null }>(SETTINGS_PATH + "?" + params, { signal });
    },
    enabled: !waiting, retry: false, gcTime: 0, refetchOnWindowFocus: false,
  });
  // A rollback between the summary and this page can return { settings }.
  const stale = error && "status" in error && error.status === 409
    ? "星图数据已更新，请重新加载配置"
    : data !== undefined && !Array.isArray(data?.systems) ? "星系列表格式已变更，请重新加载配置" : "";
  useEffect(() => {
    if (stale) onStale(stale);
  }, [stale, onStale]);
  if (stale) return <>
    <p role="alert">{stale}</p>
    <button type="button" className="ui-multi-clear" onClick={onReload}>重新加载配置</button>
  </>;
  const selected = new Set(value);
  const next = data?.next_offset;
  return <>
    <Input.Search aria-label={"搜索" + label} placeholder="搜索星系" maxLength={100}
      value={search} onChange={setSearch} allowClear />
    <div className="ui-multi-options" key={page.q + ":" + page.offset}>
      {waiting || isPending ? <p role="status">正在查找星系…</p> : error ? <>
        <p role="alert">{error.message}</p>
        <button type="button" className="ui-multi-clear" onClick={() => void refetch()}>重试</button>
      </> : data.systems.length ? data.systems.map(system =>
        <label key={system.id} className="ui-select-option">
          <input type="checkbox" checked={selected.has(system.id)} onChange={event => {
            if (event.currentTarget.checked) onChange([...value, system.id], system);
            else onChange(value.filter(id => id !== system.id));
          }} />
          {system.name}
        </label>) : <p className="p-2 text-sm text-muted-foreground">没有匹配的选项</p>}
    </div>
    {!waiting && !error && page.offset > 0 && <button type="button" className="ui-multi-clear"
      onClick={() => setPage({ ...page, offset: Math.max(0, page.offset - 50) })}>上一页</button>}
    {!waiting && !error && next != null && <button type="button" className="ui-multi-clear"
      onClick={() => setPage({ ...page, offset: next })}>下一页</button>}
    {value.length > 0 && <button type="button" className="ui-multi-clear" onClick={() => onChange([])}>清空选择</button>}
  </>;
}

export function MapSettingsButton({ scopeVersion = "" }: { scopeVersion?: string | null }) {
  const { user } = useAuth();
  if (user?.role !== "admin") return null;
  return <AdminMapSettings key={user.user_id} scopeVersion={scopeVersion} />;
}

function AdminMapSettings({ scopeVersion }: { scopeVersion: string | null }) {
  const fieldId = useId();
  const feedback = useOperationFeedback();
  const client = useQueryClient();
  const [visible, setVisible] = useState(false);
  const [draft, setDraft] = useState<MapSettings | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [saveFailed, setSaveFailed] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const readSettings = useCallback(() => {
    controller.current?.abort();
    controller.current = new AbortController();
    return apiRequest<{ settings: MapSettings }>(SETTINGS_PATH + "?view=summary", { signal: controller.current.signal });
  }, []);
  // Keep a single speculative read inside this administrator's mounted workbench.
  const warm = useRef<{ version: string | null; expires: number; request: ReturnType<typeof readSettings> } | null>(null);
  const loadId = useRef(0);
  useEffect(() => () => {
    controller.current?.abort();
    warm.current = null;
  }, []);
  const prefetch = useCallback(() => {
    if (scopeVersion === null) return;
    if (warm.current?.version === scopeVersion && warm.current.expires > Date.now()) return;
    const request = readSettings();
    warm.current = { version: scopeVersion, expires: Date.now() + PREFETCH_TTL_MS, request };
    void request.catch(() => {
      if (warm.current?.request === request) warm.current = null;
    });
  }, [readSettings, scopeVersion]);
  useEffect(() => {
    // A late bootstrap must not start a second read over an open draft.
    if (loadId.current === 0) prefetch();
  }, [prefetch]);

  const load = async (refresh = false) => {
    const id = ++loadId.current;
    const entry = warm.current;
    warm.current = null;
    setLoading(true); setError(""); setSaveFailed(false); setDraft(null);
    try {
      const result = await (!refresh && entry?.version === scopeVersion && entry.expires > Date.now()
        ? entry.request : readSettings());
      if (id === loadId.current) setDraft(result.settings);
    } catch (reason) {
      if (id === loadId.current) setError(reason instanceof Error ? reason.message : "监控范围加载失败");
    } finally {
      if (id === loadId.current) setLoading(false);
    }
  };
  const count = useMemo(() => draft ? scopeCount(draft) : 0, [draft]);
  const save = async () => {
    if (!draft || error || saving || count === 0) return;
    setSaving(true); setSaveFailed(false);
    try {
      const { enabled, version, catalogue_revision, region_ids, system_ids, excluded_system_ids } = draft;
      await apiRequest(SETTINGS_PATH, { method: "PUT",
        body: JSON.stringify({ enabled, version, catalogue_revision, region_ids, system_ids, excluded_system_ids }) });
      await client.invalidateQueries({ queryKey: ["bootstrap"] });
      setVisible(false);
      feedback.success("星图监控范围已保存，客户端将自动同步");
    } catch (reason) {
      if (reason instanceof Error && "status" in reason && reason.status === 409) {
        setError("星图数据已更新，请重新加载配置");
      }
      setSaveFailed(true);
      feedback.operationError(reason, "保存失败，原配置未改变");
    } finally { setSaving(false); }
  };
  const regionOptions = useMemo(() => draft?.regions.map(({ id, name }) => {
    const localized = REGION_NAMES_ZH[id];
    return { value: id, label: localized && localized !== name ? localized + " · " + name : name };
  }) ?? [], [draft?.regions]);
  const systemOptions = useMemo(() => draft?.systems.map((system) => ({
    value: system.id,
    label: system.name,
  })) ?? [], [draft?.systems]);
  const systemPicker = (key: "system_ids" | "excluded_system_ids", id: string, label: string, placeholder: string) => {
    if (!draft) return null;
    const onChange = (ids: number[], added?: ScopeSystem) => {
      const next = { ...draft, [key]: ids };
      if (draft.catalogue_revision !== undefined) {
        const keep = new Set([...next.system_ids, ...next.excluded_system_ids]);
        next.systems = draft.systems.filter(row => keep.has(row.id));
        if (added && !next.systems.some(row => row.id === added.id)) next.systems.push(added);
      }
      setDraft(next);
    };
    return <MultiSelect id={id} label={label} disabled={saving} value={draft[key]}
      options={systemOptions} onValueChange={onChange} placeholder={placeholder}>
      {draft.catalogue_revision !== undefined ? <ScopeSystemOptions label={label} revision={draft.catalogue_revision}
        value={draft[key]} onChange={onChange} onStale={setError} onReload={() => void load(true)} /> : null}
    </MultiSelect>;
  };
  return <Dialog open={visible} onOpenChange={open => {
    if (saving) return;
    setVisible(open);
    if (open) void load();
    else {
      loadId.current++;
      controller.current?.abort();
    }
  }}>
    <DialogTrigger asChild><Button variant="outline" onPointerEnter={visible ? undefined : prefetch}>监控范围</Button></DialogTrigger>
    <DialogContent className="map-scope-dialog workspace-controls" showCloseButton={!saving} aria-busy={saving}
      onEscapeKeyDown={event => { if (saving) event.preventDefault(); }}
      onPointerDownOutside={event => { if (saving) event.preventDefault(); }}>
      <DialogHeader className="map-scope-header">
        <DialogTitle>星图监控范围</DialogTitle>
        <DialogDescription>仅已确认的零安星系可加入远端预警。</DialogDescription>
      </DialogHeader>
      <div className="map-scope-fields">
        {error && <Alert variant="destructive">
          <CircleAlert aria-hidden="true" />
          <AlertDescription>{error}</AlertDescription>
        </Alert>}
        {(error || saveFailed) && <Button variant="outline" disabled={saving} onClick={() => void load(true)}>重新加载配置</Button>}
        {loading && <span className="map-scope-loading" role="status"><Spinner aria-hidden="true" />正在读取星域和星系…</span>}
        {draft && <FieldGroup className="map-scope-group">
          <Field className="map-scope-toggle" orientation="horizontal" data-disabled={saving || undefined}>
            <FieldLabel htmlFor={`${fieldId}-enabled`}>启用区域限制</FieldLabel>
            <Switch id={`${fieldId}-enabled`} checked={draft.enabled} disabled={saving}
              onCheckedChange={enabled => setDraft({ ...draft, enabled })} />
          </Field>
          <Field className="map-scope-field" data-disabled={saving || undefined}>
            <FieldLabel htmlFor={`${fieldId}-regions`}>监控星域</FieldLabel>
            <MultiSelect id={`${fieldId}-regions`} label="监控星域" disabled={saving}
              value={draft.region_ids} options={regionOptions}
              onValueChange={(region_ids) => setDraft({ ...draft, region_ids })} placeholder="搜索并选择星域" />
          </Field>
          <Field className="map-scope-field" data-disabled={saving || undefined}>
            <FieldLabel htmlFor={`${fieldId}-included`}>额外包含星系</FieldLabel>
              {systemPicker("system_ids", `${fieldId}-included`, "额外包含星系", "加入所选星域以外的星系")}
          </Field>
          <Field className="map-scope-field" data-disabled={saving || undefined}>
            <FieldLabel htmlFor={`${fieldId}-excluded`}>排除星系</FieldLabel>
              {systemPicker("excluded_system_ids", `${fieldId}-excluded`, "排除星系", "排除优先于包含")}
          </Field>
          {count === 0 && <Alert role="alert" variant="destructive">
            <CircleAlert aria-hidden="true" />
            <AlertDescription>
              {(draft.eligible_system_count ?? draft.systems.length) ? "请至少选择一个可监控星系。" : "本地 SDE 没有可监控的零安星系。"}
            </AlertDescription>
          </Alert>}
        </FieldGroup>}
      </div>
      <DialogFooter className="map-scope-footer">
        {draft && count > 0 && <p className="map-scope-summary" role="status">
          {draft.enabled ? <>当前星图覆盖 <strong>{count.toLocaleString("zh-CN")}</strong> 个星系。</>
            : "区域限制已关闭，所有已确认的零安星系可参与远端预警。"}
        </p>}
        <div className="map-scope-actions">
          <DialogClose asChild><Button variant="outline" disabled={saving}>取消</Button></DialogClose>
          <Button variant="default" disabled={loading || !!error || !draft || count === 0 || saving} aria-busy={saving} onClick={() => void save()}>
            {saving && <Spinner data-icon="inline-start" aria-hidden="true" />}保存并应用
          </Button>
        </div>
      </DialogFooter>
    </DialogContent>
  </Dialog>;
}
