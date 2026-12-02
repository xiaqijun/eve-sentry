import { describe, expect, it } from "vitest";
import { pilotsBySystem } from "./pilotPresence";
import type { BootstrapPayload } from "./types";

type Row = Record<string, unknown>;
const heartbeat = (details: Row, seen_at = "2026-06-01T00:00:10Z", online = true) => ({
  client_type: "detector_client", online, seen_at, details,
});
function bootstrap(heartbeats: Row[]): BootstrapPayload {
  return {
    map: { systems: [{ system_id: 1, name: "S-KSWL" }, { system_id: 2, name: "R-YWID" }] },
    clients: { heartbeats },
  } as unknown as BootstrapPayload;
}

describe("online pilot positions", () => {
  it("counts idle pilots and moves a pilot once using the latest observation", () => {
    const idle = { character_name: "Alice", system_name: "S-KSWL", alerts: true, monitoring: false };
    const old = heartbeat({ monitoring: true, targets: [{ ...idle, character_id: 7, monitoring: true }] });
    const current = heartbeat({ pilot_positions: [
      { ...idle, system_name: "R-YWID", character_id: 7 },
      { ...idle, character_name: "Bob", character_id: 8, monitoring: true, alerts: false },
    ] }, "2026-06-01T00:00:15Z");
    const pilots = pilotsBySystem(bootstrap([old, current]));
    expect(pilots.get(2)).toEqual([{ name: "Alice", characterId: 7, monitoring: false, alerts: true }]);
    expect(pilots.get(1)).toEqual([{ name: "Bob", characterId: 8, monitoring: true, alerts: false }]);
  });

  it("treats an empty snapshot as authoritative and does not count idle legacy hosts", () => {
    const target = { window_title: "EVE - Captain", system_id: 1 };
    const pilots = pilotsBySystem(bootstrap([
      heartbeat({ monitoring: true, targets: [target], pilot_positions: [] }),
      heartbeat({ monitoring: false, ...target }),
      heartbeat({ monitoring: true, targets: [target] }, undefined, false),
      heartbeat({ monitoring: true, targets: [{ window_title: "Detector client", system_id: 1 }] }),
      { ...heartbeat({ monitoring: true, targets: [target] }), client_type: "alert_client" },
    ]));
    expect(pilots.size).toBe(0);
    expect(pilotsBySystem(bootstrap([heartbeat({ monitoring: true, targets: [target] })])).get(1))
      .toEqual([{ name: "Captain", characterId: null, monitoring: true, alerts: null }]);
  });

  it("locates an authorized idle pilot outside the bootstrap map using official topology", () => {
    const pilot = { character_name: "Idle", system_name: "hb-fso", monitoring: false };
    const snapshot = bootstrap([heartbeat({ pilot_positions: [pilot] })]);
    const system = { name: "HB-FSO", system_id: 3, x: 0, y: 0 };
    const gates = { byName: new Map([[system.name, system]]), byId: new Map([[3, system]]) };
    expect(pilotsBySystem(snapshot).size).toBe(0);
    expect(pilotsBySystem(snapshot, gates).get(3)?.[0].name).toBe("Idle");
  });

  it("never revives an older location after a newer unknown or local-only observation", () => {
    const old = { character_name: "Hop", system_name: "S-KSWL" };
    for (const latest of [{ ...old, system_name: "Unknown" }, { ...old, local_only: true }, { ...old, system_id: 2 }]) {
      expect(pilotsBySystem(bootstrap([
        heartbeat({ pilot_positions: [old] }),
        heartbeat({ pilot_positions: [latest] }, "2026-06-01T00:00:12Z"),
      ])).size).toBe(0);
    }
  });
});
