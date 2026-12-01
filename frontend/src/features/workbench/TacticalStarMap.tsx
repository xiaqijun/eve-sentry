import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { DropdownMenu } from "radix-ui";
import { ActionMenuItem, Avatar, Button, Drawer, Empty, Tag, Tooltip } from "@/components/ui";
import { ChevronDown, ExternalLink, MapPin } from "lucide-react";
import ForceGraph2D, {
  type ForceGraphMethods,
  type NodeObject,
} from "react-force-graph-2d";

import type {
  TacticalGraphData,
  TacticalGraphLink,
  TacticalGraphNode,
  TacticalHostileIntel,
} from "./tacticalGraph";
import {
  HOSTILE_SUMMARY_CARD_HEIGHT,
  HOSTILE_SUMMARY_CARD_WIDTH,
  layoutHostileSummaryNodes,
  type HostileLayoutRect,
} from "./hostileCardLayout";
import { type ThemeMode, useTheme } from "../shell/ThemeContext";

interface TacticalStarMapProps {
  emptyContent?: ReactNode;
  focusSystemId?: number;
  fitSignal?: number;
  graphData: TacticalGraphData;
  locationSlot?: HTMLElement | null;
  onLocateSystem?: (name: string) => void;
  onSelectSystem: (systemId: number | null) => void;
}

const HOSTILE_PORTRAIT_SIZE = 48;
const MAP_FONT_FAMILY = 'system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif';
const HOSTILE_CARD_DRAW_SCALE = 0.8;
const portraitCache = new Map<number, HTMLImageElement>();

const CANVAS_PALETTE: Record<ThemeMode, {
  cardBackground: string;
  cardBorder: string;
  cardShadow: string;
  mutedText: string;
  nodeLabel: string;
  nodeStroke: string;
  portraitBackground: string;
  portraitBorder: string;
  portraitText: string;
  quietLabel: string;
  quietLink: string;
  hostileBackground: string;
  hostileForeground: string;
  selected: string;
  selectedGlow: string;
  text: string;
}> = {
  light: {
    cardBackground: "rgba(255, 255, 255, 0.98)",
    cardBorder: "#dedee3",
    cardShadow: "rgba(32, 32, 35, 0.16)",
    mutedText: "#52525a",
    nodeLabel: "#202023",
    nodeStroke: "rgba(255,255,255,0.96)",
    portraitBackground: "#efeff2",
    portraitBorder: "#dedee3",
    portraitText: "#66666e",
    quietLabel: "#62626b",
    quietLink: "rgba(96, 96, 105, 0.32)",
    hostileBackground: "#fde8e7",
    hostileForeground: "#b42318",
    selected: "#0068ce",
    selectedGlow: "rgba(0, 104, 206, 0.12)",
    text: "#202023",
  },
  dark: {
    cardBackground: "rgba(39, 39, 43, 0.98)",
    cardBorder: "#414146",
    cardShadow: "rgba(0, 0, 0, 0.42)",
    mutedText: "#ababb4",
    nodeLabel: "#f2f2f5",
    nodeStroke: "#1b1b1e",
    portraitBackground: "#323236",
    portraitBorder: "#414146",
    portraitText: "#b5b5bd",
    quietLabel: "#ababb4",
    quietLink: "rgba(155, 155, 166, 0.42)",
    hostileBackground: "#452326",
    hostileForeground: "#ff8b81",
    selected: "#83baff",
    selectedGlow: "rgba(131, 186, 255, 0.16)",
    text: "#f2f2f5",
  },
};

function portraitFor(characterId: number | null): HTMLImageElement | null {
  if (characterId === null || typeof Image === "undefined") {
    return null;
  }
  const cached = portraitCache.get(characterId);
  if (cached) {
    return cached;
  }
  const image = new Image();
  image.decoding = "async";
  image.src = `https://images.evetech.net/characters/${characterId}/portrait?size=64`;
  portraitCache.set(characterId, image);
  return image;
}

function fitCanvasText(
  context: CanvasRenderingContext2D,
  value: string,
  maxWidth: number,
): string {
  if (context.measureText(value).width <= maxWidth) {
    return value;
  }
  let result = value;
  while (result.length > 1 && context.measureText(`${result}...`).width > maxWidth) {
    result = result.slice(0, -1);
  }
  return `${result}...`;
}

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

function drawHostilePortrait(
  intel: TacticalHostileIntel | undefined,
  context: CanvasRenderingContext2D,
  x: number,
  y: number,
  theme: ThemeMode,
): void {
  const palette = CANVAS_PALETTE[theme];
  context.fillStyle = palette.portraitBackground;
  context.fillRect(x, y, HOSTILE_PORTRAIT_SIZE, HOSTILE_PORTRAIT_SIZE);
  const portrait = portraitFor(intel?.characterId ?? null);
  if (portrait?.complete && portrait.naturalWidth > 0) {
    context.drawImage(
      portrait,
      x,
      y,
      HOSTILE_PORTRAIT_SIZE,
      HOSTILE_PORTRAIT_SIZE,
    );
  } else {
    context.fillStyle = palette.portraitText;
    context.font = `700 20px ${MAP_FONT_FAMILY}`;
    context.textAlign = "center";
    context.textBaseline = "middle";
    context.fillText((intel?.name || "?").slice(0, 1).toUpperCase(), x + 24, y + 24);
  }
  context.strokeStyle = palette.portraitBorder;
  context.lineWidth = 1;
  context.strokeRect(x, y, HOSTILE_PORTRAIT_SIZE, HOSTILE_PORTRAIT_SIZE);
}

function drawHostileCard(
  node: NodeObject<TacticalGraphNode>,
  context: CanvasRenderingContext2D,
  globalScale: number,
  timeMs: number,
  theme: ThemeMode,
): void {
  const intel = node.hostileIntel;
  if (node.hostileCardHidden) {
    return;
  }
  const cardWidth = HOSTILE_SUMMARY_CARD_WIDTH / HOSTILE_CARD_DRAW_SCALE;
  const cardHeight = HOSTILE_SUMMARY_CARD_HEIGHT / HOSTILE_CARD_DRAW_SCALE;
  const x = -cardWidth / 2;
  const y = -cardHeight / 2;
  const cardX = Number(node.x || 0);
  const cardY = Number(node.y || 0);
  const palette = CANVAS_PALETTE[theme];
  const hostileCount = Math.max(0, node.hostileCount);
  const extraCount = Math.max(0, hostileCount - 1);
  const pilotName = intel?.name || "人员名单未获取";
  const corporation = intel?.corporation || "未解析军团";
  const alliance = intel?.alliance || `${hostileCount} 名敌对信号`;

  context.save();
  context.translate(cardX, cardY);
  context.scale(
    HOSTILE_CARD_DRAW_SCALE / globalScale,
    HOSTILE_CARD_DRAW_SCALE / globalScale,
  );
  context.shadowColor = palette.cardShadow;
  context.shadowBlur = 12;
  context.shadowOffsetY = 4;
  context.fillStyle = palette.cardBackground;
  context.fillRect(x, y, cardWidth, cardHeight);
  context.shadowColor = "transparent";
  context.strokeStyle = node.isSelected ? palette.selected : palette.cardBorder;
  context.lineWidth = node.isSelected ? 2 : 1;
  context.strokeRect(x, y, cardWidth, cardHeight);
  context.fillStyle = "#d6453d";
  context.fillRect(x, y, 4, cardHeight);

  drawHostilePortrait(intel, context, x + 12, y + 16, theme);

  context.font = `700 12px ${MAP_FONT_FAMILY}`;
  context.textAlign = "left";
  context.textBaseline = "middle";
  context.fillStyle = palette.text;
  context.fillText(fitCanvasText(context, pilotName, cardWidth - 82), x + 70, y + 18);

  context.font = `500 9px ${MAP_FONT_FAMILY}`;
  context.textAlign = "left";
  context.fillStyle = palette.mutedText;
  context.fillText(
    fitCanvasText(context, corporation, 104),
    x + 70,
    y + 39,
  );
  context.fillText(
    fitCanvasText(context, alliance, extraCount > 0 ? 76 : 104),
    x + 70,
    y + 57,
  );

  if (extraCount > 0) {
    const badge = `+${extraCount}`;
    context.font = `700 9px ${MAP_FONT_FAMILY}`;
    context.textAlign = "center";
    context.fillStyle = palette.hostileBackground;
    context.fillRect(x + cardWidth - 42, y + 47, 30, 18);
    context.fillStyle = palette.hostileForeground;
    context.fillText(badge, x + cardWidth - 27, y + 56);
  }

  context.restore();
}

function nodeColor(node: TacticalGraphNode): string {
  if (node.hostileCount > 0) {
    return "#d6453d";
  }
  if ((node.killCount ?? 0) > 0) {
    return "#b98528";
  }
  if (node.channelIntelCount > 0 || node.observationCount > 0) {
    return "#2f86a5";
  }
  if (node.monitorOnlineCount > 0) {
    return "#2f956d";
  }
  return "#7b898d";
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

  const isLossHot = (source.killCount ?? 0) > 0 || (target.killCount ?? 0) > 0;
  const isHot = source.hostileCount > 0 || target.hostileCount > 0;
  const isSelected = source.isSelected || target.isSelected;
  const x1 = Number(source.x || 0);
  const y1 = Number(source.y || 0);
  const x2 = Number(target.x || 0);
  const y2 = Number(target.y || 0);

  context.save();
  context.lineCap = "round";
  if (link.kind === "hostile-intel") {
    if (target.hostileCardHidden) {
      context.restore();
      return;
    }
    const deltaX = x2 - x1;
    const deltaY = y2 - y1;
    const horizontal = Math.abs(deltaX) >= Math.abs(deltaY);
    const targetX = horizontal
      ? x2 - Math.sign(deltaX || 1) * HOSTILE_SUMMARY_CARD_WIDTH / 2 / globalScale
      : x2;
    const targetY = horizontal
      ? y2
      : y2 - Math.sign(deltaY || 1) * HOSTILE_SUMMARY_CARD_HEIGHT / 2 / globalScale;
    const midpointX = x1 + (targetX - x1) * 0.52;
    const midpointY = y1 + (targetY - y1) * 0.52;
    context.beginPath();
    context.moveTo(x1, y1);
    context.lineTo(horizontal ? midpointX : x1, horizontal ? y1 : midpointY);
    context.lineTo(horizontal ? midpointX : targetX, horizontal ? targetY : midpointY);
    context.lineTo(targetX, targetY);
    context.strokeStyle = "rgba(214, 69, 61, 0.72)";
    context.lineWidth = Math.max(1.4, 1.6 / globalScale);
    context.setLineDash?.([5 / globalScale, 4 / globalScale]);
    context.stroke();
    context.setLineDash?.([]);
    context.beginPath();
    context.arc(targetX, targetY, 2.4 / globalScale, 0, Math.PI * 2);
    context.fillStyle = "#d6453d";
    context.fill();
    context.restore();
    return;
  }
  context.beginPath();
  context.moveTo(x1, y1);
  context.lineTo(x2, y2);
  context.strokeStyle = isHot
    ? "rgba(214, 69, 61, 0.65)"
    : isLossHot
      ? "rgba(185, 133, 40, 0.55)"
      : isSelected
        ? palette.selected
        : palette.quietLink;
  context.lineWidth = isSelected ? 2.2 : isHot || isLossHot ? 1.5 : 1;
  context.stroke();
  context.restore();
}

function drawNode(
  node: NodeObject<TacticalGraphNode>,
  context: CanvasRenderingContext2D,
  globalScale: number,
  timeMs: number = 0,
  theme: ThemeMode = "light",
): void {
  const palette = CANVAS_PALETTE[theme];
  if (node.kind === "hostile-summary") {
    drawHostileCard(node, context, globalScale, timeMs, theme);
    return;
  }
  const label = node.freshness === "unknown" ? `${node.name}（上次）` : node.name;
  const color = nodeColor(node);
  const lossCount = Math.max(0, node.killCount ?? 0);
  const isActive = node.hostileCount > 0 || lossCount > 0 || node.channelIntelCount > 0;
  const radius = node.isSelected ? 7.4 : node.hostileCount > 0 ? 6.5 : isActive ? 5.6 : 4.6;
  const fontSize = Math.max(8, 11 / globalScale);
  const x = Number(node.x || 0);
  const y = Number(node.y || 0);

  context.save();
  drawNodePulse(node, context, globalScale, radius, timeMs);
  if (node.isSelected || node.hostileCount > 0) {
    context.beginPath();
    context.arc(x, y, radius + (node.isSelected ? 9 : 7), 0, Math.PI * 2);
    context.fillStyle = node.isSelected
      ? palette.selectedGlow
      : "rgba(214, 69, 61, 0.08)";
    context.fill();
    context.strokeStyle = node.isSelected
      ? palette.selected
      : "rgba(214, 69, 61, 0.24)";
    context.lineWidth = 1;
    context.stroke();
  }

  context.beginPath();
  context.arc(x, y, radius, 0, Math.PI * 2);
  context.fillStyle = color;
  context.fill();
  context.lineWidth = node.isSelected ? 2 : 1.2;
  context.strokeStyle = node.isSelected ? palette.selected : palette.nodeStroke;
  context.stroke();

  if (globalScale >= 0.5 || node.hostileCount > 0 || node.isSelected) {
    context.font = `600 ${fontSize}px ${MAP_FONT_FAMILY}`;
    context.textAlign = "center";
    context.textBaseline = "top";
    context.fillStyle = node.isSelected || isActive ? palette.nodeLabel : palette.quietLabel;
    context.fillText(label, x, y + radius + 3);
  }

  if (node.hostileCount > 0 || lossCount > 0) {
    const badgeText = node.hostileCount > 0 ? String(node.hostileCount) : String(lossCount);
    const badgeRadius = Math.max(4.2, 5.2 / globalScale);
    const badgeX = x + radius + 2;
    const badgeY = y - radius - 2;
    context.beginPath();
    context.arc(badgeX, badgeY, badgeRadius, 0, Math.PI * 2);
    context.fillStyle = node.hostileCount > 0 ? "#bb342d" : "#9c701c";
    context.fill();
    context.font = `700 ${Math.max(6, 7 / globalScale)}px "Segoe UI", sans-serif`;
    context.textAlign = "center";
    context.textBaseline = "middle";
    context.fillStyle = "#ffffff";
    context.fillText(badgeText, badgeX, badgeY + 0.3);
  }
  context.restore();
}

function paintNodePointerArea(
  node: NodeObject<TacticalGraphNode>,
  color: string,
  context: CanvasRenderingContext2D,
  globalScale: number = 1,
): void {
  context.fillStyle = color;
  if (node.kind === "hostile-summary") {
    if (node.hostileCardHidden) {
      return;
    }
    context.fillRect(
      Number(node.x || 0) - HOSTILE_SUMMARY_CARD_WIDTH / 2 / globalScale,
      Number(node.y || 0) - HOSTILE_SUMMARY_CARD_HEIGHT / 2 / globalScale,
      HOSTILE_SUMMARY_CARD_WIDTH / globalScale,
      HOSTILE_SUMMARY_CARD_HEIGHT / globalScale,
    );
    return;
  }
  context.beginPath();
  context.arc(Number(node.x || 0), Number(node.y || 0), 18, 0, Math.PI * 2);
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

function linkParticleSpeed(link: TacticalGraphLink): number {
  return link.kind === "hostile-intel" ? 0.008 : 0.0035;
}

function linkParticleWidth(link: TacticalGraphLink): number {
  return link.kind === "hostile-intel" ? 2.4 : 1.7;
}

function portraitUrl(characterId: number | null): string | undefined {
  return characterId === null
    ? undefined
    : `https://images.evetech.net/characters/${characterId}/portrait?size=64`;
}

function visibleOverlayRects(container: HTMLDivElement | null): HostileLayoutRect[] {
  const stage = container?.closest(".star-map-stage");
  if (!container || !stage) {
    return [];
  }
  const canvasRect = container.getBoundingClientRect();
  return Array.from(
    stage.querySelectorAll<HTMLElement>(
      ".star-map-status, .star-map-legend, .star-map-tools, .star-map-selection",
    ),
  ).map((element) => {
    const rect = element.getBoundingClientRect();
    return {
      x: rect.left - canvasRect.left,
      y: rect.top - canvasRect.top,
      width: rect.width,
      height: rect.height,
    };
  }).filter((rect) => rect.width > 0 && rect.height > 0);
}

export function TacticalStarMap({
  emptyContent = "暂无实时敌对目标",
  focusSystemId,
  fitSignal = 0,
  graphData,
  locationSlot,
  onLocateSystem,
  onSelectSystem,
}: TacticalStarMapProps) {
  const { theme } = useTheme();
  const containerRef = useRef<HTMLDivElement | null>(null);
  const locationTrigger = useRef<HTMLButtonElement | null>(null);
  const detailFromMenu = useRef(false);
  const [locationOpen, setLocationOpen] = useState(false);
  const graphRef =
    useRef<ForceGraphMethods<TacticalGraphNode, TacticalGraphLink> | undefined>(undefined);
  const [size, setSize] = useState({ height: 560, width: 900 });
  const [expandedHostileSystemId, setExpandedHostileSystemId] = useState<number | null>(null);
  const [hostileDetailSystemId, setHostileDetailSystemId] = useState<number | null>(null);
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
        height: Math.max(420, entry.contentRect.height),
        width: Math.max(280, entry.contentRect.width),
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

  useEffect(() => {
    if (expandedHostileSystemId === null || graphData.nodes.some((node) =>
      node.kind === "hostile-summary" && node.systemId === expandedHostileSystemId
    )) {
      return;
    }
    setExpandedHostileSystemId(null);
    setHostileDetailSystemId(null);
  }, [expandedHostileSystemId, graphData.nodes]);

  const hasHostileCards = graphData.nodes.some(
    (node) => node.kind === "hostile-summary",
  );
  const fitPadding = hasHostileCards
    ? Math.min(200, Math.max(96, size.width * 0.2))
    : Math.min(96, Math.max(48, size.width * 0.15));
  const focusedNode = graphData.nodes.find((node) => node.kind === "system" && node.systemId === focusSystemId);
  const focusX = focusedNode?.x;
  const focusY = focusedNode?.y;
  const fitGraph = useCallback((duration = 650) => {
    if (typeof focusX === "number" && typeof focusY === "number") {
      graphRef.current?.centerAt(focusX, focusY, duration);
      graphRef.current?.zoom(1.6, duration);
    } else {
      graphRef.current?.zoomToFit(duration, fitPadding);
    }
  }, [fitPadding, focusX, focusY]);
  const hasGraphData = graphData.nodes.length > 0;

  useEffect(() => {
    const syncAnimationState = () => {
      if (hasGraphData && !document.hidden) {
        graphRef.current?.resumeAnimation();
      } else {
        graphRef.current?.pauseAnimation();
      }
    };

    syncAnimationState();
    document.addEventListener("visibilitychange", syncAnimationState);
    return () => {
      document.removeEventListener("visibilitychange", syncAnimationState);
      graphRef.current?.pauseAnimation();
    };
  }, [hasGraphData]);

  useEffect(() => {
    if (!hasGraphData) {
      return undefined;
    }
    const quickFit = window.setTimeout(() => fitGraph(0), 80);
    const settledFit = window.setTimeout(() => fitGraph(motionEnabled ? 650 : 0), 360);
    return () => {
      window.clearTimeout(quickFit);
      window.clearTimeout(settledFit);
    };
  }, [fitGraph, fitSignal, hasGraphData, motionEnabled]);

  const linkColor = useMemo(() => CANVAS_PALETTE[theme].quietLink, [theme]);
  const animatedNodePainter = useCallback((
    node: NodeObject<TacticalGraphNode>,
    context: CanvasRenderingContext2D,
    globalScale: number,
  ) => {
    drawNode(node, context, globalScale, motionEnabled ? animationTime() : 0, theme);
  }, [motionEnabled, theme]);
  const layoutHostileCards = useCallback((
    _context: CanvasRenderingContext2D,
    globalScale: number,
  ) => {
    const graph = graphRef.current;
    if (!graph) {
      return;
    }
    graphData.nodes.forEach((node) => {
      if (node.kind === "hostile-summary") {
        node.hostileCardHidden = node.systemId !== expandedHostileSystemId;
      }
    });
    if (expandedHostileSystemId === null) {
      return;
    }
    layoutHostileSummaryNodes(
      graphData.nodes.filter((node) =>
        node.kind !== "hostile-summary" || node.systemId === expandedHostileSystemId
      ),
      size.width,
      size.height,
      globalScale,
      {
        graphToScreen: (x, y) => graph.graph2ScreenCoords(x, y),
        screenToGraph: (x, y) => graph.screen2GraphCoords(x, y),
      },
      visibleOverlayRects(containerRef.current),
    );
  }, [expandedHostileSystemId, graphData.nodes, size.height, size.width]);
  const selectedHostileSummary = useMemo(() => graphData.nodes.find((node) =>
    node.kind === "hostile-summary" && node.systemId === hostileDetailSystemId,
  ), [graphData.nodes, hostileDetailSystemId]);
  const selectedHostiles = selectedHostileSummary?.hostileMembers || [];
  const unresolvedHostileCount = Math.max(
    0,
    (selectedHostileSummary?.hostileCount || 0) - selectedHostiles.length,
  );
  const closeHostileDetail = useCallback(() => setHostileDetailSystemId(null), []);
  const locationOptions = useMemo(() => locationOpen
    ? graphData.nodes.filter(node => node.kind !== "hostile-summary").sort((a, b) => a.name.localeCompare(b.name))
    : [], [graphData.nodes, locationOpen]);
  const locationName = graphData.nodes.find(node => node.kind !== "hostile-summary" && node.isSelected)?.name ?? "全部星系";
  const selectNode = useCallback((node: TacticalGraphNode) => {
    const systemId = typeof node.systemId === "number" ? node.systemId : null;
    onSelectSystem(systemId);
    if (systemId === null) {
      setExpandedHostileSystemId(null);
      setHostileDetailSystemId(null);
      return;
    }
    if (node.kind === "hostile-summary") {
      setHostileDetailSystemId(systemId);
      return;
    }
    if (node.hostileCount > 0) {
      setExpandedHostileSystemId(systemId);
      setHostileDetailSystemId(systemId);
    } else {
      setExpandedHostileSystemId(null);
      setHostileDetailSystemId(null);
    }
  }, [onSelectSystem]);

  return (
    <div
      className={`tactical-star-map ${motionEnabled ? "is-motion-enabled" : "reduce-motion"}`}
      data-testid="tactical-star-map"
      ref={containerRef}
    >
      {locationSlot && createPortal(
        <DropdownMenu.Root open={locationOpen} onOpenChange={setLocationOpen}>
          <DropdownMenu.Trigger ref={locationTrigger} disabled={!hasGraphData}
            className="ui-btn ui-btn-outline inline-flex items-center gap-2 px-3 py-1"
            aria-label={`定位星系，当前${locationName}`}>
            <MapPin size={15} aria-hidden="true" />{locationName}<ChevronDown size={14} aria-hidden="true" />
          </DropdownMenu.Trigger>
          <DropdownMenu.Portal>
            <DropdownMenu.Content align="start" sideOffset={5} collisionPadding={8} aria-label="定位星系"
              className="ui-menu-content overflow-y-auto" style={{ maxHeight: "min(22rem, var(--radix-dropdown-menu-content-available-height))" }}
              onCloseAutoFocus={event => { if (detailFromMenu.current) event.preventDefault(); }}>
              {locationOptions.map(node => (
                <ActionMenuItem key={node.id} textValue={node.name} onSelect={() => {
                  detailFromMenu.current = node.hostileCount > 0 && graphData.nodes.some(
                    item => item.kind === "hostile-summary" && item.systemId === node.systemId,
                  );
                  onLocateSystem?.(node.name);
                  selectNode(node);
                }}>
                  {node.name}{node.hostileCount > 0 && <span className="ms-auto ps-3">{node.hostileCount} 名敌对</span>}
                </ActionMenuItem>
              ))}
            </DropdownMenu.Content>
          </DropdownMenu.Portal>
        </DropdownMenu.Root>, locationSlot)}
      {graphData.nodes.length === 0 ? (
        <div className="tactical-star-map-empty">{emptyContent}</div>
      ) : null}
      <ForceGraph2D<TacticalGraphNode, TacticalGraphLink>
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
        linkDirectionalParticleSpeed={linkParticleSpeed}
        linkDirectionalParticleWidth={linkParticleWidth}
        linkCanvasObject={(link, context, globalScale) =>
          drawGateLink(link, context, globalScale, theme)}
        linkCanvasObjectMode={() => "replace"}
        linkVisibility={(link) => {
          if (link.kind !== "hostile-intel") {
            return true;
          }
          return !graphNode(link.target)?.hostileCardHidden;
        }}
        linkWidth={(link) => {
          const source = graphNode(link.source);
          const target = graphNode(link.target);
          return source?.isSelected || target?.isSelected
            ? 1.9
            : 1.05;
        }}
        maxZoom={9}
        minZoom={0.12}
        nodeCanvasObject={animatedNodePainter}
        nodePointerAreaPaint={paintNodePointerArea}
        nodeVisibility={(node) => node.kind !== "hostile-summary" || !node.hostileCardHidden}
        onNodeClick={selectNode}
        onRenderFramePre={layoutHostileCards}
      />
      <Drawer
        className="hostile-detail-drawer"
        footer={null}
        title={selectedHostileSummary
          ? `${selectedHostileSummary.name} · 敌对详情`
          : "敌对详情"}
        open={Boolean(selectedHostileSummary)}
        width={440}
        onClose={closeHostileDetail}
        restoreFocus={detailFromMenu.current ? () => {
          detailFromMenu.current = false;
          locationTrigger.current?.focus({ preventScroll: true });
        } : undefined}
      >
        <div className="hostile-detail-summary">
          <span>当前侦测</span>
          <strong>{selectedHostileSummary?.hostileCount || 0} 名敌对{selectedHostileSummary?.freshness === "unknown" ? "（上次，采集状态未知）" : ""}</strong>
          <Tag color="red">实时态势</Tag>
        </div>
        {selectedHostiles.length > 0 ? (
          <ul className="hostile-detail-list">
            {selectedHostiles.map((intel) => (
                <li className="ui-list-item" key={`${intel.characterId ?? "unknown"}:${intel.name}`}>
                  <div className="hostile-detail-item">
                    <Avatar size={44}>
                      {portraitUrl(intel.characterId) ? (
                        <img
                          alt=""
                          src={portraitUrl(intel.characterId)}
                        />
                      ) : intel.name.slice(0, 1).toUpperCase()}
                    </Avatar>
                    <div className="hostile-detail-identity">
                      <div>
                        <strong>{intel.name}</strong>
                      </div>
                      <span title={intel.corporation}>军团 · {intel.corporation}</span>
                      <span title={intel.alliance}>联盟 · {intel.alliance}</span>
                    </div>
                    {intel.characterId !== null ? (
                      <Tooltip content="在 zKillboard 查看战报">
                        <Button asChild size="sm" variant="outline" className="hostile-detail-zkill">
                          <a aria-label={`查看 ${intel.name} 的 zKillboard 战报`}
                            href={`https://zkillboard.com/character/${intel.characterId}/`} rel="noopener noreferrer" target="_blank">
                            <ExternalLink size={14} aria-hidden="true" />
                          </a>
                        </Button>
                      </Tooltip>
                    ) : null}
                  </div>
                </li>
            ))}
          </ul>
        ) : (
          <Empty description="已发现敌对信号，尚未收到可用人员名单" />
        )}
        {unresolvedHostileCount > 0 ? (
          <div className="hostile-detail-unresolved">
            另有 {unresolvedHostileCount} 名敌对信号未匹配到人员名单
          </div>
        ) : null}
      </Drawer>
    </div>
  );
}
