// Display helpers; null means "no data", shown as a dash, never as 0
const DASH = "—";

export const int = (n: number) => n.toLocaleString("en-US");

export const usd = (n: number) => (n === 0 ? "$0" : n < 0.01 ? `$${n.toFixed(6)}` : `$${n.toFixed(4)}`);

export const pct = (rate: number | null) => (rate === null ? DASH : `${(rate * 100).toFixed(1)}%`);

export const ms = (n: number | null | undefined) => (n == null ? DASH : `${int(Math.round(n))} ms`);

// Severity of a failure rate: drives the icon + label next to it
export function severity(rate: number | null): "ok" | "elevated" | "high" {
  if (rate === null || rate < 0.02) return "ok";
  return rate < 0.1 ? "elevated" : "high";
}

// Bucket start in the viewer's local time
export const bucketTime = (iso: string, bucket: string) =>
  new Date(iso).toLocaleString(undefined, bucket === "day"
    ? { dateStyle: "medium" }
    : { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });


// Axis ticks: 1.2K, $0.0012 (two significant digits, never exponent notation)
export const compact = (n: number) => n.toLocaleString("en-US", { notation: "compact", maximumFractionDigits: 1 });
export const usdAxis = (n: number) => (n === 0 ? "$0" : `$${n.toLocaleString("en-US", { maximumSignificantDigits: 2 })}`);


export const msAxis = (n: number) => `${compact(n)} ms`;
export const pctAxis = (n: number) => `${Math.round(n * 100)}%`;