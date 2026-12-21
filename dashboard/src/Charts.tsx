import type { Key } from "react";
import { Bar, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { isLone } from "./chartData";

export interface Series {
  key: string; // field of each row to plot
  name: string;
  color: string; // a CSS variable, e.g. "var(--series-1)"
}

// Time chart: columns for counts, lines for rates and latencies; one shared y axis, hairline grid
export function TimeChart({ rows, series, kind, format, axisFormat, integer = false, domain }: {
  rows: { label: string }[];
  series: Series[];
  kind: "bar" | "line";
  format: (n: number) => string; // tooltip values
  axisFormat: (n: number) => string; // y-axis ticks
  integer?: boolean; // counts: no 0.5 ticks
  domain?: [number, number]; // fixed y range, e.g. [0, 1] for rates
}) {
  const text = { fill: "var(--text-secondary)", fontSize: 12 };
  return (
    <ResponsiveContainer width="100%" height={220}>
      <ComposedChart data={rows} margin={{ top: 8, right: 8, bottom: 0, left: 0 }} barGap={2}>
        <CartesianGrid vertical={false} stroke="var(--border)" />
        <XAxis dataKey="label" tick={text} tickLine={false} axisLine={{ stroke: "var(--border)" }} minTickGap={48} />
        <YAxis tick={text} tickLine={false} axisLine={false} width={64} tickFormatter={axisFormat}
               allowDecimals={!integer} domain={domain ?? [0, "auto"]} />
        <Tooltip
          formatter={(v) => format(Number(v))}
          cursor={kind === "bar" ? { fill: "var(--border)", opacity: 0.5 } : { stroke: "var(--text-secondary)" }}
          contentStyle={{ background: "var(--surface-1)", border: "1px solid var(--border)", borderRadius: 6 }}
          labelStyle={{ color: "var(--text-secondary)" }}
          itemStyle={{ color: "var(--text-primary)" }}
        />
        {series.length > 1 && (
          <Legend verticalAlign="top" align="right" height={28} iconType={kind === "bar" ? "square" : "plainline"}
                  formatter={(name) => <span style={{ color: "var(--text-primary)" }}>{name}</span>} />
        )}
        {series.map((s) => kind === "bar"
          ? <Bar key={s.key} dataKey={s.key} name={s.name} fill={s.color} maxBarSize={24} radius={[4, 4, 0, 0]}
                 isAnimationActive={false} />
          : <Line key={s.key} dataKey={s.key} name={s.name} stroke={s.color} strokeWidth={2} type="linear"
                  activeDot={{ r: 4 }} isAnimationActive={false} dot={loneDot(rows, s)} />)}
      </ComposedChart>
    </ResponsiveContainer>
  );
}

// Lines skip nulls, so a bucket with no neighbours would be invisible: draw a dot for it
function loneDot(rows: { label: string }[], s: Series) {
  const values = rows.map((r) => (r as unknown as Record<string, number | null>)[s.key] ?? null);
  return ({ cx, cy, index, key }: { cx?: number; cy?: number; index?: number; key?: Key | null }) =>
    isLone(values, index ?? -1) ? <circle key={key ?? undefined} cx={cx} cy={cy} r={4} fill={s.color} /> : null;
}