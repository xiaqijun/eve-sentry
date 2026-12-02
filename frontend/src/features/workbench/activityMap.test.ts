import { describe, expect, it } from "vitest";
import { activityNeighborhood, currentMapSystems, indexGates, projectActivityMap } from "./activityMap";
import type { BootstrapPayload } from "./types";

const names = ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "isolated"];
const systems = names.map((name, i) => ({ name, system_id: i + 1, x: i * 4, y: i % 2, region: "Tenal" }));
const links = names.slice(1, -1).map((to, i) => ({ from: names[i], to }));
const index = indexGates({ systems, links });
const bootstrap: BootstrapPayload = {
  schema_version: "v1", generated_at: "", map: { systems, links, summary: {}, generated_at: "", schema_version: "v1" },
  reports: [], alerts: [], config: null, esi: { enabled: false, authenticated: false },
  clients: { count: 0, summary: { count: 0, online_count: 0, stale_count: 0 }, heartbeats: [] },
};

describe("activity map", () => {
  it("keeps the real connecting gates at one jump, includes quiet bridges, and leaves isolated systems detached", () => {
    const area = activityNeighborhood(index, ["H", "B", "isolated"], 1);
    expect([...area.visible].sort()).toEqual(["A","B","C","D","E","F","G","H","I","isolated"]);
    expect(area.routes.size).toBe(6);
    const drawn = projectActivityMap(index, new Map(), area, null, false);
    expect(drawn.links.filter(link => link.activityRoute).map(link => [link.source, link.target]).sort()).toEqual(
      [["B","C"],["C","D"],["D","E"],["E","F"],["F","G"],["G","H"]]);
    expect(drawn.links.some(link => [link.source,link.target].includes("isolated"))).toBe(false);
  });
  it("expands three gates from all activity; choosing a system does not expand or rescale the neighborhood", () => {
    const area = activityNeighborhood(index, ["B"], 3);
    expect([...area.visible].sort()).toEqual(["A","B","C","D","E"]);
    const before = projectActivityMap(index,new Map(),area,null,false);
    const after = projectActivityMap(index,new Map(),area,9,false);
    expect(after.nodes.filter(node => node.isSelected).map(node=>node.name)).toEqual(["I"]);
    expect(after.nodes.slice(0, before.nodes.length)).toEqual(before.nodes);
    expect(after.nodes.find(node => node.name === "I")?.neighbors?.map(node=>node.name)).toEqual(["H","J"]);
  });
  it("shows the latest visual count immediately and only members in the current roster", () => {
    const data = { ...bootstrap, map: { ...bootstrap.map, systems: [{ ...systems[0], hostile_count: 7 }] },
      hostile_personnel: [{system_name: "A", personnel: [{name: "Pilot", character_id: 100}]}] };
    const area = activityNeighborhood(index, ["A"], 1);
    const fresh = projectActivityMap(index,currentMapSystems(data),area,1,false);
    expect(fresh.nodes[0]).toMatchObject({hostileCount:7,currentHostileKnown:true,hostileMembers:[{name:"Pilot",characterId:100}]});
    expect(fresh.nodes[1].currentHostileKnown).toBe(false);
    expect(projectActivityMap(index,currentMapSystems(data),area,1,true).nodes[0].currentHostileKnown).toBe(false);
    expect(currentMapSystems({...data, hostile_personnel:[]}).get("A")?.hostileMembers).toEqual([]);
  });
  it("places an authorized idle pilot in a real system outside the bootstrap map without declaring it monitored", () => {
    const data = { ...bootstrap, map: { ...bootstrap.map, systems: [systems[0]] },
      clients: { ...bootstrap.clients, heartbeats: [{ client_type: "detector_client", online: true,
        details: {pilot_positions: [{character_name: "Test Pilot", system_id: 2, monitoring: false, alerts: false}]} }] } };
    const state = currentMapSystems(data, index).get("B");
    expect(state).toMatchObject({onlinePilots:[{name:"Test Pilot"}], monitorOnlineCount:0, currentHostileKnown:false});
  });
});
