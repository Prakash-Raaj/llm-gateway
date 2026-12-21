// Response shapes of the gateway's /admin/stats endpoints (see app/stats.py)

export interface UsageBucket {
  bucket: string;
  requests: number;
  prompt_tokens: number;
  completion_tokens: number;
  cost_usd: number;
  errors: number;
  cache_lookups: number;
  cache_hits: number;
  p50_ms: number | null;
  p95_ms: number | null;
  provider_failures: number;
}

export interface CostTotals {
  requests: number;
  cache_hits: number;
  billed_prompt_tokens: number;
  billed_completion_tokens: number;
  cost_usd: number;
}
export interface KeyCost extends CostTotals {
  api_key_id: number | null;
  key_name: string | null;
  key_prefix: string | null;
  revoked: boolean;
}
export interface ModelCost extends CostTotals {
  provider: string | null;
  provider_model: string | null;
}
export interface CostReport {
  total: CostTotals;
  by_key: KeyCost[];
  by_model: ModelCost[];
}

export interface LatencyStats {
  requests: number;
  avg_ms: number;
  p50_ms: number;
  p95_ms: number;
  p99_ms: number;
  max_ms: number;
}
export interface ModelLatency extends LatencyStats {
  provider: string | null;
  provider_model: string | null;
}
export interface LatencyReport {
  provider: LatencyStats | null;
  cache: LatencyStats | null;
  by_model: ModelLatency[];
}

export interface CacheStats {
  lookups: number;
  exact_hits: number;
  semantic_hits: number;
  misses: number;
  bypassed: number;
  hit_rate: number | null;
}
export interface ModelCache extends CacheStats {
  model: string;
}
export interface CacheReport {
  total: CacheStats;
  by_model: ModelCache[];
}

export interface ErrorReport {
  summary: { requests: number; errors: number; error_rate: number | null; fallback_served: number };
  client_errors: { provider: string | null; status_code: number; count: number; last_error: string | null }[];
  providers: {
    provider: string;
    successful_calls: number;
    failed_calls: number;
    failure_rate: number | null;
    circuit_open_skips: number;
    failures_by_type: Record<string, number>;
  }[];
}

// API keys (see app/admin.py); the full key is only ever in CreatedKey, once
export interface KeyInfo {
  id: number;
  name: string;
  key_prefix: string;
  rpm_limit: number;
  tpm_limit: number;
  semantic_threshold: number | null; // null = the gateway's default
  created_at: string;
  revoked_at: string | null;
}
export interface CreatedKey extends Omit<KeyInfo, "key_prefix" | "revoked_at"> {
  key: string;
}
export interface NewKey {
  name: string;
  rpm_limit?: number;
  tpm_limit?: number;
  semantic_threshold?: number | null;
}
export type KeyUpdate = Partial<Pick<KeyInfo, "rpm_limit" | "tpm_limit" | "semantic_threshold">>;
