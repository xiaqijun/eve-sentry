import { describe, expect, it } from "vitest";

import { dashboardAlert, mergeDashboardAlerts, type DashboardAlert } from "./dashboardAlerts";

const entered = {
  id: "state:42",
  event_type: "alert.entered",
  system_name: "S-KSWL",
  created_at: "2026-12-01T10:00:00Z",
  hostile_count: 7,
};

describe("dashboard alerts", () => {
  it("uses the event's count and honors an empty authoritative roster", () => {
    expect(dashboardAlert({ ...entered, hostile_personnel: [], names: ["Old pilot"] })).toMatchObject({
      systemName: "S-KSWL",
      count: 7,
      pilots: [],
    });
    expect(dashboardAlert({ ...entered, freshness: "unknown", hostile_count: 0 })).toBeNull();
  });

  it("keeps legacy names separate from the authoritative event count", () => {
    expect(dashboardAlert({
      id: "legacy",
      system_name: "S-KSWL",
      classification: "red",
      active_names: ["Current"],
      names: ["Old pilot"],
      verified_characters: [{ name: "Current", character_id: 123 }, { name: "Old pilot", character_id: 456 }],
    })).toMatchObject({ count: null, pilots: [{ name: "Current", character_id: 123 }] });
  });

  it("keeps the newest occurrence of an event on replay", () => {
    const original = dashboardAlert({ ...entered, event_key: "entry" }) as DashboardAlert;
    const replay = { ...original, count: 8 };
    const newer = { ...original, key: "newer", createdAt: "2026-12-01T10:00:01Z" };
    expect(mergeDashboardAlerts([newer, replay], [original])).toEqual([newer, replay]);
  });
});
