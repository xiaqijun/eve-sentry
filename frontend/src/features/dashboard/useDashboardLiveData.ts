import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { connectAlerts } from "../workbench/api";
import { applyLiveBootstrap, bootstrapKey, fetchLiveBootstrap } from "../workbench/liveBootstrap";
import type { AlertItem } from "../workbench/types";
import { dashboardAlert, mergeDashboardAlerts, type DashboardAlert } from "./dashboardAlerts";

export function useDashboardLiveData() {
  const client = useQueryClient();
  const canConnect = typeof EventSource === "function";
  const [live, setLive] = useState(false);
  const [events, setEvents] = useState<DashboardAlert[]>([]);
  const bootstrapQuery = useQuery({
    queryKey: bootstrapKey,
    queryFn: () => fetchLiveBootstrap(client),
    refetchInterval: live ? 60_000 : 15_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });
  const hasSnapshot = !!bootstrapQuery.data;

  useEffect(() => {
    if (!hasSnapshot || !canConnect) return;
    let subscribed = true;

    const addAlert = (item: AlertItem) => {
      if (!subscribed) return;
      const event = dashboardAlert(item);
      if (event) setEvents((current) => mergeDashboardAlerts([event], current));
    };
    const stream = connectAlerts(addAlert, undefined, () => { if (subscribed) setLive(false); }, (update) => {
      if (!subscribed) return;
      setLive(true);
      applyLiveBootstrap(client, update);
    });
    stream.addEventListener("safe", (event) => {
      try {
        const item = JSON.parse(event.data) as AlertItem;
        if (item.event_type === "alert.cleared") addAlert(item);
      } catch {
        // The next valid snapshot still refreshes current state.
      }
    });
    return () => {
      subscribed = false;
      stream.close();
    };
  }, [canConnect, client, hasSnapshot]);

  return { bootstrapQuery, events, live };
}
