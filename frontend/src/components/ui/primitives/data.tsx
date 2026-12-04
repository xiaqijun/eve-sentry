import { Table as MiraTable, TableBody, TableCell, TableHeader, TableHead, TableRow } from "../mira/table";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { useState, type ComponentProps, type Key, type ReactNode } from "react";
import { msg } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { Button } from "../button";
import { Empty, Spin } from "./presentation";
import "./controls.css";

export function TableViewport({ className, ...props }: ComponentProps<"div">) {
  return <div {...props} className={cn("ui-table-container", className)} />;
}

export type TableColumnProps<Row> = {
  title: ReactNode;
  dataIndex?: string;
  width?: number | string;
  render?(value: Row[keyof Row] | undefined, row: Row, index: number): ReactNode;
};

export function Table<Row extends object>({ columns, data, rowKey, rowClassName, scroll, pagination, noDataElement, loading, className, size }:
  { columns: TableColumnProps<Row>[]; data: Row[]; rowKey: string | ((row: Row) => Key);
    rowClassName?: (row: Row) => string; scroll?: { x?: number | string; y?: number | string };
    pagination?: false | { pageSize: number; size?: "mini" }; noDataElement?: ReactNode;
    loading?: boolean; className?: string; size?: "small" | "mini"; border?: false; }) {
  const [page, setPage] = useState(1);
  const pageSize = pagination ? pagination.pageSize : data.length || 1;
  const currentPage = Math.min(page, Math.max(1, Math.ceil(data.length / pageSize)));
  const rows = pagination ? data.slice((currentPage - 1) * pageSize, currentPage * pageSize) : data;
  return (
    <div className={cn("ui-table sentry-data-table", className)} data-size={size} aria-busy={loading || undefined}>
      <TableViewport style={{ maxHeight: scroll?.y }}>
        <div style={{ minWidth: scroll?.x }}>
          <MiraTable containerClassName="contents">
            <TableHeader><tr>{columns.map((column, index) => (
              <TableHead scope="col" key={column.dataIndex ?? index} className="ui-table-th" style={{ width: column.width }}>
                {column.title}
              </TableHead>
            ))}</tr></TableHeader>
            <TableBody>
              {rows.map((row, index) => {
                const values = row as Record<string, Row[keyof Row]>;
                const key = typeof rowKey === "function" ? rowKey(row) : String(values[rowKey]);
                return <TableRow key={key} className={cn("ui-table-tr", rowClassName?.(row))}>
                  {columns.map((column, columnIndex) => {
                    const value = column.dataIndex == null ? undefined : values[column.dataIndex];
                    return <TableCell key={column.dataIndex ?? columnIndex} className="ui-table-td">
                      {column.render ? column.render(value, row, index) : value == null ? "—" : String(value)}
                    </TableCell>;
                  })}
                </TableRow>;
              })}
              {!rows.length && <tr><TableCell colSpan={columns.length} className="ui-table-td">
                {loading ? <Spin /> : <Empty description={noDataElement} />}
              </TableCell></tr>}
            </TableBody>
          </MiraTable>
        </div>
      </TableViewport>
      {pagination && data.length > pageSize &&
        <Pagination current={currentPage} pageSize={pageSize} total={data.length} onChange={setPage} />}
    </div>
  );
}

export function Pagination({ current, pageSize, total, onChange, showTotal, className }:
  { current: number; pageSize: number; total: number; onChange: (page: number) => void; showTotal?: boolean; className?: string; }) {
  const last = Math.max(1, Math.ceil(total / pageSize));
  const pages = [...new Set([1, current - 1, current, current + 1, last].filter((page) => page >= 1 && page <= last))].sort((a, b) => a - b);
  return <nav className={cn("ui-pagination", className)} aria-label={msg("分页")}>
    {showTotal ? <span className="text-sm text-muted-foreground">{msg("共 {0} 条", total)}</span> : null}
    <Button type="button" variant="ghost" size="icon-xs" aria-label={msg("上一页")} disabled={current <= 1} onClick={() => onChange(current - 1)}><ChevronLeft size={16} aria-hidden="true" /></Button>
    {pages.map((page, index) => <span key={page} className="inline-flex items-center">
      {index > 0 && page - pages[index - 1] > 1 ? <span aria-hidden="true">…</span> : null}
      <Button className={cn("ui-pagination-item", current === page && "ui-pagination-item-active")}
        type="button" variant={page === current ? "default" : "ghost"} size="xs" aria-current={page === current ? "page" : undefined}
        aria-label={msg("第 {0} 页", page)} onClick={() => onChange(page)}>{page}</Button>
    </span>)}
    <Button type="button" variant="ghost" size="icon-xs" aria-label={msg("下一页")} disabled={current >= last} onClick={() => onChange(current + 1)}><ChevronRight size={16} aria-hidden="true" /></Button>
  </nav>;
}

export function Descriptions({ data, column = 1, border, className }:
  { data: Array<{ label: ReactNode; value: ReactNode }>; column?: number | { xs?: number; sm?: number; lg?: number };
    border?: boolean; size?: "small"; className?: string; }) {
  const xs = typeof column === "number" ? column : column.xs ?? 1;
  const sm = typeof column === "number" ? column : column.sm ?? xs;
  const lg = typeof column === "number" ? column : column.lg ?? sm;
  return <dl className={cn("ui-descriptions", border && "ui-descriptions-bordered", className)}
    style={{ "--desc-xs": xs, "--desc-sm": sm, "--desc-lg": lg } as React.CSSProperties}>
    {data.map((item, index) => <div key={index} className="ui-descriptions-item">
      <dt className="ui-descriptions-item-label">{item.label}</dt>
      <dd className="ui-descriptions-item-value">{item.value ?? "—"}</dd>
    </div>)}
  </dl>;
}
