import type { ReactNode } from "react";

export interface Column<T> {
  label: string;
  value: (row: T) => ReactNode;
  numeric?: boolean; // right-aligned, tabular figures
}

// Plain data table; shows `empty` when there are no rows
export function Table<T>({ columns, rows, empty = "No data in this time range" }: {
  columns: Column<T>[];
  rows: T[];
  empty?: string;
}) {
  if (rows.length === 0) return <p className="empty">{empty}</p>;
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>{columns.map((c) => <th key={c.label} className={c.numeric ? "num" : undefined}>{c.label}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {columns.map((c) => <td key={c.label} className={c.numeric ? "num" : undefined}>{c.value(row)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
