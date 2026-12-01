import "@testing-library/jest-dom/vitest";
import { act, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { RecordInspector } from "./RecordInspector";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean })
  .IS_REACT_ACT_ENVIRONMENT = true;

function RecordList() {
  const [id, select] = useState<string>();
  const trigger = useRef<HTMLButtonElement>(null);
  return <>{["A", "B"].map(name => (
    <button key={name} onClick={event => { trigger.current = event.currentTarget; select(name); }}>{name}</button>
  ))}
    <RecordInspector trigger={trigger} recordId={id} title={id} label="记录详情" onClose={() => select(undefined)}>
      {id}
    </RecordInspector>
  </>;
}

it("keeps the wide list interactive and returns focus to the last inspected record", async () => {
  const media = Object.assign(new EventTarget(), { matches: true });
  vi.stubGlobal("matchMedia", vi.fn().mockReturnValue(media));
  const container = document.body.appendChild(document.createElement("div"));
  const root = createRoot(container);
  try {
    await act(async () => root.render(<RecordList />));
    const [first, second] = container.querySelectorAll("button");
    await act(async () => first.click());
    const panel = container.querySelector("aside")!;
    expect(panel).toHaveFocus();
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    await act(async () => second.click());
    expect(panel).toHaveTextContent("B");
    await act(async () => panel.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
    expect(container.querySelector("aside")).toBeNull();
    expect(second).toHaveFocus();
  } finally {
    await act(async () => root.unmount());
    container.remove();
    vi.unstubAllGlobals();
  }
});
