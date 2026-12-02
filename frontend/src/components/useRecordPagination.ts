import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

const minimumPageSize = 20;

export function recordPageSize(bodyHeight: number, rowHeight: number, paginationHeight: number, total: number) {
  if (rowHeight <= 0 || bodyHeight <= 0) return minimumPageSize;
  const withoutPagination = Math.max(minimumPageSize, Math.floor(bodyHeight / rowHeight));
  if (total <= withoutPagination) return withoutPagination;
  return Math.max(minimumPageSize, Math.floor((bodyHeight - paginationHeight) / rowHeight));
}

export function useRecordPageSize(total: number, tab?: string) {
  const browser = useRef<HTMLDivElement>(null);
  const [pageSize, setPageSize] = useState(minimumPageSize);

  useLayoutEffect(() => {
    const host = browser.current;
    const panel = host?.querySelector<HTMLElement>(tab
      ? '[role="tabpanel"][data-state="active"]'
      : ".collection-panel > .ui-card-body");
    if (!host || !panel) return;

    const measure = () => {
      const viewport = panel.querySelector<HTMLElement>(".admin-record-table > .ui-table-container");
      const header = viewport?.querySelector("thead");
      if (!viewport || !header) return;
      const style = getComputedStyle(host);
      const rowHeight = parseFloat(style.getPropertyValue("--workspace-row-height"));
      const paginationHeight = parseFloat(style.getPropertyValue("--record-pagination-height"));
      if (!Number.isFinite(rowHeight) || !Number.isFinite(paginationHeight)) return;
      const pagination = panel.querySelector<HTMLElement>(".ui-pagination");
      const footerHeight = pagination?.getBoundingClientRect().height ?? 0;
      // Measure the same available space whether or not pagination is mounted.
      const bodyHeight = viewport.getBoundingClientRect().height + footerHeight - header.getBoundingClientRect().height;
      setPageSize(recordPageSize(bodyHeight, rowHeight, Math.max(footerHeight, paginationHeight), total));
    };
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    observer?.observe(panel);
    const command = host.querySelector(".collection-command");
    if (command) observer?.observe(command);
    // Radix can mount a tab's table after activating its panel.
    const mounts = tab ? new MutationObserver(measure) : null;
    mounts?.observe(panel, { childList: true });
    measure();
    return () => {
      observer?.disconnect();
      mounts?.disconnect();
    };
  }, [total, tab]);

  return { browser, pageSize };
}

export function useRecordPage<Row>(records: Row[], pageSize: number) {
  const [anchor, setAnchor] = useState(0);
  const last = Math.max(0, records.length - 1);
  const page = Math.floor(Math.min(anchor, last) / pageSize) + 1;
  const start = (page - 1) * pageSize;
  useEffect(() => { setAnchor(current => Math.min(current, last)); }, [last]);
  const setPage = (next: number) => setAnchor((next - 1) * pageSize);
  const resetPage = useCallback(() => setAnchor(0), []);
  return { page, setPage, resetPage, rows: records.slice(start, start + pageSize) };
}
