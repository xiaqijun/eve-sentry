import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { connectAlerts, fetchBootstrap } from "../workbench/api";
import { mergeBootstrapStreamUpdate } from "../workbench/bootstrapStream";
import type { AlertItem, BootstrapPayload } from "../workbench/types";
import { dashboardAlert, mergeDashboardAlerts, type DashboardAlert } from "./dashboardAlerts";

const key = ["bootstrap"] as const;

export function useDashboardLiveData() {
  const client = useQueryClient();
  const canConnect = typeof EventSource === "function";
  const [live, setLive] = useState(false);
  const [events, setEvents] = useState<DashboardAlert[]>([]);
  const bootstrapQuery = useQuery({
    queryKey: key,
    queryFn: async () => {
      const snapshot = await fetchBootstrap();
      const current = client.getQueryData<BootstrapPayload>(key);
      return current && Date.parse(current.generated_at) > Date.parse(snapshot.generated_at) ? current : snapshot;
    },
    refetchInterval: live ? 60_000 : 15_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });
  const hasSnapshot = !!bootstrapQuery.data;

  useEffect(() => {
    if (!hasSnapshot || !canConnect) return;

    const addAlert = (item: AlertItem) => {
      const event = dashboardAlert(item);
      if (event) setEvents((current) => mergeDashboardAlerts([event], current));
    };
    const stream = connectAlerts(addAlert, undefined, () => setLive(false), (update) => {
      const current = client.getQueryData<BootstrapPayload>(key);
      if (!current) return;
      setLive(true);
      if (update.generated_at && Date.parse(update.generated_at) < Date.parse(current.generated_at)) return;
      const version = update.monitoring_scope?.version;
      if (version !== undefined && version !== current.monitoring_scope?.version) {
        void client.invalidateQueries({ queryKey: key }, { cancelRefetch: false });
        return;
      }
      client.setQueryData<BootstrapPayload>(key, mergeBootstrapStreamUpdate(current, update));
    });
    stream.addEventListener("safe", (event) => {
      try {
        const item = JSON.parse(event.data) as AlertItem;
        if (item.event_type === "alert.cleared") addAlert(item);
      } catch {
        // The next valid snapshot still refreshes current state.
      }
    });
    return () => stream.close();
  }, [canConnect, client, hasSnapshot]);

  return { bootstrapQuery, events, live };
}
