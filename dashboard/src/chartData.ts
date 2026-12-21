import { bucketTime } from "./format";
import type { UsageBucket } from "./types";

// One row per time bucket, oldest first; the shape Recharts plots. null = no data (a gap, not a zero)
export interface ChartRow {
  label: string; // bucket start in local time (x axis)
  requests: number;
  cost: number;
  p50: number | null;
  p95: number | null;
  hitRate: number | null; // hits / lookups; null when nothing looked in the cache
  errors: number; // requests that failed for the client
  providerFailures: number; // failed provider attempts, including ones a retry or fallback rescued
}

export function toChartRows(usage: UsageBucket[], bucket: string): ChartRow[] {
  return usage.map((b) => ({
    label: bucketTime(b.bucket, bucket),
    requests: b.requests,
    cost: b.cost_usd,
    p50: b.p50_ms,
    p95: b.p95_ms,
    hitRate: b.cache_lookups > 0 ? b.cache_hits / b.cache_lookups : null,
    errors: b.errors,
    providerFailures: b.provider_failures,
  }));
}

// "Requests per minute" etc.; follows the range's bucket size
export const perBucket = (bucket: string) => ({ minute: "per minute", hour: "per hour", day: "per day" })[bucket] ?? "";

// True when a point has a value but neither neighbour does: a line can't draw it, so it needs a dot
export function isLone(values: (number | null)[], i: number): boolean {
  const has = (j: number) => values[j] != null;
  return has(i) && !has(i - 1) && !has(i + 1);
}