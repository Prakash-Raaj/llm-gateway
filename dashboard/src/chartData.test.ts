import { describe, expect, it } from "vitest";
import { isLone, perBucket, toChartRows } from "./chartData";
import type { UsageBucket } from "./types";

const bucket = (iso: string, requests: number, cost_usd: number, extra: Partial<UsageBucket> = {}): UsageBucket => ({
  bucket: iso, requests, cost_usd, prompt_tokens: 0, completion_tokens: 0, errors: 0,
  cache_lookups: 0, cache_hits: 0, p50_ms: null, p95_ms: null, provider_failures: 0, ...extra,
});

describe("toChartRows", () => {
  it("keeps every bucket, oldest first, including empty ones", () => {
    const rows = toChartRows([bucket("2026-12-20T10:00:00Z", 3, 0.5), bucket("2026-12-20T11:00:00Z", 0, 0)], "hour");
    expect(rows.map((r) => [r.requests, r.cost])).toEqual([[3, 0.5], [0, 0]]);
    expect(rows[0].label).not.toBe(rows[1].label);
  });
});

describe("perBucket", () => {
  it("names the bucket size", () => {
    expect(perBucket("minute")).toBe("per minute");
    expect(perBucket("day")).toBe("per day");
  });
});

describe("hit rate and gaps", () => {
  it("divides hits by lookups per bucket", () => {
    const [row] = toChartRows([bucket("2026-12-20T10:00:00Z", 5, 0, { cache_lookups: 4, cache_hits: 3 })], "hour");
    expect(row.hitRate).toBe(0.75);
  });

  it("leaves a gap, not 0%, when nothing looked in the cache", () => {
    const [row] = toChartRows([bucket("2026-12-20T10:00:00Z", 5, 0, { cache_lookups: 0 })], "hour");
    expect(row.hitRate).toBeNull();
  });

  it("keeps missing latency as null", () => {
    const [row] = toChartRows([bucket("2026-12-20T10:00:00Z", 0, 0)], "hour");
    expect([row.p50, row.p95]).toEqual([null, null]);
  });
});

describe("isLone", () => {
  it("is true only for a value with no neighbours", () => {
    const v = [null, 5, null, 1, 2, null];
    expect(v.map((_, i) => isLone(v, i))).toEqual([false, true, false, false, false, false]);
  });

  it("treats the ends of the array as empty", () => {
    expect(isLone([7], 0)).toBe(true);
    expect(isLone([0, null], 0)).toBe(true); // 0 is a value, not a gap
  });
});