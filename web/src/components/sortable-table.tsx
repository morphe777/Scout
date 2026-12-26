import { ArrowDownIcon, ArrowUpIcon } from "lucide-react";
import { type ReactNode, useMemo, useState } from "react";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

type Cell = string | number | boolean | null;
export type Column<R> = {
  key: string;
  label: ReactNode;
  // Shown after the sort button, never inside it.
  help?: ReactNode;
  // Real value used to sort (number, date as ISO string, text), never the displayed text.
  value?: (row: R) => Cell;
  // Values that cannot be compared (two currencies) are sorted apart.
  group?: (row: R) => string;
  render: (row: R) => ReactNode;
  align?: "left" | "right";
  className?: string;
};

function compare(a: Cell, b: Cell): number {
  if (a === b || a === null || b === null) return 0;
  if (typeof a === "string" && typeof b === "string") return a.localeCompare(b);
  return a < b ? -1 : 1;
}

export function sortRows<R>(
  rows: R[],
  get: (row: R) => Cell,
  dir: "asc" | "desc",
  group: (row: R) => string = () => "",
): R[] {
  // An empty value is never the smallest nor the greatest: last, both ways.
  const known = rows.filter((r) => get(r) !== null);
  known.sort(
    (a, b) =>
      group(a).localeCompare(group(b)) || (dir === "asc" ? 1 : -1) * compare(get(a), get(b)),
  );
  return [...known, ...rows.filter((r) => get(r) === null)];
}

// Every column sorts on a click on its name: 1st click ascending, 2nd descending.
// Sorts all the rows (then shows the first `limit`).
export function SortableTable<R>({
  rows,
  columns,
  rowKey,
  initial,
  empty,
  limit,
  total,
}: {
  rows: R[];
  columns: Column<R>[];
  rowKey: (row: R) => string | number;
  initial?: { key: string; dir: "asc" | "desc" };
  empty: string;
  // Rows shown, after sorting all of them.
  limit?: number;
  // Last line, one text per column.
  total?: string[];
}) {
  const { t } = useI18n();
  const [sort, setSort] = useState(initial ?? { key: columns[0].key, dir: "asc" as const });
  const sorted = useMemo(() => {
    const col = columns.find((c) => c.key === sort.key);
    if (!col?.value) return rows;
    const get = col.value;
    // An empty value is never the smallest nor the greatest: last, both ways.
    return sortRows(rows, get, sort.dir, col.group);
  }, [rows, columns, sort]);

  return (
    <div className="w-full overflow-x-auto">
      <table className="w-full text-sm">
        <thead className="border-b text-sm text-muted-foreground">
          <tr>
            {columns.map((c) => {
              const active = sort.key === c.key;
              return (
                <th
                  key={c.key}
                  aria-sort={active ? (sort.dir === "asc" ? "ascending" : "descending") : "none"}
                  className={cn(
                    "h-10 whitespace-nowrap px-1.5 sm:px-2 font-normal first:pl-0 last:pr-0",
                    c.align === "right" ? "text-right" : "text-left",
                    c.className,
                  )}
                >
                  {c.value ? (
                    <button
                      type="button"
                      className={cn(
                        "inline-flex items-center gap-1 hover:text-foreground pointer-coarse:min-h-11",
                        c.align === "right" && "flex-row-reverse",
                      )}
                      onClick={() =>
                        setSort((s) => ({
                          key: c.key,
                          dir: s.key === c.key && s.dir === "asc" ? "desc" : "asc",
                        }))
                      }
                    >
                      {c.label}
                      {active &&
                        (sort.dir === "asc" ? (
                          <ArrowUpIcon className="size-3.5" aria-label={t("common.sortAsc")} />
                        ) : (
                          <ArrowDownIcon className="size-3.5" aria-label={t("common.sortDesc")} />
                        ))}
                    </button>
                  ) : (
                    c.label
                  )}
                  {c.help && <span className="ml-1 inline-flex align-middle">{c.help}</span>}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {sorted.length === 0 && (
            <tr>
              <td colSpan={columns.length} className="px-3 py-6 text-center text-muted-foreground">
                {empty}
              </td>
            </tr>
          )}
          {sorted.slice(0, limit).map((r) => (
            <tr key={rowKey(r)} className="border-t first:border-t-0">
              {columns.map((c) => (
                <td
                  key={c.key}
                  className={cn(
                    "px-2 py-2.5 align-middle first:pl-0 last:pr-0",
                    c.align === "right" && "text-right tabular-nums",
                    c.className,
                  )}
                >
                  {c.render(r)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
        {total && (
          <tfoot className="border-t font-medium">
            <tr>
              {columns.map((c, i) => (
                <td
                  key={c.key}
                  className={cn(
                    "whitespace-nowrap px-1.5 sm:px-2 py-3 first:pl-0 last:pr-0",
                    c.align === "right" && "text-right tabular-nums",
                    c.className,
                  )}
                >
                  {total[i]}
                </td>
              ))}
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  );
}
