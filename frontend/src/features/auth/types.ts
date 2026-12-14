export type UserRole = "admin" | "member";

export interface AuthUser {
  user_id: string;
  username: string;
  display_name: string;
  role: UserRole;
  status: "active" | "disabled";
  must_change_password: boolean;
  disabled_reason?: string;
  created_at?: string;
  updated_at?: string;
}

export interface ApiKeyRecord {
  key_id: string;
  user_id: string;
  name: string;
  key_prefix: string;
  key_type: "desktop" | "service_readonly" | "seat" | "local_client";
  status: "active" | "revoked";
  created_at: string;
  last_used_at?: string;
  revoked_at?: string;
  revoked_reason?: string;
  account_id?: string;
  permissions?: string[];
  secret?: string;
}

export interface AdminUser extends Omit<AuthUser, "role"> {
  role: UserRole | "client";
  keys: ApiKeyRecord[];
}

export interface ClientHeartbeatDetails {
  client_version?: string;
  host?: string;
  last_action?: string;
  last_error?: string;
  [key: string]: unknown;
}

export interface ClientHeartbeatRecord {
  client_id: string;
  client_type?: string;
  label?: string;
  status?: string;
  seen_at: string;
  online?: boolean;
  health_status?: "online" | "degraded" | "offline" | "removed";
  age_seconds?: number;
  details?: ClientHeartbeatDetails;
}

export interface AdminClientOwner {
  user_id: string;
  username: string;
  display_name: string;
  role: AdminUser["role"];
  status: "active" | "disabled";
}

export interface AdminClientHeartbeatRecord extends ClientHeartbeatRecord {
  owner?: AdminClientOwner | null;
  key?: ApiKeyRecord | null;
  user_id?: string;
  api_key_id?: string;
  remote_ip?: string;
}

export interface ClientsSnapshot {
  count: number;
  heartbeats: ClientHeartbeatRecord[];
  summary?: Record<string, unknown>;
}

export interface AdminClientKeyUsage {
  key: ApiKeyRecord;
  owner: AdminClientOwner;
  client_count: number;
  linked_clients: AdminClientHeartbeatRecord[];
  online_count: number;
  last_client: AdminClientHeartbeatRecord | null;
  last_ip: string;
}

export interface AdminClientsSnapshot {
  clients: Omit<ClientsSnapshot, "heartbeats"> & {
    heartbeats: AdminClientHeartbeatRecord[];
  };
  keys: AdminClientKeyUsage[];
}

export interface EsiGatewayHealth {
  transport_mode?: "relay" | "dual";
  relay?: Partial<Record<
    "requests" | "attempts" | "active" | "max_tunnels" | "connected" | "connect_errors" | "stream_errors" | "busy" | "rejected"
    | "busy_5m" | "rejected_5m" | "connect_errors_5m" | "stream_errors_5m", number
  >>;
  ok?: boolean;
  service?: string;
  version?: string;
  uptime_seconds?: number;
  requests?: number;
  total_requests?: number;
  upstream_requests?: number;
  cache_misses?: number;
  errors?: number;
  cache_hits?: number;
  cache_entries?: number;
  cache_hit_rate?: number;
  request_rate_per_second?: number;
  upstream_rate_per_second?: number;
  rate_limit_per_second?: number;
  latency_ms?: {
    last?: number;
    average?: number;
  };
  last_error_at?: number | null;
  endpoints?: Record<string, {
    requests?: number;
    cache_hits?: number;
    cache_misses?: number;
    upstream_requests?: number;
    errors?: number;
    cache_hit_rate?: number;
    last_latency_ms?: number;
    average_latency_ms?: number;
  }>;
}

type ProbeResult = "ok" | "transport" | "rate_limited" | "upstream_http" | "invalid_response" | "internal";

export interface EsiGatewaySnapshot {
  transport_metrics?: {
    requests: number;
    attempts: number;
    success: number;
    final_errors: number;
    sample_count: number;
    p95_ms: number | null;
  };
  gateway: {
    transport_mode?: "legacy" | "direct" | "relay";
    rate_limits?: {
      http_420: number;
      http_429: number;
      cooldown_blocks: number;
      blocked_operations?: Record<string, number>;
      remaining_seconds: number;
      operations: Record<string, number>;
    };
    probe?: {
      status: "pending" | "busy" | ProbeResult;
      history?: Array<{ checked_at: string; elapsed_ms: number; status: ProbeResult }>;
      consecutive_failures?: number;
      last_success_at?: string | null;
      checked_at?: string;
      elapsed_ms?: number;
      attempts: number;
      successes: number;
    };
    configured: boolean;
    reachable: boolean;
    url?: string;
    checked_at?: string;
    error?: string;
    health?: EsiGatewayHealth;
  };
  resolver_cache?: {
    archive?: {
      mode?: "shadow" | "on";
      profiles?: number;
      hot_profiles?: number;
      activity_counts?: number[];
      scheduling?: { background_refresh?: boolean };
      affiliation_refresh?: {
        sampled_at: number;
        pending: number;
        last_minute: number;
        last_at: number | null;
        next_due_at: number | null;
      };
      pending_names?: number;
      background_slots?: number;
      degraded?: boolean;
      hot_hits?: number;
      hot_misses?: number;
      archive_hits?: number;
      hot_profile_hits?: number;
      hot_profile_misses?: number;
      archive_profile_hits?: number;
      refresh_success?: number;
      refresh_errors?: number;
      late_results?: number;
      due_by_priority?: Array<{ priority: number; kind: string; count: number; oldest_due_at: number }>;
    };
    personnel?: {
      lookups?: number;
      hits?: number;
      misses?: number;
      fresh_hits?: number;
      stale_hits?: number;
      negative_hits?: number;
      hit_rate?: number;
      lookup_rate_per_second?: number;
    };
    totals?: {
      lookups?: number;
      hits?: number;
      misses?: number;
      stale_hits?: number;
      hit_rate?: number;
      lookup_rate_per_second?: number;
    };
    entries?: {
      total?: number;
      active?: number;
      stale?: number;
    };
    namespaces?: Record<string, {
      lookups?: number;
      hits?: number;
      misses?: number;
      stale_hits?: number;
      hit_rate?: number;
      entries?: number;
      active_entries?: number;
      stale_entries?: number;
    }>;
  };
  client_metrics: {
    counts?: Record<string, number>;
    totals?: {
      requests?: number;
      remote_requests?: number;
      cache_hits?: number;
      cache_misses?: number;
      fallback_requests?: number;
      request_rate_per_second?: number;
    };
    endpoints?: Record<string, {
      requests?: number;
      remote_requests?: number;
      cache_hits?: number;
      cache_misses?: number;
      fallback_requests?: number;
      errors?: number;
      cache_hit_rate?: number;
      last_ms?: number;
      average_ms?: number;
      p50_ms?: number;
      p95_ms?: number | null;
    }>;
    durations_ms?: Record<string, {
      count?: number;
      last?: number;
      p50?: number;
      p95?: number;
    }>;
  };
  esi?: Record<string, unknown>;
}

export interface EsiAuthStatus {
  enabled: boolean;
  public?: boolean;
  authenticated: boolean;
  session?: boolean;
  refreshable?: boolean;
  character_id?: number | null;
  expires_at?: number;
  expired?: boolean;
  error?: string;
  config?: {
    client_id_configured?: boolean;
    redirect_uri?: string;
    token_file_present?: boolean;
    token_storage?: string;
    scopes?: string[];
  };
}

export interface EsiLoginSnapshot {
  status: "idle" | "pending" | "authenticated" | "error";
  authorization_url?: string;
  started_at?: number;
  expires_at?: number;
  timeout_seconds?: number;
  character_id?: number | null;
  error?: string;
}

export type SeatIntegrationSettings = {
  enabled: boolean;
  local_issuance: boolean;
  revision: number;
  token_configured: boolean;
  token_copy_available: boolean;
  editable: boolean;
  last_authenticated_at: string | null;
};

export type SeatActivity = {
  id: string;
  action: string;
  created_at: string;
  actor_name?: string | null;
  account_name?: string | null;
};

export type SeatUsage = {
  id: string;
  account_name: string;
  system_id: string;
  system_name: string | null;
  started_at: string;
  ended_at: string;
  duration_seconds: number;
};

export type SeatErrorEntry = {
  id: string;
  created_at: string;
  operation: string;
  reason: string;
  account_name: string | null;
};
