import { act, type CSSProperties } from "react";
import { createRoot } from "react-dom/client";
import { describe, expect, it, vi } from "vitest";
import { recordPageSize, useRecordPageSize } from "./useRecordPagination";

describe("record list capacity", () => {
  it("keeps small screens scrollable and uses additional space on larger screens", () => {
    expect(recordPageSize(450, 46, 40, 62)).toBe(20);
    expect(recordPageSize(1190, 46, 40, 62)).toBe(25);
    expect(recordPageSize(1972, 46, 40, 62)).toBe(42);
  });

  it("only reserves space for pagination when all records do not fit", () => {
    expect(recordPageSize(1150, 46, 40, 25)).toBe(25);
    expect(recordPageSize(1150, 46, 40, 26)).toBe(24);
  });

  it("measures a table mounted after its tab is activated while another tab is hidden", async () => {
    function TabbedRecords() {
      const { browser, pageSize } = useRecordPageSize(80, "keys");
      return <div ref={browser} style={{ "--workspace-row-height": "46px", "--record-pagination-height": "40px" } as CSSProperties}>
        <output>{pageSize}</output>
        <div role="tabpanel" data-state="inactive" hidden>
          <div className="admin-record-table"><div className="ui-table-container"><table><thead /></table></div></div>
        </div>
        <div role="tabpanel" data-state="active" />
      </div>;
    }
    const container = document.createElement("div");
    const root = createRoot(container);
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    try {
      await act(async () => root.render(<TabbedRecords />));
      expect(container.querySelector("output")?.textContent).toBe("20");
      const table = document.createElement("div");
      table.className = "admin-record-table";
      table.innerHTML = '<div class="ui-table-container"><table><thead></thead></table></div>';
      vi.spyOn(table.firstElementChild!, "getBoundingClientRect").mockReturnValue({ height: 2002 } as DOMRect);
      vi.spyOn(table.querySelector("thead")!, "getBoundingClientRect").mockReturnValue({ height: 30 } as DOMRect);
      await act(async () => { container.querySelector('[data-state="active"]')!.append(table); });
      expect(container.querySelector("output")?.textContent).toBe("42");
    } finally {
      await act(async () => root.unmount());
      vi.unstubAllGlobals();
    }
  });
});
