import type { AdminClientHeartbeatRecord } from "./types";

const INSTALLATION_ID = /^(?:local:[a-f0-9]{64}:)?(detector|alert|channel)-client:([a-f0-9]{32})$/i;
const DEFAULT_LABELS = new Set(["detector client", "alert client", "channel client", "channel log client"]);

export interface AdminClientDevice {
  id: string;
  name: string;
  clients: AdminClientHeartbeatRecord[];
}

export function adminClientDeviceId(client: AdminClientHeartbeatRecord): string {
  const ownerId = client.user_id || client.owner?.user_id;
  const identity = INSTALLATION_ID.exec(client.client_id);
  if (ownerId && identity && client.client_type === identity[1].toLowerCase() + "_client") {
    return "device:" + ownerId + ":" + identity[2].toLowerCase();
  }
  return "client:" + client.client_id;
}

export function groupAdminClientDevices(clients: AdminClientHeartbeatRecord[]): AdminClientDevice[] {
  const groups = new Map<string, AdminClientHeartbeatRecord[]>();
  for (const client of clients) {
    const id = adminClientDeviceId(client);
    const members = groups.get(id);
    if (members) members.push(client);
    else groups.set(id, [client]);
  }

  const nameCounts = new Map<string, number>();
  const devices = Array.from(groups, ([id, members]) => {
    const client = members[0];
    const label = client.label?.trim();
    const host = members.map((member) => String(member.details?.host || "").trim()).find(Boolean);
    const defaultLabel = label && DEFAULT_LABELS.has(label.toLowerCase());
    const name = (id.startsWith("device:") || defaultLabel ? host : undefined) || label || host || client.client_id;
    nameCounts.set(name, (nameCounts.get(name) ?? 0) + 1);
    return { id, name, clients: members };
  });

  return devices.map((device) => (nameCounts.get(device.name) ?? 0) > 1
    ? { ...device, name: device.name + " · " + device.clients[0].client_id.slice(-8) }
    : device);
}
