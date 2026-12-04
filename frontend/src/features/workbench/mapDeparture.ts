import type { TacticalGraphData, TacticalGraphLink, TacticalGraphNode } from "./tacticalGraph";

const GATE_RETRACT_MS = 360;
const NODE_FADE_MS = 140;
const NODE_INTERVAL_MS = 75;
const MAX_NODE_STAGGER_MS = 420;

type Point = Pick<TacticalGraphNode, "id" | "x" | "y">;
type DepartingNode = Point & { fadesAt: number };
type DepartingGate = { key: string; from: Point; to: Point; startsAt: number };

export interface MapDeparture {
  nodes: DepartingNode[];
  gates: DepartingGate[];
  endsAt: number;
}

function endpointId(endpoint: string | Point): string {
  return typeof endpoint === "string" ? endpoint : endpoint.id;
}

function gateEndpoints(link: TacticalGraphLink) {
  const source = endpointId(link.source);
  const target = endpointId(link.target);
  return { source, target, key: source < target ? source + "\0" + target : target + "\0" + source };
}

function point({ id, x, y }: Point): Point {
  return { id, x, y };
}

export function planDeparture(
  previous: TacticalGraphData,
  current: TacticalGraphData,
  ongoing: MapDeparture | null,
  now: number,
  isNodeDrawn: (id: string) => boolean,
  isGateDrawn: (source: string, target: string) => boolean,
): MapDeparture | null {
  const currentNodes = new Set(current.nodes.map(node => node.id));
  const currentGates = new Set(current.links.filter(link => link.kind !== "hostile-intel").map(link => gateEndpoints(link).key));
  const previousNodes = new Map(previous.nodes.map(node => [node.id, node]));
  const removedNodes = previous.nodes.filter(node => node.kind !== "hostile-summary"
    && !currentNodes.has(node.id) && isNodeDrawn(node.id)).reverse();
  const removedGates = previous.links.filter(link => link.kind !== "hostile-intel").map(gateEndpoints)
    .filter(gate => !currentGates.has(gate.key) && isGateDrawn(gate.source, gate.target));
  const linkedNodes = new Set(removedGates.flatMap(gate => [gate.source, gate.target]));
  const spacing = Math.min(NODE_INTERVAL_MS, MAX_NODE_STAGGER_MS / Math.max(1, removedNodes.length - 1));
  const newDepartures = removedNodes.map((node, index) => ({
    ...point(node), fadesAt: now + (linkedNodes.has(node.id) ? GATE_RETRACT_MS : 0) + index * spacing,
  }));
  const fadesAt = new Map(newDepartures.map(node => [node.id, node.fadesAt]));
  const nodes = [
    ...(ongoing?.nodes ?? []).filter(node => !currentNodes.has(node.id) && now < node.fadesAt + NODE_FADE_MS),
    ...newDepartures,
  ];
  const returningNodes = new Set((ongoing?.nodes ?? []).filter(node => currentNodes.has(node.id)).map(node => node.id));
  const gates = (ongoing?.gates ?? []).filter(gate => !currentGates.has(gate.key) && now < gate.startsAt + GATE_RETRACT_MS
    && !returningNodes.has(gate.from.id) && !returningNodes.has(gate.to.id));

  for (const { source, target, key } of removedGates) {
    const a = previousNodes.get(source);
    const b = previousNodes.get(target);
    if (!a || !b) continue;
    const keepSource = (fadesAt.get(source) ?? Infinity) >= (fadesAt.get(target) ?? Infinity);
    gates.push({ key, from: point(keepSource ? a : b), to: point(keepSource ? b : a), startsAt: now });
  }
  if (!nodes.length && !gates.length) return null;
  return {
    nodes, gates,
    endsAt: Math.max(
      nodes.reduce((end, node) => Math.max(end, node.fadesAt + NODE_FADE_MS), now),
      gates.reduce((end, gate) => Math.max(end, gate.startsAt + GATE_RETRACT_MS), now),
    ),
  };
}

export function drawDeparture(
  departure: MapDeparture,
  context: CanvasRenderingContext2D,
  scale: number,
  now: number,
  colors: { quiet: string; quietLink: string },
): void {
  context.save();
  context.strokeStyle = colors.quietLink;
  context.lineWidth = 1 / scale;
  context.lineCap = "round";
  for (const gate of departure.gates) {
    const remaining = Math.max(0, 1 - (now - gate.startsAt) / GATE_RETRACT_MS);
    if (remaining === 0) continue;
    context.globalAlpha = .75 * remaining;
    context.beginPath();
    context.moveTo(gate.from.x, gate.from.y);
    context.lineTo(gate.from.x + (gate.to.x - gate.from.x) * remaining, gate.from.y + (gate.to.y - gate.from.y) * remaining);
    context.stroke();
  }
  context.strokeStyle = colors.quiet;
  for (const node of departure.nodes) {
    const opacity = Math.max(0, Math.min(1, 1 - (now - node.fadesAt) / NODE_FADE_MS));
    if (opacity === 0) continue;
    context.globalAlpha = .7 * opacity;
    context.beginPath();
    context.arc(node.x, node.y, (3 + opacity * 2) / scale, 0, 2 * Math.PI);
    context.stroke();
  }
  context.restore();
}
