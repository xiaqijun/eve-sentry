import { useCallback, useEffect, useEffectEvent, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Badge } from "@/components/ui/mira/badge";
import { Button } from "@/components/ui/mira/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuGroup, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/mira/dropdown-menu";
import { Check, ChevronDown, MapPin } from "lucide-react";
import ForceGraph2D, {
  type ForceGraphMethods,
  type NodeObject,
} from "react-force-graph-2d";

import type {
  TacticalGraphData,
  TacticalGraphLink,
  TacticalGraphNode,
} from "./tacticalGraph";
import { SystemInspector } from "./SystemInspector";
import { type ThemeMode, useTheme } from "../shell/ThemeContext";

interface TacticalStarMapProps {
  emptyContent?: ReactNode;
  focusSystemId?: number;
  focusArea?: ReadonlySet<string>;
  fitSignal?: number;
  graphData: TacticalGraphData;
  locationSlot?: HTMLElement | null;
  onLocateSystem?: (name: string) => void;
  onSelectSystem: (systemId: number | null) => void;
}

const MAP_FONT_FAMILY = 'system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif';
const CANVAS_PALETTE = {
  light: { label: "#22262f", quietLabel: "#575d68", quietLink: "#c3c9d1", route: "#6c819e", surface: "#f6f7f9", monitor: "#2167cf", selected: "#26354b", online: "#167144", onlineWithHostiles: "#475569", quiet: "#8795a8", hostile: "#b83241" },
  dark: { label: "#f2f3f5", quietLabel: "#adb5c1", quietLink: "#525965", route: "#91a5c1", surface: "#1a1d23", monitor: "#79b0ff", selected: "#fcfcff", online: "#267b51", onlineWithHostiles: "#4b5d73", quiet: "#7a889a", hostile: "#af3042" },
};

function animationTime(): number {
  return typeof performance === "undefined" ? 0 : performance.now();
}

function nodePhase(node: TacticalGraphNode, timeMs: number, durationMs: number): number {
  const seed = [...node.id].reduce((sum, character) => sum + character.charCodeAt(0), 0);
  return ((timeMs + seed * 37) % durationMs) / durationMs;
}

function nodePulseColor(node: TacticalGraphNode): string | null {
  if (node.hostileCount > 0) {
    return "214, 69, 61";
  }
  if ((node.killCount ?? 0) > 0) {
    return "185, 133, 40";
  }
  if (node.channelIntelCount > 0 || node.observationCount > 0) {
    return "47, 134, 165";
  }
  if (node.monitorOnlineCount > 0 || node.isSelected) {
    return "47, 149, 109";
  }
  return null;
}

function drawNodePulse(
  node: TacticalGraphNode,
  context: CanvasRenderingContext2D,
  globalScale: number,
  radius: number,
  timeMs: number,
): void {
  const color = nodePulseColor(node);
  if (!color) {
    return;
  }
  const pulseCount = node.hostileCount > 0 ? 2 : 1;
  const basePhase = nodePhase(node, timeMs, node.hostileCount > 0 ? 1500 : 2400);
  const x = Number(node.x || 0);
  const y = Number(node.y || 0);
  for (let index = 0; index < pulseCount; index += 1) {
    const phase = (basePhase + index / pulseCount) % 1;
    context.beginPath();
    context.arc(
      x,
      y,
      radius + (7 + phase * 16) / globalScale,
      0,
      Math.PI * 2,
    );
    context.strokeStyle = `rgba(${color}, ${0.3 * (1 - phase)})`;
    context.lineWidth = Math.max(0.7, 1.2 / globalScale);
    context.stroke();
  }
}

function drawGateLink(
  link: TacticalGraphLink,
  context: CanvasRenderingContext2D,
  globalScale: number = 1,
  theme: ThemeMode = "light",
): void {
  const palette = CANVAS_PALETTE[theme];
  const source = graphNode(link.source);
  const target = graphNode(link.target);
  if (!source || !target) {
    return;
  }

  context.save();
  context.lineCap = "round";
  context.beginPath();
  context.moveTo(source.x, source.y);
  context.lineTo(target.x, target.y);
  context.strokeStyle = link.activityRoute ? palette.route : palette.quietLink;
  context.lineWidth = (link.activityRoute ? 2 : 1) / globalScale;
  context.stroke();
  context.restore();
}

function drawNode(
  node: NodeObject<TacticalGraphNode>,
  context: CanvasRenderingContext2D,
  globalScale: number,
  timeMs: number | null,
  theme: ThemeMode,
): void {
  const palette = CANVAS_PALETTE[theme];
  const pilots = node.onlinePilots ?? [];
  const monitoring = pilots.some(pilot => pilot.monitoring);
  const hostiles = node.currentHostileKnown === false ? 0 : node.hostileCount;
  const onlineColor = hostiles > 0 ? palette.onlineWithHostiles : palette.online;
  const radius = (pilots.length ? 11 : 4.5) / globalScale;
  const x = node.x ?? 0;
  const y = node.y ?? 0;
  context.save();
  if (timeMs !== null && hostiles > 0) drawNodePulse(node, context, globalScale, radius, timeMs);
  if (node.isSelected || monitoring) {
    context.beginPath();
    context.arc(x, y, radius + (monitoring ? 2.7 : 3.2) / globalScale, 0, 2 * Math.PI);
    context.strokeStyle = monitoring ? palette.monitor : palette.selected;
    context.lineWidth = 2 / globalScale;
    context.stroke();
  }
  context.beginPath();
  context.arc(x, y, radius, 0, 2 * Math.PI);
  context.fillStyle = pilots.length ? onlineColor : palette.quiet;
  context.fill();
  context.textBaseline = "middle";
  context.textAlign = "center";
  if (pilots.length) {
    context.font = `650 ${(pilots.length > 99 ? 9 : 12) / globalScale}px ${MAP_FONT_FAMILY}`;
    context.fillStyle = "#fff";
    context.fillText(String(pilots.length), x, y);
  }
  if (hostiles > 0) {
    const text = `敌 ${hostiles}`;
    context.font = `650 ${11 / globalScale}px ${MAP_FONT_FAMILY}`;
    const width = context.measureText(text).width + 8 / globalScale;
    const left = x + radius + 3 / globalScale;
    const top = y - radius - 9 / globalScale;
    context.beginPath();
    context.roundRect(left, top, width, 16 / globalScale, 4 / globalScale);
    context.fillStyle = palette.hostile;
    context.fill();
    context.fillStyle = "#fff";
    context.fillText(text, left + width / 2, top + 8 / globalScale);
  }
  if (globalScale >= .65 || node.isSelected || pilots.length || hostiles > 0) {
    context.font = `${node.isSelected || pilots.length || hostiles ? 650 : 450} ${12 / globalScale}px ${MAP_FONT_FAMILY}`;
    context.textBaseline = "top";
    context.fillStyle = node.isSelected || pilots.length || hostiles ? palette.label : palette.quietLabel;
    context.strokeStyle = palette.surface;
    context.lineWidth = 3 / globalScale;
    context.lineJoin = "round";
    const labelY = y + radius + 5 / globalScale;
    if (node.isSelected) {
      const width = context.measureText(node.name).width + 8 / globalScale;
      context.beginPath();
      context.roundRect(x - width / 2, labelY - 2 / globalScale, width, 18 / globalScale, 4 / globalScale);
      context.fillStyle = theme === "dark" ? "#223951" : "#deecff";
      context.fill();
      context.fillStyle = theme === "dark" ? "#b4d5ff" : "#17487f";
    } else {
      context.strokeText(node.name, x, labelY);
    }
    context.fillText(node.name, x, labelY);
  }
  context.restore();
}

function paintNodePointerArea(node: NodeObject<TacticalGraphNode>, color: string, context: CanvasRenderingContext2D, scale: number) {
  context.fillStyle = color;
  context.beginPath();
  context.arc(node.x ?? 0, node.y ?? 0, (node.onlinePilots?.length ? 16 : 9) / scale, 0, 2 * Math.PI);
  context.fill();
}

function graphNode(value: unknown): TacticalGraphNode | null {
  return typeof value === "object" && value !== null && "id" in value
    ? (value as TacticalGraphNode)
    : null;
}

function linkActivityNodes(
  link: TacticalGraphLink,
): [TacticalGraphNode | null, TacticalGraphNode | null] {
  return [graphNode(link.source), graphNode(link.target)];
}

function linkParticleCount(link: TacticalGraphLink): number {
  if (link.kind === "hostile-intel") {
    return 3;
  }
  const [source, target] = linkActivityNodes(link);
  if ((source?.hostileCount || 0) > 0 || (target?.hostileCount || 0) > 0) {
    return 2;
  }
  if ((source?.monitorOnlineCount || 0) > 0 || (target?.monitorOnlineCount || 0) > 0) {
    return 1;
  }
  if (
    (source?.channelIntelCount || 0) > 0 ||
    (target?.channelIntelCount || 0) > 0 ||
    (source?.observationCount || 0) > 0 ||
    (target?.observationCount || 0) > 0 ||
    (source?.killCount || 0) > 0 ||
    (target?.killCount || 0) > 0
  ) {
    return 1;
  }
  return 0;
}

function linkParticleColor(link: TacticalGraphLink): string {
  if (link.kind === "hostile-intel") {
    return "rgba(214, 69, 61, 0.94)";
  }
  const [source, target] = linkActivityNodes(link);
  if ((source?.hostileCount || 0) > 0 || (target?.hostileCount || 0) > 0) {
    return "rgba(214, 69, 61, 0.82)";
  }
  if ((source?.killCount || 0) > 0 || (target?.killCount || 0) > 0) {
    return "rgba(185, 133, 40, 0.82)";
  }
  if (
    (source?.channelIntelCount || 0) > 0 ||
    (target?.channelIntelCount || 0) > 0 ||
    (source?.observationCount || 0) > 0 ||
    (target?.observationCount || 0) > 0
  ) {
    return "rgba(47, 134, 165, 0.82)";
  }
  return "rgba(47, 149, 109, 0.78)";
}

export function TacticalStarMap({
  emptyContent = "暂无实时敌对目标",
  focusSystemId,
  focusArea,
  fitSignal = 0,
  graphData,
  locationSlot,
  onLocateSystem,
  onSelectSystem,
}: TacticalStarMapProps) {
  const { theme } = useTheme();
  const containerRef = useRef<HTMLDivElement | null>(null);
  const locationTrigger = useRef<HTMLButtonElement | null>(null);
  const restoreFocus = useCallback(() => locationTrigger.current?.focus({ preventScroll: true }), []);
  const [locationOpen, setLocationOpen] = useState(false);
  const graphRef =
    useRef<ForceGraphMethods<TacticalGraphNode, TacticalGraphLink> | undefined>(undefined);
  const [size, setSize] = useState({ height: 560, width: 900 });
  const previousFitSignal = useRef(fitSignal);
  const previouslyFocused = useRef(false);
  const [motionEnabled, setMotionEnabled] = useState(() => {
    const preference = typeof window === "undefined" ||
      typeof window.matchMedia !== "function"
      ? undefined
      : window.matchMedia("(prefers-reduced-motion: reduce)");
    return !preference?.matches;
  });

  useEffect(() => {
    const element = containerRef.current;
    if (!element || typeof ResizeObserver === "undefined") {
      return undefined;
    }
    const observer = new ResizeObserver(([entry]) => {
      setSize({
        height: Math.max(1, entry.contentRect.height),
        width: Math.max(1, entry.contentRect.width),
      });
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (typeof window.matchMedia !== "function") {
      return undefined;
    }
    const preference = window.matchMedia("(prefers-reduced-motion: reduce)");
    if (!preference) {
      return undefined;
    }
    const updatePreference = () => setMotionEnabled(!preference.matches);
    preference.addEventListener?.("change", updatePreference);
    return () => preference.removeEventListener?.("change", updatePreference);
  }, []);

  const focusedNode = focusSystemId === undefined ? undefined
    : graphData.nodes.find((node) => node.kind === "system" && node.systemId === focusSystemId);
  const focusX = focusedNode?.x;
  const focusY = focusedNode?.y;
  const fitGraph = useEffectEvent((animate: boolean) => {
    const graph = graphRef.current;
    const bounds = graph?.getGraphBbox(node => node.kind !== "hostile-summary" && (!focusArea || focusArea.has(node.name)));
    if (!graph || !bounds) return;
    const x = focusX ?? (bounds.x[0] + bounds.x[1]) / 2;
    const y = focusY ?? (bounds.y[0] + bounds.y[1]) / 2;
    const width = containerRef.current?.clientWidth || size.width;
    const height = containerRef.current?.clientHeight || size.height;
    const padding = Math.min(96, Math.max(24, Math.min(width, height) * .12));
    const spanX = 2 * Math.max(x - bounds.x[0], bounds.x[1] - x, 1);
    const spanY = 2 * Math.max(y - bounds.y[0], bounds.y[1] - y, 1);
    // At natural scale the median stargate connection spans 75 pixels.
    const zoom = Math.max(.12, Math.min(1, (width - 2 * padding) / spanX, (height - 2 * padding) / spanY));
    const duration = animate && motionEnabled ? 350 : 0;
    graph.centerAt(x, y, duration);
    graph.zoom(zoom, duration);
  });
  const hasGraphData = graphData.nodes.length > 0;

  useEffect(() => {
    const graph = graphRef.current;
    if (!hasGraphData || !graph) {
      setLocationOpen(false);
      return;
    }
    const syncAnimationState = () => {
      if (document.hidden) {
        graph.pauseAnimation();
      } else {
        graph.resumeAnimation();
      }
    };

    syncAnimationState();
    document.addEventListener("visibilitychange", syncAnimationState);
    return () => {
      document.removeEventListener("visibilitychange", syncAnimationState);
      graph.pauseAnimation();
    };
  }, [hasGraphData]);

  useEffect(() => {
    if (!hasGraphData) {
      previouslyFocused.current = false;
      return undefined;
    }
    const explicitReset = previousFitSignal.current !== fitSignal;
    const lostFocus = previouslyFocused.current && focusX === undefined;
    previouslyFocused.current = focusX !== undefined;
    if (lostFocus && !explicitReset) return;
    previousFitSignal.current = fitSignal;
    const timer = window.setTimeout(() => fitGraph(explicitReset || focusX !== undefined), 80);
    return () => window.clearTimeout(timer);
  }, [fitSignal, focusSystemId, focusX, focusY, hasGraphData]);

  const linkColor = useMemo(() => CANVAS_PALETTE[theme].quietLink, [theme]);
  const animatedNodePainter = useCallback((
    node: NodeObject<TacticalGraphNode>,
    context: CanvasRenderingContext2D,
    globalScale: number,
  ) => {
    drawNode(node, context, globalScale, motionEnabled ? animationTime() : null, theme);
  }, [motionEnabled, theme]);
  const selected = graphData.nodes.find(node => node.isSelected && node.kind !== "hostile-summary");
  const neighbors = useMemo(() => {
    if (!selected) return [];
    const byId = new Map(graphData.nodes.filter(node => node.kind !== "hostile-summary").map(node => [node.systemId, node]));
    let adjacent = selected.neighbors;
    if (!adjacent) {
      const names = new Set<string>();
      for (const link of graphData.links) {
        if (link.kind === "hostile-intel") continue;
        const source = graphNode(link.source)?.id ?? link.source;
        const target = graphNode(link.target)?.id ?? link.target;
        if (source === selected.id) names.add(target);
        if (target === selected.id) names.add(source);
      }
      adjacent = graphData.nodes.flatMap(node => names.has(node.id) && typeof node.systemId === "number"
        ? [{ name: node.name, systemId: node.systemId }] : []).sort((a, b) => a.name.localeCompare(b.name));
    }
    return adjacent.map(gate => {
      const node = byId.get(gate.systemId);
      const known = node?.currentHostileKnown ?? ((node?.hostileCount ?? 0) > 0);
      return { ...gate, online: node?.onlinePilots?.length ?? 0, hostiles: known && node ? node.hostileCount : null };
    });
  }, [selected, graphData.nodes, graphData.links]);
  const closeDetails = useCallback(() => {
    onSelectSystem(null);
    restoreFocus();
  }, [onSelectSystem, restoreFocus]);
  const locationOptions = useMemo(() => locationOpen
    ? graphData.nodes.filter(node => node.kind !== "hostile-summary").sort((a, b) =>
        Number(b.isSelected) - Number(a.isSelected) || a.name.localeCompare(b.name))
    : [], [graphData.nodes, locationOpen]);
  const locationName = selected?.name ?? "全部星系";
  const selectNode = useCallback((node: TacticalGraphNode) => {
    if (typeof node.systemId === "number") onSelectSystem(node.systemId);
  }, [onSelectSystem]);

  return (
    <div
      className={`tactical-star-map ${motionEnabled ? "is-motion-enabled" : "reduce-motion"}`}
      data-testid="tactical-star-map"
    >
      {locationSlot && createPortal(
        <DropdownMenu open={locationOpen} onOpenChange={setLocationOpen}>
          <DropdownMenuTrigger asChild>
            <Button ref={locationTrigger} variant="outline" disabled={!hasGraphData} aria-label={`定位星系，当前${locationName}`}>
              <MapPin data-icon="inline-start" aria-hidden="true" />
              <span className="truncate">{locationName}</span>
              <ChevronDown data-icon="inline-end" aria-hidden="true" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent sideOffset={5} collisionPadding={8} aria-label="定位星系"
            className="map-location-menu"
            onCloseAutoFocus={event => { if (document.querySelector(".system-inspector, .system-inspector-sheet")) event.preventDefault(); }}>
            <DropdownMenuGroup>
              {locationOptions.map(node => (
                <DropdownMenuItem key={node.id} textValue={node.name} className="map-location-option"
                  aria-current={node.isSelected || undefined}
                  aria-label={node.hostileCount > 0 ? `${node.name}，${node.hostileCount} 名敌对` : node.name}
                  onSelect={() => {
                    selectNode(node);
                    onLocateSystem?.(node.name);
                  }}>
                  <span className="map-location-check" aria-hidden="true">
                    {node.isSelected && <Check />}
                  </span>
                  <span className="truncate">{node.name}</span>
                  {node.hostileCount > 0 && <Badge variant="destructive" className="map-location-threat" aria-hidden="true">
                    敌 {node.hostileCount}
                  </Badge>}
                </DropdownMenuItem>
              ))}
            </DropdownMenuGroup>
          </DropdownMenuContent>
        </DropdownMenu>, locationSlot)}
      <div className="tactical-plot" ref={containerRef}>
      {hasGraphData ? <ForceGraph2D<TacticalGraphNode, TacticalGraphLink>
        ref={graphRef}
        graphData={graphData}
        nodeId="id"
        linkSource="source"
        linkTarget="target"
        width={size.width}
        height={size.height}
        backgroundColor="rgba(0,0,0,0)"
        autoPauseRedraw={!motionEnabled}
        cooldownTicks={0}
        enableNodeDrag={false}
        enablePanInteraction
        enablePointerInteraction
        enableZoomInteraction
        linkColor={linkColor}
        linkDirectionalParticles={motionEnabled ? linkParticleCount : 0}
        linkDirectionalParticleColor={linkParticleColor}
        linkDirectionalParticleSpeed={0.0035}
        linkDirectionalParticleWidth={1.7}
        linkCanvasObject={(link, context, globalScale) =>
          drawGateLink(link, context, globalScale, theme)}
        linkCanvasObjectMode={() => "replace"}
        maxZoom={9}
        minZoom={0.12}
        nodeCanvasObject={animatedNodePainter}
        nodePointerAreaPaint={paintNodePointerArea}
        nodeVisibility={(node) => node.kind !== "hostile-summary"}
        linkVisibility={(link) => link.kind !== "hostile-intel"}
        onNodeClick={selectNode}
      /> : <div className="tactical-star-map-empty">{emptyContent}</div>}
      </div>
      {selected && <SystemInspector system={selected} neighbors={neighbors} onSelect={onSelectSystem}
        onClose={closeDetails} restoreFocus={restoreFocus} />}
    </div>
  );
}
