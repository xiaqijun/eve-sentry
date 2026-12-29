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
  MultiSelect,
  Spinner,
  SwitchControl as Switch,
} from "@/components/ui";
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";

import { useQueryClient } from "@tanstack/react-query";
import { CircleAlert } from "lucide-react";
import { useOperationFeedback } from "../../components/operationFeedback";
import { apiRequest } from "../auth/api";
import { useAuth } from "../auth/AuthContext";
import { REGION_NAMES_ZH } from "./regionNamesZh";

interface MapSettings {
  enabled: boolean;
  version: string;
  region_ids: number[];
  system_ids: number[];
  excluded_system_ids: number[];
  regions: Array<{ id: number; name: string }>;
  systems: Array<{ id: number; name: string; region_id: number }>;
}

const PREFETCH_TTL_MS = 60_000;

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
    return apiRequest<{ settings: MapSettings }>("/api/v1/admin/map-settings", { signal: controller.current.signal });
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
  const count = useMemo(() => {
    if (!draft) return 0;
    const regions = new Set(draft.region_ids), included = new Set(draft.system_ids), excluded = new Set(draft.excluded_system_ids);
    return draft.systems.filter((s) => !excluded.has(s.id) && (regions.has(s.region_id) || included.has(s.id))).length;
  }, [draft]);
  const save = async () => {
    if (!draft || saving || count === 0) return;
    setSaving(true); setSaveFailed(false);
    try {
      const { regions: _regions, systems: _systems, ...payload } = draft;
      await apiRequest("/api/v1/admin/map-settings", { method: "PUT", body: JSON.stringify(payload) });
      await client.invalidateQueries({ queryKey: ["bootstrap"] });
      setVisible(false);
      feedback.success("星图监控范围已保存，客户端将自动同步");
    } catch (reason) {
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
            <MultiSelect id={`${fieldId}-included`} label="额外包含星系" disabled={saving}
              value={draft.system_ids} options={systemOptions} onValueChange={(system_ids) => setDraft({ ...draft, system_ids })}
              placeholder="加入所选星域以外的星系" />
          </Field>
          <Field className="map-scope-field" data-disabled={saving || undefined}>
            <FieldLabel htmlFor={`${fieldId}-excluded`}>排除星系</FieldLabel>
            <MultiSelect id={`${fieldId}-excluded`} label="排除星系" disabled={saving}
              value={draft.excluded_system_ids} options={systemOptions}
              onValueChange={(excluded_system_ids) => setDraft({ ...draft, excluded_system_ids })} placeholder="排除优先于包含" />
          </Field>
          {count === 0 && <Alert role="alert" variant="destructive">
            <CircleAlert aria-hidden="true" />
            <AlertDescription>
              {draft.systems.length ? "请至少选择一个可监控星系。" : "本地 SDE 没有可监控的零安星系。"}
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
          <Button variant="default" disabled={loading || !draft || count === 0 || saving} aria-busy={saving} onClick={() => void save()}>
            {saving && <Spinner data-icon="inline-start" aria-hidden="true" />}保存并应用
          </Button>
        </div>
      </DialogFooter>
    </DialogContent>
  </Dialog>;
}
