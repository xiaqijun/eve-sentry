import { useEffect, useRef, useState } from "react";
import { ChevronDown, Gauge, History, Info, Network, RefreshCw } from "lucide-react";
import { Alert, Button, Radio, Space, Switch, Tag, Typography } from "@/components/ui";
import { useOperationFeedback } from "../../components/operationFeedback";
import {
  fetchPersonnelSettings, updatePersonnelSettings,
  type PersonnelMode, type PersonnelSettingsSnapshot, type PersonnelValues,
} from "./personnelSettingsApi";

const MODE_LABELS: Record<PersonnelMode, string> = { off: "关闭", shadow: "影子运行", on: "正式启用" };

export function PersonnelSettingsPanel() {
  const feedback = useOperationFeedback();
  const [snapshot, setSnapshot] = useState<PersonnelSettingsSnapshot | null>(null);
  const [draft, setDraft] = useState<PersonnelValues | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const busy = useRef(false);
  const mounted = useRef(false);

  const load = async () => {
    if (busy.current) return;
    busy.current = true;
    setLoading(true);
    setError("");
    try {
      const next = await fetchPersonnelSettings();
      if (mounted.current) { setSnapshot(next); setDraft({ ...next.values }); }
    } catch (reason) {
      if (mounted.current) setError(reason instanceof Error ? reason.message : "配置读取失败，请重试。");
    } finally {
      busy.current = false;
      if (mounted.current) setLoading(false);
    }
  };

  useEffect(() => {
    mounted.current = true;
    void load();
    return () => { mounted.current = false; };
  }, []);

  const save = async (event: React.FormEvent) => {
    event.preventDefault();
    if (busy.current || !snapshot || !draft || !snapshot.writable) return;
    busy.current = true;
    setSaving(true);
    setError("");
    try {
      const next = await updatePersonnelSettings(draft, snapshot.revision);
      if (!mounted.current) return;
      setSnapshot(next);
      setDraft({ ...next.values });
      if (next.apply_required || next.restart_required) {
        feedback.warning("配置已保存但尚未生效，请重新读取并重试应用。");
      } else {
        feedback.success(next.effective.mode === "off" ? "配置已保存，人员档案已关闭" : "配置已保存并生效");
      }
    } catch (reason) {
      if (mounted.current) feedback.operationError(reason, "保存失败，请重新读取确认实际配置。");
    } finally {
      busy.current = false;
      if (mounted.current) setSaving(false);
    }
  };

  const change = (values: Partial<PersonnelValues>) => {
    setDraft((current) => current ? { ...current, ...values } : current);
  };
  const dirty = !!draft && !!snapshot && JSON.stringify(draft) !== JSON.stringify(snapshot.values);
  const disabled = loading || saving || !snapshot?.writable;
  const pending = !!snapshot && (snapshot.apply_required || snapshot.restart_required);
  const showModeStatus = snapshot && (pending || snapshot.effective.mode !== "on" || snapshot.values.mode !== "on");
  const organizationActive = snapshot?.effective.mode === "on" && snapshot.effective.organization_mode === "on";

  return (
    <section aria-label="人员档案配置" className="personnel-settings-panel">
      {error ? <div role="alert"><Alert type="error" content={error} /></div> : null}
      {!snapshot || !draft ? (
        <Space style={{ marginTop: 12 }}>
          <Typography.Text type="secondary">{loading ? "正在读取配置…" : "配置未加载，不能修改。"}</Typography.Text>
          <Button loading={loading} onClick={() => void load()}>重新读取配置</Button>
        </Space>
      ) : (
        <form onSubmit={(event) => void save(event)}>
          <div className="personnel-settings-fields">
            {pending && <Alert type="warning" content="配置尚未生效，请重新读取并重试应用。" />}
            {!snapshot.available && <Alert type="warning" content={snapshot.unavailable_reason} />}
            {showModeStatus && (
              <Space wrap>
                <Tag>当前运行：{MODE_LABELS[snapshot.effective.mode]}</Tag>
                {snapshot.values.mode !== snapshot.effective.mode &&
                  <Tag color="orange">已保存：{MODE_LABELS[snapshot.values.mode]}</Tag>}
                {draft.mode !== snapshot.values.mode && <Tag>待保存：正式启用</Tag>}
                {draft.mode !== "on" && snapshot.available && snapshot.writable && (
                  <Button type="button" variant="outline" disabled={disabled} onClick={() => change({ mode: "on" })}>
                    启用档案
                  </Button>
                )}
              </Space>
            )}

            {draft.mode === "on" && draft.organization_mode !== undefined &&
              (draft.organization_mode !== "on" || !organizationActive) && (
              <div className="personnel-choice">
                {draft.organization_mode !== "on" ? (
                  <Button type="button" variant="outline" disabled={disabled || !snapshot.available}
                    onClick={() => change({ organization_mode: "on" })}>
                    <Network size={16} aria-hidden="true" />启用军团 / 联盟
                  </Button>
                ) : (
                  <Tag>{snapshot.values.mode === "on" && snapshot.values.organization_mode === "on"
                    ? "军团 / 联盟尚未生效" : "待保存：军团 / 联盟"}</Tag>
                )}
                <p>启用后，个人声望例外不再生效。</p>
              </div>
            )}

            <div className="personnel-switches">
              <label><RefreshCw aria-hidden="true" />档案后台刷新
                <Switch aria-label="档案后台刷新" checked={draft.background_refresh} disabled={disabled}
                  onChange={(background_refresh) => change({ background_refresh })} />
              </label>
              <label><History aria-hidden="true" />历史回填
                <Switch aria-label="历史回填" checked={draft.history_backfill} disabled={disabled}
                  onChange={(history_backfill) => change({ history_backfill })} />
              </label>
            </div>
            <div className="personnel-choice">
              <h3><Gauge aria-hidden="true" />后台并发上限</h3>
              <Radio.Group aria-label="后台并发上限" type="button" value={draft.background_max}
                disabled={disabled || !draft.background_refresh} onChange={(background_max: number) => change({ background_max })}>
                {[1, 2, 3, 4].map((n) => <Radio key={n} value={n}>{n}</Radio>)}
              </Radio.Group>
            </div>

            <details className="personnel-help">
              <summary><Info aria-hidden="true" />运行详情与说明<ChevronDown aria-hidden="true" /></summary>
              <div>
                {!showModeStatus && <p>当前运行：{MODE_LABELS[snapshot.effective.mode]}</p>}
                <p>来源：{snapshot.source === "database" ? "后台持久配置" : "启动默认值"}</p>
                {!pending && <p>保存后生效，无需重启。</p>}
                {organizationActive && <>
                  <h4>组织关系：军团 / 联盟</h4>
                  <p>同军团或同联盟优先友好，冲突时采用己方军团的判断。个人声望例外不生效。</p>
                </>}
                <h4>后台调度</h4>
                <p>暂停后台刷新仍会处理在场人员和校验联系人。系统预留两个实时识别槽。</p>
                <p>历史回填独立导入旧缓存和可信历史，暂停保留进度。</p>
              </div>
            </details>
          </div>
          <footer className="ui-dialog-footer personnel-settings-actions">
            <Button type="button" variant="ghost" title="重新读取配置" aria-label="重新读取配置"
              disabled={loading || saving || dirty} loading={loading} onClick={() => void load()}>
              <RefreshCw size={16} aria-hidden="true" /><span className="sr-only">重新读取配置</span>
            </Button>
            <span role="status">{saving ? "正在应用…" : dirty ? "有未保存修改" : ""}</span>
            <Button type="button" variant="outline" aria-label="撤销未保存修改" data-dialog-action="secondary" disabled={loading || saving || !dirty}
              onClick={() => { setDraft({ ...snapshot.values }); setError(""); }}>撤销<span className="sr-only">未保存修改</span></Button>
            <Button variant="default" type="submit" data-dialog-action="primary" loading={saving} disabled={disabled || (!dirty && !pending)}>
              {pending && !dirty ? "重试应用" : "保存配置"}
            </Button>
          </footer>
        </form>
      )}
    </section>
  );
}
