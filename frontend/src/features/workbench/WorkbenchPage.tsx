import { useEffect, useMemo, useRef, useState } from "react";
import { MetricValue } from "@/components/ui";
import { Alert, AlertDescription } from "@/components/ui/mira/alert";
import { Button } from "@/components/ui/mira/button";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia } from "@/components/ui/mira/empty";
import { Select, SelectContent, SelectGroup, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/mira/select";
import { Spinner } from "@/components/ui/mira/spinner";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/mira/tooltip";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleAlert, Orbit, Scan, Shapes } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";

import { connectAlerts, fetchGateMap } from "./api";
import { applyLiveBootstrap, bootstrapKey, fetchLiveBootstrap } from "./liveBootstrap";
import { useWorkbenchStore } from "./store";
import { activityNeighborhood, currentMapSystems, indexGates, indexSnapshotSystems, projectActivityMap } from "./activityMap";
import type { TacticalGraphNode } from "./tacticalGraph";
import { TacticalStarMap } from "./TacticalStarMap";
import { intelFeedback } from "./intelFeedback";
import { MapSettingsButton } from "./MapSettingsButton";
import { WindowToolbar, useDesktopWindow } from "../shell/WindowToolbar";
import type {
  AlertItem,
  BootstrapPayload,
} from "./types";

import "./map-workspace.css";

const BOOTSTRAP_REFRESH_INTERVAL_MS = 60000;
const ACTIVITY_HOPS_KEY = "eve-sentry-map-activity-hops";
const ACTIVITY_HOP_OPTIONS = [1, 2, 3];

function initialActivityHops(): number {
  try {
    const saved = window.localStorage.getItem(ACTIVITY_HOPS_KEY);
    const hops = ACTIVITY_HOP_OPTIONS.find(value => String(value) === saved);
    if (hops !== undefined) return hops;
  } catch {
    // The map also works when browser storage is unavailable.
  }
  return 2;
}

function formatClock(value?: string): string {
  if (!value) {
    return "--:--";
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }
  return parsed.toLocaleTimeString("zh-CN", {
    hour: "2-digit",
    hour12: false,
    minute: "2-digit",
  });
}

export { mergeBootstrapStreamUpdate } from "./bootstrapStream";

export function WorkbenchPage() {
  const desktop = useDesktopWindow();
  const [hops, setHops] = useState(initialActivityHops);
  const [fitSignal, setFitSignal] = useState(0);
  const [locationSlot, setLocationSlot] = useState<HTMLSpanElement | null>(null);
  function selectActivityHops(value: number) {
    setHops(value);
    setFitSignal(signal => signal + 1);
    try {
      window.localStorage.setItem(ACTIVITY_HOPS_KEY, String(value));
    } catch {
      // Keep the selection for this visit if the browser disallows saving it.
    }
  }
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedSystem = searchParams.get("system")?.trim() || "";
  const requestedName = requestedSystem.toLowerCase();
  const [streamFailed, setStreamFailed] = useState(false);
  const {
    selectedSystemId,
    setSelectedSystemId,
  } = useWorkbenchStore();
  const queryClient = useQueryClient();
  const bootstrapQuery = useQuery({
    queryKey: bootstrapKey,
    queryFn: () => fetchLiveBootstrap(queryClient),
    refetchInterval: streamFailed ? 15_000 : BOOTSTRAP_REFRESH_INTERVAL_MS,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });

  const bootstrap = bootstrapQuery.data;
  const hasBootstrap = Boolean(bootstrap);
  const topology = useQuery({
    queryKey: ["stargate-topology", bootstrap?.monitoring_scope?.version],
    queryFn: fetchGateMap, enabled: Boolean(bootstrap), staleTime: 30 * 60_000,
    placeholderData: previous => previous,
  });
  const snapshotSystems = topology.data ? undefined : bootstrap?.map.systems;
  const scopeSystems = topology.data ? undefined : bootstrap?.monitoring_scope?.systems;
  const gates = useMemo(() => topology.data
    ? indexGates(topology.data)
    : indexSnapshotSystems(snapshotSystems, scopeSystems),
  [topology.data, snapshotSystems, scopeSystems]);
  const dataFailed = bootstrapQuery.isError || streamFailed;
  const live = useMemo(() => bootstrap ? currentMapSystems(bootstrap, gates) : new Map<string, TacticalGraphNode>(), [bootstrap, gates]);
  const systems = topology.data?.systems ?? snapshotSystems;
  const requestedId = requestedName
    ? systems?.find(system => system.name.toLowerCase() === requestedName)?.system_id
      ?? [...live.values()].find(node => node.name.toLowerCase() === requestedName)?.systemId
    : undefined;
  const focusArea = useMemo(() => {
    const system = requestedId === undefined ? undefined : gates.byId.get(requestedId);
    return system ? activityNeighborhood(gates, [system.name], hops).visible : undefined;
  }, [gates, requestedId, hops]);
  useEffect(() => {
    if (requestedSystem && requestedId) setSelectedSystemId(requestedId);
  }, [requestedSystem, requestedId, setSelectedSystemId]);
  const activeKey = useMemo(() => [...live.values()]
    .filter(node => node.onlinePilots?.length || node.hostileCount > 0 || node.channelIntelCount > 0)
    .map(node => node.name).sort().join("\n"), [live]);
  const activeNames = useMemo(() => activeKey ? activeKey.split("\n") : [], [activeKey]);
  const area = useMemo(() => activityNeighborhood(gates, activeNames, hops), [gates, activeNames, hops]);
  const selectedName = selectedSystemId === null ? undefined : gates.byId.get(selectedSystemId)?.name;
  const selectedIsActive = selectedName !== undefined && activeNames.includes(selectedName);
  const selectedInArea = selectedName !== undefined && area.visible.has(selectedName);
  const hasActivity = activeNames.length > 0;
  const previousSelection = useRef<{
    id: number | null; name?: string; active: boolean; inArea?: boolean; hasActivity: boolean;
  } | null>(null);
  useEffect(() => {
    if (!bootstrap || bootstrapQuery.isError) return;
    const previous = previousSelection.current;
    previousSelection.current = {
      id: selectedSystemId, name: selectedName, active: selectedIsActive, hasActivity,
      inArea: topology.isPending ? undefined : selectedInArea,
    };
    const mapWentQuiet = previous?.hasActivity && !hasActivity;
    if (selectedSystemId === null || (!mapWentQuiet && previous && previous.id !== selectedSystemId)) return;
    const lostActivity = previous?.active && !selectedIsActive;
    // A stored selection can also leave the live area while the map is closed.
    const leftArea = !topology.isPending && (previous?.inArea ?? true) && !selectedInArea && requestedId !== selectedSystemId;
    if (!lostActivity && !leftArea && !mapWentQuiet) return;
    setSelectedSystemId(null);
    if (requestedId === selectedSystemId
      || (previous?.id === selectedSystemId && previous.name?.toLowerCase() === requestedName)) {
      setSearchParams(previous => {
        const next = new URLSearchParams(previous);
        next.delete("system");
        return next;
      }, { replace: true });
    }
  }, [bootstrap, topology.isPending, bootstrapQuery.isError, selectedSystemId, selectedName, selectedIsActive, selectedInArea,
    hasActivity, requestedId, requestedName, setSelectedSystemId, setSearchParams]);
  const visibleSelection = topology.isPending && !selectedIsActive && requestedId !== selectedSystemId ? null : selectedSystemId;
  const graphData = useMemo(() => projectActivityMap(gates, live, area, visibleSelection, dataFailed),
    [gates, live, area, visibleSelection, dataFailed]);
  useEffect(() => {
    if (!hasBootstrap) return;
    let subscribed = true;
    const stream = connectAlerts(
      (alert: AlertItem) => {
        if (!subscribed) return;
        queryClient.setQueryData<BootstrapPayload>(["bootstrap"], (current) => {
          if (!current) {
            return current;
          }
          const nextAlerts = [alert, ...current.alerts.filter((item) => item.id !== alert.id)];
          return { ...current, alerts: nextAlerts };
        });
      },
      bootstrap?.generated_at,
      () => { if (subscribed) setStreamFailed(true); },
      (nextBootstrap) => {
        if (!subscribed) return;
        setStreamFailed(false);
        applyLiveBootstrap(queryClient, nextBootstrap);
      },
    );
    return () => {
      subscribed = false;
      stream.close();
    };
  }, [hasBootstrap, queryClient]);

  const hostileSystemNodes = graphData.nodes.filter(
    (item) => item.kind === "system" && item.hostileCount > 0,
  );
  const currentHostileCount = hostileSystemNodes.reduce(
    (sum, item) => sum + item.hostileCount,
    0,
  );
  const onlineMonitorNodeCount = graphData.nodes.filter((item) =>
    item.kind === "system" && item.monitorOnlineCount > 0,
  ).length;
  const feedback = intelFeedback(Boolean(bootstrap), dataFailed, onlineMonitorNodeCount);
  const emptyContent = <Empty className="star-map-empty-feedback" role="status">
    <EmptyHeader>
      <EmptyMedia variant="icon"><Orbit aria-hidden="true" /></EmptyMedia>
      <EmptyDescription>
        {bootstrap && topology.isPending && requestedSystem ? "正在加载星门拓扑…" : feedback}
      </EmptyDescription>
    </EmptyHeader>
    {(bootstrap || dataFailed) && <div className="star-map-empty-actions">
      <Button asChild variant="outline"><Link to="/dashboard#coverage">查看监控覆盖</Link></Button>
      <Button variant="outline" disabled={bootstrapQuery.isFetching} onClick={() => void bootstrapQuery.refetch()}>
        {bootstrapQuery.isFetching && <Spinner data-icon="inline-start" aria-hidden="true" />}刷新数据
      </Button>
    </div>}
  </Empty>;
  const missingRequestedSystem = requestedSystem && topology.isSuccess && !topology.isPlaceholderData && requestedId === undefined;
  return (
    <div className="sentry-map-workspace">
      <WindowToolbar><header className="sentry-map-controls">
        <h1 className="sentry-map-title">星图态势</h1>
        <div className="sentry-map-tools" role="group" aria-label="星图工具">
          <span className="map-location-slot" ref={setLocationSlot} />
          <Select value={String(hops)} onValueChange={value => selectActivityHops(Number(value))}>
            <SelectTrigger className="star-jump-control" aria-label="活动周边跳数">
              <span>周边</span><SelectValue />
            </SelectTrigger>
            <SelectContent className="map-hops-menu" position="popper" align="start" sideOffset={5} collisionPadding={8}>
              <SelectGroup>
                {ACTIVITY_HOP_OPTIONS.map(value => <SelectItem value={String(value)} key={value}>{value} 跳</SelectItem>)}
              </SelectGroup>
            </SelectContent>
          </Select>
          <Button className="map-fit-button" aria-label="重置视图" title="重置视图" variant="outline" onClick={() => {
            const next = new URLSearchParams(searchParams);
            next.delete("system");
            setSearchParams(next, { replace: true });
            setSelectedSystemId(null);
            setFitSignal((value) => value + 1);
          }}><Scan data-icon="inline-start" aria-hidden="true" /><span>重置视图</span></Button>
          <MapSettingsButton />
        </div>
      </header></WindowToolbar>

      {topology.isError && <Alert className="map-status-alert" variant="destructive">
        <CircleAlert aria-hidden="true" />
        <AlertDescription>星门拓扑暂不可用，请稍后刷新。</AlertDescription>
      </Alert>}

      {(graphData.nodes.length > 0 && dataFailed) || missingRequestedSystem ? (
        <Alert className="map-status-alert" variant="destructive">
          <CircleAlert aria-hidden="true" />
          <AlertDescription>
            {graphData.nodes.length > 0 && dataFailed ? <div>{feedback}</div> : null}
            {missingRequestedSystem ? <div>当前星图没有 {requestedSystem}，未定位到该星系。</div> : null}
          </AlertDescription>
        </Alert>
      ) : null}

      <section className="star-map-stage sentry-map-stage" id="workbench-map-panel" aria-label="星图工作区">
        <TacticalStarMap
          fitSignal={fitSignal}
          topologyReady={Boolean(topology.data)}
          graphData={graphData}
          emptyContent={emptyContent}
          focusSystemId={requestedId}
          focusArea={focusArea}
          locationSlot={locationSlot}
          onLocateSystem={name => setSearchParams(previous => {
            const next = new URLSearchParams(previous);
            next.set("system", name);
            return next;
          }, { replace: true })}
          onSelectSystem={id => {
            setSelectedSystemId(id);
            if (requestedSystem && id !== requestedId) {
              setSearchParams(previous => {
                const next = new URLSearchParams(previous);
                next.delete("system");
                return next;
              }, { replace: true });
            }
          }}
        />
      </section>
      <div className="map-status-bar">
        <section className="sentry-map-metrics" aria-label="态势统计">
          <MetricValue label="当前敌对人数" value={bootstrap ? currentHostileCount : "—"} tone={currentHostileCount > 0 ? "danger" : undefined} />
          <MetricValue label="在线监控星系" value={bootstrap && !dataFailed && onlineMonitorNodeCount === 0 ? (
            <TooltipProvider delayDuration={300}>
              <Tooltip>
                <TooltipTrigger asChild>
                  <span className="star-map-coverage-hint" tabIndex={0} aria-label="在线监控星系 0，暂无监控覆盖">0 <small>未覆盖</small></span>
                </TooltipTrigger>
                <TooltipContent sideOffset={5}>暂无在线监控，暂不能判断星系是否安全</TooltipContent>
              </Tooltip>
            </TooltipProvider>
          ) : bootstrap ? onlineMonitorNodeCount : "—"} />
          <MetricValue label="当前有敌星系" value={bootstrap ? hostileSystemNodes.length : "—"} tone={hostileSystemNodes.length > 0 ? "danger" : undefined} />
          <MetricValue label="更新时间" value={formatClock(bootstrap?.generated_at)} />
        </section>
        <details className="console-fold sentry-map-legend" open={desktop}>
          <summary aria-label="节点状态图例"><Shapes size={15} aria-hidden="true" />图例</summary>
          <div className="map-legend-items">
            <span><i className="activity-legend-pilots" aria-hidden="true">2</i>在线角色</span>
            <span><i className="activity-legend-ring" aria-hidden="true" />监控中</span>
            <span><i className="activity-legend-threat" aria-hidden="true">敌 3</i>来敌</span>
            <span><i className="activity-legend-route" aria-hidden="true" />活动间路径</span>
          </div>
        </details>
      </div>
    </div>
  );
}
