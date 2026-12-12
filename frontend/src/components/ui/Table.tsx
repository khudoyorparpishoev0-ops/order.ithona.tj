import type { ReactNode } from "react";

export interface Column<T> {
  key: string;
  header: string;
  /** Числовая колонка: выравнивание вправо и цифры одинаковой ширины. */
  numeric?: boolean;
  cell: (row: T) => ReactNode;
}

export function Table<T>({ caption, columns, rows, rowKey }: { caption: string; columns: readonly Column<T>[]; rows: readonly T[]; rowKey: (row: T) => string }) {
  return (
    // Область с горизонтальной прокруткой доступна с клавиатуры (axe: scrollable-region-focusable) и названа подписью таблицы.
    <div role="region" aria-label={caption} tabIndex={0} className="overflow-x-auto rounded-lg border border-border bg-surface focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus">
      <table className="w-full border-collapse text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr className="border-b border-border bg-surface-sunken">
            {columns.map((c) => (
              <th key={c.key} scope="col" className={`px-3 py-2 font-medium text-text-secondary ${c.numeric ? "num text-right" : "text-left"}`}>{c.header}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={rowKey(r)} className="border-b border-border last:border-b-0">
              {columns.map((c) => (
                <td key={c.key} className={`px-3 py-2 text-text ${c.numeric ? "num whitespace-nowrap text-right" : ""}`}>{c.cell(r)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
