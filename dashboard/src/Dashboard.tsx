import { useCallback, useEffect, useState } from "react";
import { api, Unauthorized } from "./api";
import { toChartRows, perBucket } from "./chartData";
import { TimeChart } from "./Charts";
import { bucketTime, compact, int, ms, msAxis, pct, pctAxis, severity, usd, usdAxis } from "./format";
import { Table } from "./Table";
import type { CacheReport, CostReport, ErrorReport, LatencyReport, LatencyStats, UsageBucket } from "./types";

const RANGES = [
  { label: "Last hour", hours: 1, bucket: "minute" },
  { label: "Last 24 hours", hours: 24, bucket: "hour" },
  { label: "Last 7 days", hours: 168, bucket: "hour" },
  { label: "Last 30 days", hours: 720, bucket: "day" },
];

interface Stats {
  usage: UsageBucket[];
  cost: CostReport;
  latency: LatencyReport;
  cache: CacheReport;
  errors: ErrorReport;
}

// Fetch all five stats endpoints for one time range, in parallel
async function loadStats(hours: number, bucket: string): Promise<Stats> {
  const q = `hours=${hours}`;
  const [usage, cost, latency, cache, errors] = await Promise.all([
    api<UsageBucket[]>(`/admin/stats/usage?${q}&bucket=${bucket}`),
    api<CostReport>(`/admin/stats/cost?${q}`),
    api<LatencyReport>(`/admin/stats/latency?${q}`),
    api<CacheReport>(`/admin/stats/cache?${q}`),
    api<ErrorReport>(`/admin/stats/errors?${q}`),
  ]);
  return { usage, cost, latency, cache, errors };
}

export function Dashboard({ onLogout }: { onLogout: () => void }) {
  const [range, setRange] = useState(RANGES[1]);
  const [stats, setStats] = useState<Stats | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const refresh = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setStats(await loadStats(range.hours, range.bucket));
    } catch (e) {
      if (e instanceof Unauthorized) return onLogout();
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [range, onLogout]);

  useEffect(() => {
    refresh();
  }, [refresh]);

    return (
    <>
      <div className="toolbar">
        <label htmlFor="range" className="sr-only">Time range</label>
        <select id="range" value={range.label}
                onChange={(e) => setRange(RANGES.find((r) => r.label === e.target.value)!)}>
          {RANGES.map((r) => <option key={r.label}>{r.label}</option>)}
        </select>
        <button onClick={refresh} disabled={loading}>{loading ? "Loading…" : "Refresh"}</button>
      </div>

      {error && <p className="error" role="alert">{error}</p>}
      {!stats && !error && <p className="muted">Loading…</p>}
      {stats && <StatsView stats={stats} bucket={range.bucket} />}
    </>
  );
}

function StatsView({ stats, bucket }: { stats: Stats; bucket: string }) {
  const { usage, cost, latency, cache, errors } = stats;
  const active = usage.filter((b) => b.requests > 0).reverse(); // newest first
    const rows = toChartRows(usage, bucket); // oldest first, empty buckets kept so gaps show as zero
  return (
    <>
      <section className="tiles" aria-label="Overview">
        <Tile label="Requests" value={int(errors.summary.requests)} />
        <Tile label="Spend" value={usd(cost.total.cost_usd)} />
        <Tile label="Error rate" value={pct(errors.summary.error_rate)} status={severity(errors.summary.error_rate)} />
        <Tile label="Cache hit rate" value={pct(cache.total.hit_rate)} />
        <Tile label="Provider p95" value={ms(latency.provider?.p95_ms)} />
      </section>
      <section className="grid" aria-label="Traffic over time">
        <div>
          <h2>Requests {perBucket(bucket)}</h2>
          <TimeChart rows={rows} kind="bar" integer format={int} axisFormat={compact}
                     series={[{ key: "requests", name: "Requests", color: "var(--series-1)" }]} />
        </div>
        <div>
          <h2>Cost {perBucket(bucket)}</h2>
          <TimeChart rows={rows} kind="line" format={usd} axisFormat={usdAxis}
                     series={[{ key: "cost", name: "Cost", color: "var(--series-1)" }]} />
        </div>
        <div>
          <h2>Provider latency</h2>
          <TimeChart rows={rows} kind="line" format={ms} axisFormat={msAxis} series={[
            { key: "p50", name: "p50", color: "var(--series-1)" },
            { key: "p95", name: "p95", color: "var(--series-2)" },
          ]} />
        </div>
        <div>
          <h2>Cache hit rate</h2>
          <TimeChart rows={rows} kind="line" format={pct} axisFormat={pctAxis} domain={[0, 1]}
                     series={[{ key: "hitRate", name: "Hit rate", color: "var(--series-1)" }]} />
        </div>
      </section>

      <section>
        <h2>Errors {perBucket(bucket)}</h2>
        <TimeChart rows={rows} kind="bar" integer format={int} axisFormat={compact} series={[
          { key: "errors", name: "Errors seen by clients", color: "var(--series-1)" },
          { key: "providerFailures", name: "Failed provider attempts", color: "var(--series-2)" },
        ]} />
      </section>

      <section>
        <h2>Usage over time</h2>
        <Table rows={active} columns={[
          { label: "Bucket start", value: (b) => bucketTime(b.bucket, bucket) },
          { label: "Requests", value: (b) => int(b.requests), numeric: true },
          { label: "Prompt tokens", value: (b) => int(b.prompt_tokens), numeric: true },
          { label: "Completion tokens", value: (b) => int(b.completion_tokens), numeric: true },
          { label: "Cost", value: (b) => usd(b.cost_usd), numeric: true },
        ]} />
        {active.length < usage.length && (
          <p className="muted small">{usage.length - active.length} of {usage.length} buckets had no traffic and are hidden.</p>
        )}
      </section>

      <section className="grid">
        <div>
          <h2>Cost by API key</h2>
          <Table rows={cost.by_key} columns={[
            { label: "Key", value: (k) => <>{k.key_name ?? "—"} {k.revoked && <span className="tag">revoked</span>}</> },
            { label: "Prefix", value: (k) => <code>{k.key_prefix}</code> },
            { label: "Requests", value: (k) => int(k.requests), numeric: true },
            { label: "Cache hits", value: (k) => int(k.cache_hits), numeric: true },
            { label: "Cost", value: (k) => usd(k.cost_usd), numeric: true },
          ]} />
        </div>
        <div>
          <h2>Cost by served model</h2>
          <Table rows={cost.by_model} columns={[
            { label: "Provider / model", value: (m) => m.provider ? `${m.provider} / ${m.provider_model}` : "(unknown model)" },
            { label: "Requests", value: (m) => int(m.requests), numeric: true },
            { label: "Billed tokens", value: (m) => int(m.billed_prompt_tokens + m.billed_completion_tokens), numeric: true },
            { label: "Cost", value: (m) => usd(m.cost_usd), numeric: true },
          ]} />
        </div>
      </section>

      <section>
        <h2>Latency (successful requests)</h2>
        <Table rows={latencyRows(latency)} columns={[
          { label: "Source", value: (r) => r.name },
          { label: "Requests", value: (r) => int(r.stats.requests), numeric: true },
          { label: "Average", value: (r) => ms(r.stats.avg_ms), numeric: true },
          { label: "p50", value: (r) => ms(r.stats.p50_ms), numeric: true },
          { label: "p95", value: (r) => ms(r.stats.p95_ms), numeric: true },
          { label: "p99", value: (r) => ms(r.stats.p99_ms), numeric: true },
          { label: "Max", value: (r) => ms(r.stats.max_ms), numeric: true },
        ]} />
      </section>

      <section>
        <h2>Cache</h2>
        <Table rows={[{ model: "All models", ...cache.total }, ...cache.by_model]} columns={[
          { label: "Requested model", value: (c) => c.model },
          { label: "Lookups", value: (c) => int(c.lookups), numeric: true },
          { label: "Exact hits", value: (c) => int(c.exact_hits), numeric: true },
          { label: "Semantic hits", value: (c) => int(c.semantic_hits), numeric: true },
          { label: "Misses", value: (c) => int(c.misses), numeric: true },
          { label: "Bypassed", value: (c) => int(c.bypassed), numeric: true },
          { label: "Hit rate", value: (c) => pct(c.hit_rate), numeric: true },
        ]} />
      </section>

      <section>
        <h2>Errors</h2>
        <p className="muted">
          Clients saw {int(errors.summary.errors)} errors in {int(errors.summary.requests)} requests
          ({pct(errors.summary.error_rate)}); {int(errors.summary.fallback_served)} more succeeded only thanks to a fallback.
        </p>
        <div className="stack">
          <div>
            <h3>What providers did (every attempt)</h3>
            <Table rows={errors.providers} empty="No provider calls in this time range" columns={[
              { label: "Provider", value: (p) => p.provider },
              { label: "OK calls", value: (p) => int(p.successful_calls), numeric: true },
              { label: "Failed", value: (p) => int(p.failed_calls), numeric: true },
              { label: "Failure rate", value: (p) => <Rate rate={p.failure_rate} />, numeric: true },
              { label: "Circuit-open skips", value: (p) => int(p.circuit_open_skips), numeric: true },
              { label: "By type", value: (p) => Object.entries(p.failures_by_type).map(([t, n]) => `${t} ${n}`).join(", ") || "—" },
            ]} />
          </div>
          <div>
            <h3>What clients saw</h3>
            <Table rows={errors.client_errors} empty="No client-facing errors" columns={[
              { label: "Provider", value: (e) => e.provider ?? "(none)" },
              { label: "Status", value: (e) => e.status_code, numeric: true },
              { label: "Count", value: (e) => int(e.count), numeric: true },
              { label: "Last error", value: (e) => <span className="clip" title={e.last_error ?? ""}>{e.last_error ?? "—"}</span> },
            ]} />
          </div>
        </div>
      </section>
    </>
  );
}

function latencyRows(l: LatencyReport): { name: string; stats: LatencyStats }[] {
  return [
    ...(l.provider ? [{ name: "All provider calls", stats: l.provider }] : []),
    ...(l.cache ? [{ name: "Cache hits", stats: l.cache }] : []),
    ...l.by_model.map((m) => ({ name: `${m.provider} / ${m.provider_model}`, stats: m })),
  ];
}

const STATUS_LABEL = { ok: "", elevated: "elevated", high: "high" } as const;
const STATUS_ICON = { ok: "", elevated: "▲", high: "⚠" } as const;

// A rate with an icon + word when it's bad, so color never carries the meaning alone
function Rate({ rate }: { rate: number | null }) {
  const s = severity(rate);
  return (
    <span className={`status ${s}`}>
      {s !== "ok" && <span aria-hidden="true" className="icon">{STATUS_ICON[s]} </span>}
      {pct(rate)}
      {s !== "ok" && <span className="status-label"> {STATUS_LABEL[s]}</span>}
    </span>
  );
}

function Tile({ label, value, status }: { label: string; value: string; status?: "ok" | "elevated" | "high" }) {
  return (
    <div className="tile">
      <div className="tile-label">{label}</div>
      <div className="tile-value">{value}</div>
      {status && status !== "ok" && (
        <div className={`status ${status}`}><span aria-hidden="true">{STATUS_ICON[status]}</span> {STATUS_LABEL[status]}</div>
      )}
    </div>
  );
}
