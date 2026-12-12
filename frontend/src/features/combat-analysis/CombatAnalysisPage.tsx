import { useMutation, useQuery } from "@tanstack/react-query";
import { RefreshCw, Search } from "lucide-react";
import { useState, type FormEvent } from "react";

import { ManagementError, ManagementPageHeader } from "@/components/ManagementPage";
import { Button, Card, Empty, FieldControl, FieldLabel, Input, Select, Spin } from "@/components/ui";
import { apiRequest } from "@/features/auth/api";
import { useDesktopWindow } from "@/features/shell/WindowToolbar";
import { fetchBootstrap } from "@/features/workbench/api";
import { PilotReport, type CombatAnalysisResult } from "./PilotReport";
import "./combat-analysis.css";

export function CombatAnalysisPage() {
  const desktop = useDesktopWindow();
  const [name, setName] = useState("");
  const [selected, setSelected] = useState("");
  const [pickedHostile, setPickedHostile] = useState("");
  const current = useQuery({
    queryKey: ["combat-analysis", "hostile-roster"],
    queryFn: fetchBootstrap,
    select: (bootstrap) => (bootstrap.hostile_personnel ?? [])
      .flatMap((roster) => roster.personnel.filter((pilot) => pilot.character_id).map((pilot) => ({
        label: pilot.name,
        characterId: Number(pilot.character_id),
        value: roster.system_name + "-" + pilot.character_id,
        group: roster.system_name,
      }))),
    refetchInterval: 15_000,
    retry: false,
  });
  const analysis = useMutation({
    mutationFn: (character_name: string) => apiRequest<CombatAnalysisResult>("/api/v1/me/combat-analysis", {
      method: "POST",
      body: JSON.stringify({ character_name }),
    }),
  });
  const run = (characterName: string) => {
    const value = characterName.trim();
    if (!value || analysis.isPending) return;
    setSelected(value);
    analysis.mutate(value);
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    run(name);
  };
  const pickHostile = (value: string) => {
    const pilot = current.data?.find((option) => option.value === value);
    if (!pilot) return;
    setPickedHostile(value);
    setName(pilot.label);
    run(pilot.label);
  };

  const query = (
    <div className="combat-query workspace-controls">
      <form className="min-w-0" onSubmit={submit}>
        <FieldControl>
          <FieldLabel htmlFor="combat-character" className={desktop ? "sr-only" : undefined}>Tranquility 角色名</FieldLabel>
          <div className="combat-query-name">
            <Input
              id="combat-character"
              placeholder="输入 Tranquility 角色名"
              value={name}
              autoComplete="off"
              maxLength={64}
              required
              onChange={(value) => { setName(value); setPickedHostile(""); }}
            />
            <Button type="submit" variant="default" disabled={!name.trim()} loading={analysis.isPending}
              icon={<Search size={16} />}>
              分析
            </Button>
          </div>
        </FieldControl>
      </form>

      <FieldControl>
        <FieldLabel asChild><span>当前敌对</span></FieldLabel>
        {current.isError && !current.data?.length ? (
          <Button variant="outline" icon={<RefreshCw size={16} />} onClick={() => void current.refetch()}>
            重新加载名单
          </Button>
        ) : (
          <Select
            label="当前敌对"
            value={pickedHostile}
            options={current.data ?? []}
            placeholder={current.isPending ? "加载名单…" : current.data?.length ? "选择角色" : "暂无已识别角色"}
            disabled={analysis.isPending || !current.data?.length}
            onValueChange={pickHostile}
          />
        )}
      </FieldControl>
    </div>
  );

  return (
    <div className="admin-shell combat-analysis-page">
      <ManagementPageHeader title="角色分析" extra={desktop && query} />
      {!desktop && <Card className="workspace-panel workspace-panel-flush">
        <div className="workspace-panel-inset">{query}</div>
      </Card>}

      {analysis.error && <ManagementError error={analysis.error.message} />}
      {analysis.isPending ? (
        <Card className="workspace-panel workspace-panel-flush">
          <div className="workspace-panel-state"><Spin tip={"正在分析 " + selected} /></div>
        </Card>
      ) : analysis.data ? (
        <PilotReport
          {...analysis.data}
          observed={new Map((current.isError ? [] : current.data ?? []).map(item => [item.characterId, item.group]))}
          onAnalyze={characterName => {
            setName(characterName);
            setPickedHostile("");
            run(characterName);
          }}
        />
      ) : !analysis.error ? (
        <Card className="workspace-panel workspace-panel-flush">
          <div className="workspace-panel-state"><Empty description="输入角色名或选择当前敌对角色" /></div>
        </Card>
      ) : null}
    </div>
  );
}
