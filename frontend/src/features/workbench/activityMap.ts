import { pilotsBySystem } from "./pilotPresence";
import { buildTacticalGraph, summarizeHostileIntel, type TacticalGraphData, type TacticalGraphNode, type TacticalHostileIntel } from "./tacticalGraph";
import type { BootstrapPayload, MapLink, MapSystem } from "./types";

export interface GateMap { systems: MapSystem[]; links: MapLink[] }

export function indexSnapshotSystems(
  systems: MapSystem[] = [],
  scopeSystems: NonNullable<BootstrapPayload["monitoring_scope"]>["systems"] = [],
) {
  const names = new Set(systems.map(system => system.name.toLowerCase()));
  const ids = new Set(systems.map(system => system.system_id));
  const unplaced = scopeSystems.filter(system => system.system_id !== null
    && !ids.has(system.system_id) && !names.has(system.name.toLowerCase()));
  if (!unplaced.length) return indexGates({ systems, links: [] });

  // The live scope can name systems outside the snapshot's map. Reserve
  // temporary positions so their activity is visible without inventing gates.
  const spacing = 75;
  const columns = Math.ceil(Math.sqrt(unplaced.length));
  const startX = systems.reduce((right, system) => Math.max(right, system.x), 0) + spacing;
  const temporary = unplaced.map((system, index) => ({
    name: system.name, system_id: system.system_id ?? undefined,
    x: startX + (index % columns) * spacing,
    y: Math.floor(index / columns) * spacing,
  }));
  return indexGates({ systems: [...systems, ...temporary], links: [] });
}

export function indexGates({ systems, links }: GateMap) {
  const byName = new Map(systems.map(system => [system.name, system]));
  const byId = new Map(systems.map(system => [system.system_id, system]));
  const gates = new Map(systems.map(system => [system.name, new Set<string>()]));
  const lengths: number[] = [];
  for (const { from, to } of links) {
    const a = byName.get(from), b = byName.get(to);
    if (!a || !b || from === to || gates.get(from)!.has(to)) continue;
    gates.get(from)!.add(to);
    gates.get(to)!.add(from);
    const length = Math.hypot(b.x - a.x, b.y - a.y);
    if (Number.isFinite(length) && length > 0) lengths.push(length);
  }
  lengths.sort((a,b) => a-b);
  // One stable scale for the entire chart; preserve the SDE geometry on selection and heartbeat updates.
  const scale = lengths.length ? 75 / lengths[Math.floor(lengths.length / 2)] : 1;
  return { byName, byId, gates, scale };
}
type GateIndex = ReturnType<typeof indexGates>;

export function currentMapSystems(bootstrap: BootstrapPayload, index?: GateIndex): Map<string, TacticalGraphNode> {
  const pilots = pilotsBySystem(bootstrap, index);
  const places = new Map(bootstrap.map.systems.map(system => [system.name, system]));
  if (index) {
    const addPlace = (place?: MapSystem) => {
      if (place && !places.has(place.name)) places.set(place.name, place);
    };
    for (const id of pilots.keys()) addPlace(index.byId.get(id));
    for (const item of bootstrap.active_intel ?? []) {
      if (item.active !== false) addPlace(index.byId.get(item.system_id ?? 0) ?? index.byName.get(item.system_name ?? ""));
    }
  }
  const snapshot = {...bootstrap, map: {...bootstrap.map, systems: [...places.values()]}};
  const roster = new Map((bootstrap.hostile_personnel ?? []).map(row => [row.system_name.toLowerCase(), row]));
  const profiles = summarizeHostileIntel({ ...snapshot, alerts: [] });
  const states = buildTacticalGraph(snapshot).nodes;
  return new Map(states.map(node => {
    const onlinePilots = pilots.get(node.systemId ?? 0) ?? [];
    const monitorOnlineCount = onlinePilots.filter(pilot => pilot.monitoring).length;
    const people = roster.get(node.name.toLowerCase())?.personnel ?? [];
    const details = profiles.get(node.name) ?? [];
    const hostileMembers: TacticalHostileIntel[] = people.slice(0, node.hostileCount).map(person => {
      const profile = details.find(item => person.character_id ? item.characterId === person.character_id : item.name.toLowerCase() === person.name.toLowerCase());
      return { corporation: "", alliance: "", threatLevel: "unknown", threatScore: null, ...profile,
        characterId: person.character_id ?? profile?.characterId ?? null, name: person.name };
    });
    return [node.name, {
      ...node, onlinePilots, hostileMembers, monitorOnlineCount,
      currentHostileKnown: node.freshness === "fresh" && (node.hostileCount > 0 || monitorOnlineCount > 0),
    }];
  }));
}

const gateKey = (a: string, b: string) => a < b ? a + ":" + b : b + ":" + a;

/** Multi-source BFS joins activity clusters through the shortest real gate connections. */
export function activityNeighborhood(index: GateIndex, active: string[], hops: number) {
  const visible = new Set(active);
  const routes = new Set<string>();
  const origins = new Map(active.map(name => [name, name]));
  const distances = new Map(active.map(name => [name, 0]));
  const previous = new Map<string, string>();
  const crossings: Array<{a: string; b: string; length: number}> = [];
  const queue = [...active];
  for (let i = 0; i < queue.length; i++) {
    const a = queue[i];
    const distance = distances.get(a)!;
    if (active.length === 1 && distance >= hops) continue;
    for (const b of index.gates.get(a) ?? []) {
      if (!origins.has(b)) {
        origins.set(b, origins.get(a)!);
        distances.set(b, distance + 1);
        previous.set(b, a);
        queue.push(b);
        if (distance < hops) visible.add(b);
      } else if (a < b && origins.get(a) !== origins.get(b)) {
        crossings.push({ a, b, length: distance + distances.get(b)! + 1 });
      }
    }
  }
  const parents = new Map<string, string>();
  const group = (name: string) => {
    let root = name;
    while (parents.has(root)) root = parents.get(root)!;
    if (root !== name) parents.set(name, root);
    return root;
  };
  const keepBranch = (name: string) => {
    visible.add(name);
    while (previous.has(name)) {
      const parent = previous.get(name)!;
      const key = gateKey(name, parent);
      if (routes.has(key)) break;
      routes.add(key);
      visible.add(parent);
      name = parent;
    }
  };
  crossings.sort((left,right) => left.length - right.length || left.a.localeCompare(right.a) || left.b.localeCompare(right.b));
  for (const {a,b,length} of crossings) {
    const first = group(origins.get(a)!), second = group(origins.get(b)!);
    if (first === second && length > 1) continue;
    if (first !== second) parents.set(second, first);
    routes.add(gateKey(a, b));
    keepBranch(a);
    keepBranch(b);
  }
  return { visible, routes };
}

export function projectActivityMap(
  index: GateIndex, live: Map<string, TacticalGraphNode>,
  area: ReturnType<typeof activityNeighborhood>, selectedId: number | null, stale: boolean,
): TacticalGraphData {
  const visible = new Set(area.visible);
  const selected = selectedId === null ? undefined : index.byId.get(selectedId);
  if (selected) visible.add(selected.name);
  const nodes: TacticalGraphNode[] = [];
  const links: TacticalGraphData["links"] = [];
  for (const name of visible) {
    const state = live.get(name);
    const place = index.byName.get(name);
    if (!place && !state) continue;
    const x = place ? place.x * index.scale : state!.x;
    const y = place ? place.y * index.scale : state!.y;
    const id = place?.system_id ?? state?.systemId;
    const neighbors = [];
    for (const other of index.gates.get(name) ?? []) {
      const systemId = index.byName.get(other)?.system_id;
      if (systemId) neighbors.push({ name: other, systemId });
      if (name < other && visible.has(other)) links.push({ source: name, target: other, kind: "gate", activityRoute: area.routes.has(gateKey(name,other)) });
    }
    neighbors.sort((a,b) => a.name.localeCompare(b.name));
    nodes.push({
      kind: "system", hostileCount: 0, monitorCount: 0, monitorOnlineCount: 0, monitorLabels: [],
      channelIntelCount: 0, killCount: null, observationCount: 0, reportCount: 0, hasAlerts: false,
      threatScore: null, threatLevel: "unknown", ...state,
      id: name, name, systemId: id, isSelected: id !== undefined && id === selectedId,
      x, y, fx: x, fy: y, neighbors,
      security: typeof place?.security === "number" ? place.security : state?.security ?? null,
      region: typeof place?.region === "string" ? place.region : undefined,
      currentHostileKnown: !stale && (state?.currentHostileKnown ?? false),
    });
  }
  return { nodes, links };
}
