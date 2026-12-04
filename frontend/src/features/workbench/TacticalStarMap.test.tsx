import "@testing-library/jest-dom/vitest";
import { act, forwardRef, useImperativeHandle, useState } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, test, vi } from "vitest";

import { TacticalStarMap } from "./TacticalStarMap";
import type { TacticalGraphData } from "./tacticalGraph";
import { THEME_STORAGE_KEY, ThemeProvider } from "../shell/ThemeContext";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean })
  .IS_REACT_ACT_ENVIRONMENT = true;

const forceGraphMock = vi.hoisted(() => ({
  latestProps: null as Record<string, unknown> | null,
  graph2ScreenCoords: vi.fn((x: number, y: number) => ({ x, y })),
  pauseAnimation: vi.fn(),
  resumeAnimation: vi.fn(),
  screen2GraphCoords: vi.fn((x: number, y: number) => ({ x, y })),
  zoom: vi.fn(),
  centerAt: vi.fn(),
}));

vi.mock("react-force-graph-2d", () => ({
  default: forwardRef((props: Record<string, unknown>, ref) => {
    useImperativeHandle(ref, () => ({
      graph2ScreenCoords: forceGraphMock.graph2ScreenCoords,
      pauseAnimation: forceGraphMock.pauseAnimation,
      resumeAnimation: forceGraphMock.resumeAnimation,
      screen2GraphCoords: forceGraphMock.screen2GraphCoords,
      zoomToFit: vi.fn(),
      zoom: forceGraphMock.zoom,
      centerAt: forceGraphMock.centerAt,
      getGraphBbox: (include = (_node: TacticalGraphData["nodes"][number]) => true) => {
        const nodes = (props.graphData as TacticalGraphData).nodes.filter(include);
        if (!nodes.length) return null;
        const xs = nodes.map(node => node.x), ys = nodes.map(node => node.y);
        return { x: [Math.min(...xs) - 4, Math.max(...xs) + 4], y: [Math.min(...ys) - 4, Math.max(...ys) + 4] };
      },
    }));
    forceGraphMock.latestProps = props;
    return <div data-testid="force-graph" />;
  }),
}));

const graphData: TacticalGraphData = {
  nodes: [
    {
      id: "0-UVHJ",
      name: "0-UVHJ",
      systemId: 30003615,
      x: 100,
      y: 120,
      fx: 100,
      fy: 120,
      security: -0.1,
      hostileCount: 0,
      reportCount: 0,
      observationCount: 0,
      channelIntelCount: 0,
      killCount: null,
      monitorCount: 0,
      monitorOnlineCount: 0,
      monitorLabels: [],
      hasAlerts: false,
      isSelected: false,
      threatLevel: "unknown",
      threatScore: null,
    },
    {
      id: "NCG-PW",
      name: "NCG-PW",
      systemId: 30003616,
      x: 180,
      y: 150,
      fx: 180,
      fy: 150,
      security: -0.3,
      hostileCount: 1,
      reportCount: 1,
      observationCount: 1,
      channelIntelCount: 0,
      killCount: null,
      monitorCount: 0,
      monitorOnlineCount: 0,
      monitorLabels: [],
      hasAlerts: true,
      isSelected: false,
      threatLevel: "high",
      threatScore: 80,
    },
  ],
  links: [{ source: "0-UVHJ", target: "NCG-PW" }],
};

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("TacticalStarMap", () => {
  test("opens hostile details from the location menu without listing the summary as a second system", async () => {
    const container = document.body.appendChild(document.createElement("div"));
    const toolbar = document.body.appendChild(document.createElement("span"));
    const root = createRoot(container);
    const locate = vi.fn();
    const select = vi.fn();
    const hostile = graphData.nodes[1];
    const data: TacticalGraphData = {
      ...graphData,
      nodes: [...graphData.nodes, { ...hostile, id: "summary", kind: "hostile-summary" }],
    };
    try {
      function MenuMap() {
        const [id, setId] = useState<number | null>(null);
        return <TacticalStarMap graphData={{ ...data, nodes: data.nodes.map(node => ({ ...node, isSelected: node.systemId === id })) }}
          locationSlot={toolbar} onLocateSystem={locate} onSelectSystem={next => { select(next); setId(next); }} />;
      }
      await act(async () => root.render(<MenuMap />));
      const trigger = toolbar.querySelector("button")!;
      await act(async () => {
        trigger.focus();
        trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
      });
      const items = document.querySelectorAll<HTMLElement>('[role="menuitem"]');
      expect(items).toHaveLength(2);
      await act(async () => items[1].click());
      expect(locate).toHaveBeenCalledWith(hostile.name);
      expect(select).toHaveBeenCalledWith(hostile.systemId);
      expect(container.querySelector("aside")).toHaveAccessibleName("NCG-PW 星系详情");
      expect(container.querySelector('[data-kind="hostile"]')).toHaveAttribute("aria-selected", "true");
    } finally {
      await act(async () => root.unmount());
      toolbar.remove();
      container.remove();
    }
  });

  test("refits for topology without refitting on live updates", async () => {
    vi.useFakeTimers();
    forceGraphMock.zoom.mockClear();
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);

    await act(async () => {
      root.render(
        <TacticalStarMap graphData={graphData} onSelectSystem={() => {}} />,
      );
    });
    act(() => vi.advanceTimersByTime(400));

    expect(forceGraphMock.centerAt).toHaveBeenLastCalledWith(140, 135, expect.any(Number));
    expect(forceGraphMock.zoom).toHaveBeenCalledTimes(1);

    const refreshedGraphData: TacticalGraphData = {
      ...graphData,
      nodes: graphData.nodes.map((node) => ({
        ...node,
        hostileCount: node.hostileCount + 1,
      })),
    };
    await act(async () => {
      root.render(
        <TacticalStarMap
          graphData={refreshedGraphData}
          onSelectSystem={() => {}}
        />,
      );
    });
    act(() => vi.advanceTimersByTime(400));

    expect(forceGraphMock.zoom).toHaveBeenCalledTimes(1);

    const topologyGraphData = {
      ...refreshedGraphData,
      nodes: refreshedGraphData.nodes.map(node => ({ ...node, x: node.x + 300, fx: node.fx + 300 })),
    };
    await act(async () => {
      root.render(<TacticalStarMap topologyReady graphData={topologyGraphData} onSelectSystem={() => {}} />);
    });
    expect(forceGraphMock.centerAt).toHaveBeenLastCalledWith(440, 135, 0);
    expect(forceGraphMock.zoom).toHaveBeenCalledTimes(2);

    await act(async () => {
      root.render(
        <TacticalStarMap
          fitSignal={1}
          topologyReady
          graphData={topologyGraphData}
          onSelectSystem={() => {}}
        />,
      );
    });
    act(() => vi.advanceTimersByTime(400));

    expect(forceGraphMock.zoom).toHaveBeenCalledTimes(3);

    await act(async () => {
      root.unmount();
    });
    container.remove();
  });

  test("keeps an isolated alarm at natural scale and frames nearby gates when locating it", async () => {
    vi.useFakeTimers();
    const root = createRoot(document.createElement("div"));
    const alarm = { ...graphData.nodes[1], kind: "system" as const };
    try {
      await act(async () => root.render(<TacticalStarMap graphData={{ nodes: [alarm], links: [] }} onSelectSystem={() => {}} />));
      act(() => vi.advanceTimersByTime(400));
      expect(forceGraphMock.zoom).toHaveBeenLastCalledWith(1, expect.any(Number));
      expect(forceGraphMock.centerAt).toHaveBeenLastCalledWith(alarm.x, alarm.y, expect.any(Number));
      const neighbor = { ...graphData.nodes[0], x: alarm.x + 600 };
      const distant = { ...neighbor, name: "Remote", id: "Remote", x: alarm.x + 9000 };
      await act(async () => root.render(<TacticalStarMap focusSystemId={alarm.systemId}
        focusArea={new Set([alarm.name, neighbor.name])}
        graphData={{ nodes: [alarm, neighbor, distant], links: [] }} onSelectSystem={() => {}} />));
      act(() => vi.advanceTimersByTime(400));
      expect(forceGraphMock.centerAt).toHaveBeenLastCalledWith(alarm.x, alarm.y, expect.any(Number));
      const scale = forceGraphMock.zoom.mock.lastCall![0];
      expect(600 * scale).toBeLessThan(450);
      expect(600 * scale).toBeGreaterThan(200);
    } finally {
      await act(async () => root.unmount());
    }
  });

  test("uses a custom high-contrast link painter for gate connections", async () => {
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);

    await act(async () => {
      root.render(
        <TacticalStarMap graphData={graphData} onSelectSystem={() => {}} />,
      );
    });

    expect(forceGraphMock.latestProps?.linkCanvasObject).toEqual(
      expect.any(Function),
    );
    expect(forceGraphMock.latestProps?.linkCanvasObjectMode).toEqual(
      expect.any(Function),
    );

    await act(async () => {
      root.unmount();
    });
    container.remove();
  });

  test("reveals systems in sequence and extends each gate after its endpoints appear", async () => {
    vi.useFakeTimers();
    const container = document.body.appendChild(document.createElement("div"));
    const root = createRoot(container);
    const [scout, hostile] = graphData.nodes;
    const nearby = { ...scout, id: "Nearby", x: 260, y: 150 };
    const distant = { ...scout, id: "Distant", x: 340, y: 150 };
    const gate = { source: nearby, target: hostile };
    const full: TacticalGraphData = {
      nodes: [scout, hostile, nearby, distant],
      links: [{ source: nearby.id, target: hostile.id }],
    };
    const isVisible = (node: typeof scout) =>
      (forceGraphMock.latestProps?.nodeVisibility as (node: typeof scout) => boolean)(node);
    const context = {
      save: vi.fn(), restore: vi.fn(), beginPath: vi.fn(),
      moveTo: vi.fn(), lineTo: vi.fn(), stroke: vi.fn(),
    };
    const drawGate = () => (forceGraphMock.latestProps?.linkCanvasObject as Function)(gate, context, 1);

    try {
      await act(async () => root.render(<TacticalStarMap graphData={{ nodes: [scout, hostile], links: [] }}
        onSelectSystem={() => {}} />));
      expect(isVisible(hostile)).toBe(true);
      expect(isVisible(scout)).toBe(false);
      act(() => vi.advanceTimersByTime(100));
      expect(isVisible(scout)).toBe(true);

      await act(async () => root.render(<TacticalStarMap topologyReady graphData={full} onSelectSystem={() => {}} />));
      expect(isVisible(hostile)).toBe(true);
      expect(isVisible(nearby)).toBe(false);
      act(() => vi.advanceTimersByTime(60));
      expect(isVisible(nearby)).toBe(true);
      expect(isVisible(distant)).toBe(false);
      drawGate();
      expect(context.stroke).not.toHaveBeenCalled();

      act(() => vi.advanceTimersByTime(230));
      expect(isVisible(distant)).toBe(true);
      drawGate();
      expect(context.moveTo).toHaveBeenLastCalledWith(hostile.x, hostile.y);
      const [partialX, y] = context.lineTo.mock.lastCall!;
      expect(partialX).toBeGreaterThan(hostile.x);
      expect(partialX).toBeLessThan(nearby.x);
      expect(y).toBe(hostile.y);

      act(() => vi.advanceTimersByTime(800));
      await act(async () => root.render(<TacticalStarMap topologyReady graphData={{
        ...full, nodes: [scout, { ...hostile, hostileCount: 5 }, nearby, distant],
      }} onSelectSystem={() => {}} />));
      expect(isVisible(nearby)).toBe(true);
      drawGate();
      expect(context.moveTo).toHaveBeenLastCalledWith(nearby.x, nearby.y);
      expect(context.lineTo).toHaveBeenLastCalledWith(hostile.x, hostile.y);
    } finally {
      await act(async () => root.unmount());
      container.remove();
    }
  });

  test("keeps the graph renderable when motion is reduced and pauses it when hidden", async () => {
    vi.useFakeTimers();
    forceGraphMock.pauseAnimation.mockClear();
    forceGraphMock.resumeAnimation.mockClear();
    const matchMedia = vi.fn().mockReturnValue({
      matches: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    } as unknown as MediaQueryList);
    vi.stubGlobal("matchMedia", matchMedia);
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);

    await act(async () => {
      root.render(
        <TacticalStarMap graphData={graphData} onSelectSystem={() => {}} />,
      );
    });

    expect(forceGraphMock.resumeAnimation).toHaveBeenCalled();
    expect(forceGraphMock.latestProps?.autoPauseRedraw).toBe(false);
    expect(forceGraphMock.latestProps?.linkDirectionalParticles).toBe(0);
    act(() => vi.advanceTimersByTime(1000));
    const particleCount = forceGraphMock.latestProps?.linkDirectionalParticles as Function;
    const particleColor = forceGraphMock.latestProps?.linkDirectionalParticleColor as Function;
    const activeLink = {
      ...graphData.links[0],
      source: graphData.nodes[0],
      target: graphData.nodes[1],
    };
    expect(particleCount(activeLink)).toBe(2);
    expect(particleColor(activeLink)).toBe("rgba(214, 69, 61, 0.82)");

    matchMedia.mockReturnValue({
      matches: true,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    } as unknown as MediaQueryList);
    await act(async () => {
      root.unmount();
    });

    forceGraphMock.pauseAnimation.mockClear();
    forceGraphMock.resumeAnimation.mockClear();
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
    const reducedMotionRoot = createRoot(container);
    await act(async () => {
      reducedMotionRoot.render(
        <TacticalStarMap graphData={graphData} onSelectSystem={() => {}} />,
      );
    });
    expect(forceGraphMock.resumeAnimation).toHaveBeenCalled();
    expect(forceGraphMock.pauseAnimation).not.toHaveBeenCalled();
    expect(forceGraphMock.latestProps?.autoPauseRedraw).toBe(true);
    expect(forceGraphMock.latestProps?.linkDirectionalParticles).toBe(0);
    expect(graphData.nodes.every(forceGraphMock.latestProps?.nodeVisibility as (node: typeof graphData.nodes[number]) => boolean)).toBe(true);
    expect(container.querySelector(".reduce-motion")).toBeInTheDocument();
    hidden.mockReturnValue(true);
    await act(async () => document.dispatchEvent(new Event("visibilitychange")));
    expect(forceGraphMock.pauseAnimation).toHaveBeenCalled();

    await act(async () => reducedMotionRoot.render(<TacticalStarMap graphData={{ nodes: [], links: [] }} onSelectSystem={() => {}} />));
    expect(container.querySelector('[data-testid="force-graph"]')).not.toBeInTheDocument();
    expect(container.querySelector(".tactical-star-map-empty")).toBeInTheDocument();
    await act(async () => {
      reducedMotionRoot.unmount();
    });
    container.remove();
  });

  test("leaves the graph free of hostile summary callouts", async () => {
    const container = document.createElement("div");
    const root = createRoot(container);
    try {
      await act(async () => root.render(<TacticalStarMap graphData={graphData} onSelectSystem={() => {}} />));
      expect(forceGraphMock.latestProps?.onRenderFramePre).toBeUndefined();
      expect(container.querySelector("aside")).toBeNull();
    } finally {
      await act(async () => root.unmount());
    }
  });

  test("retracts gates before fading nodes and releases the canvas when activity ends", async () => {
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    vi.useFakeTimers();
    try {
      const renderMap = (data: TacticalGraphData, focusSystemId?: number) => act(async () => {
        root.render(<TacticalStarMap graphData={data} focusSystemId={focusSystemId} onSelectSystem={() => {}} />);
      });
      await renderMap(graphData, graphData.nodes[0].systemId);
      const original = container.querySelector('[data-testid="force-graph"]');
      expect(original).toBeInTheDocument();
      act(() => vi.advanceTimersByTime(1000));
      forceGraphMock.pauseAnimation.mockClear();

      await renderMap({ links: [], nodes: [] });
      expect(original).toBeInTheDocument();
      expect(forceGraphMock.latestProps?.graphData).toEqual({ links: [], nodes: [] });
      expect(forceGraphMock.latestProps?.enablePointerInteraction).toBe(false);
      const context = {
        save: vi.fn(), restore: vi.fn(), beginPath: vi.fn(),
        moveTo: vi.fn(), lineTo: vi.fn(), arc: vi.fn(), stroke: vi.fn(),
      };
      const paintDepartures = () => (forceGraphMock.latestProps?.onRenderFramePre as Function)(context, 1);
      paintDepartures();
      const [firstX, firstY] = context.lineTo.mock.lastCall!;
      act(() => vi.advanceTimersByTime(180));
      await renderMap({ links: [], nodes: [] });
      paintDepartures();
      const [partialX, partialY] = context.lineTo.mock.lastCall!;
      const [originX, originY] = context.moveTo.mock.lastCall!;
      expect(Math.hypot(partialX - originX, partialY - originY))
        .toBeLessThan(Math.hypot(firstX - originX, firstY - originY));
      expect(context.arc.mock.calls.slice(-2).map(args => args[2])).toEqual([5, 5]);

      act(() => vi.advanceTimersByTime(230));
      paintDepartures();
      const fadingRadii = context.arc.mock.calls.slice(-2).map(args => args[2]);
      expect(fadingRadii[0]).toBeLessThan(fadingRadii[1]);
      act(() => vi.advanceTimersByTime(200));
      expect(container.querySelector(".tactical-star-map-empty")).toHaveTextContent("暂无实时敌对目标");
      expect(original).not.toBeInTheDocument();
      expect(forceGraphMock.pauseAnimation).toHaveBeenCalled();

      forceGraphMock.centerAt.mockClear();
      forceGraphMock.resumeAnimation.mockClear();
      await renderMap(graphData);
      await act(async () => { vi.advanceTimersByTime(100); });
      expect(container.querySelector(".tactical-star-map-empty")).toBeNull();
      expect(container.querySelector('[data-testid="force-graph"]')).toBeInTheDocument();
      expect(forceGraphMock.resumeAnimation).toHaveBeenCalled();
      expect(forceGraphMock.centerAt).toHaveBeenCalledWith(140, 135, 0);
    } finally {
      await act(async () => root.unmount());
      vi.useRealTimers();
      container.remove();
    }
  });

  test("cancels the corresponding departures when a system and its gate return", async () => {
    const root = createRoot(document.createElement("div"));
    vi.useFakeTimers();
    try {
      await act(async () => root.render(<TacticalStarMap graphData={graphData} onSelectSystem={() => {}} />));
      act(() => vi.advanceTimersByTime(1000));
      await act(async () => root.render(<TacticalStarMap graphData={{ links: [], nodes: graphData.nodes.slice(0, 1) }}
        onSelectSystem={() => {}} />));
      expect(forceGraphMock.latestProps?.onRenderFramePre).toEqual(expect.any(Function));

      await act(async () => root.render(<TacticalStarMap graphData={graphData} onSelectSystem={() => {}} />));
      expect(forceGraphMock.latestProps?.graphData).toBe(graphData);
      expect(forceGraphMock.latestProps?.onRenderFramePre).toBeUndefined();
    } finally {
      await act(async () => root.unmount());
    }
  });

  test("draws system labels and compact threat badges without legacy HUD text", async () => {
    const monitoredGraphData: TacticalGraphData = {
      ...graphData,
      nodes: graphData.nodes.map((node) =>
        node.id === "0-UVHJ"
          ? {
              ...node,
              hostileCount: 3,
              onlinePilots: [{ name: "Iona", characterId: 15, monitoring: true, alerts: true }],
              killCount: 1,
              hasAlerts: true,
              monitorCount: 1,
              monitorOnlineCount: 1,
              monitorLabels: ["Tenal OCR Monitor"],
            }
          : node,
      ),
    };
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);

    await act(async () => {
      root.render(
        <TacticalStarMap
          graphData={monitoredGraphData}
          onSelectSystem={() => {}}
        />,
      );
    });

    const fillText = vi.fn();
    const arc = vi.fn();
    const fillColors: string[] = [];
    const strokeColors: string[] = [];
    let context: CanvasRenderingContext2D;
    const stroke = vi.fn(() => strokeColors.push(String(context.strokeStyle)));
    const measureText = vi.fn((text: string) => ({ width: text.length * 6 }));
    context = {
      save: vi.fn(),
      restore: vi.fn(),
      beginPath: vi.fn(),
      arc,
      fill: vi.fn(() => fillColors.push(String(context.fillStyle))),
      stroke,
      fillRect: vi.fn(),
      strokeText: vi.fn(),
      roundRect: vi.fn(),
      fillText,
      measureText,
    } as unknown as CanvasRenderingContext2D;
    const drawNode = forceGraphMock.latestProps?.nodeCanvasObject;

    expect(drawNode).toEqual(expect.any(Function));
    (drawNode as Function)(monitoredGraphData.nodes[0], context, 1);

    expect(fillText).not.toHaveBeenCalledWith(
      "在线 1",
      expect.any(Number),
      expect.any(Number),
    );
    expect(fillText).not.toHaveBeenCalledWith(
      "实时目标 3 记录 0 击杀 1",
      expect.any(Number),
      expect.any(Number),
    );
    expect(fillText).toHaveBeenCalledWith("0-UVHJ", expect.any(Number), expect.any(Number));
    expect(fillText).toHaveBeenCalledWith("敌 3", expect.any(Number), expect.any(Number));
    expect(fillText).toHaveBeenCalledWith("1", expect.any(Number), expect.any(Number));
    expect(fillColors).toEqual(["#475569", "#b83241"]);
    expect(strokeColors).toContain("#2167cf");
    expect(arc).toHaveBeenCalled();

    fillColors.length = 0;
    (drawNode as Function)({ ...monitoredGraphData.nodes[0], hostileCount: 0 }, context, 1);
    expect(fillColors).toEqual(["#167144"]);

    await act(async () => {
      root.unmount();
    });
    container.remove();
  });

  test.each(["light", "dark"])("shows live roster counts, identity, and adjacent systems in %s appearance", async theme => {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme);
    const container = document.body.appendChild(document.createElement("div"));
    const root = createRoot(container);
    const choose = vi.fn();
    const hostile = {
      ...graphData.nodes[1], isSelected: true, hostileCount: 3, currentHostileKnown: true,
      onlinePilots: [{ name: "Iona", characterId: null, monitoring: false, alerts: null }],
      hostileMembers: [{ name: "Pilot One", characterId: 90000001, corporation: "Red Horizon",
        alliance: "Northern Threat", threatLevel: "high" as const, threatScore: 88 }],
    };
    try {
      await act(async () => root.render(<ThemeProvider><TacticalStarMap
        graphData={{ ...graphData, nodes: [graphData.nodes[0], hostile] }} onSelectSystem={choose} /></ThemeProvider>));
      const detail = container.querySelector("aside")!;
      expect(detail).toHaveAccessibleName("NCG-PW 星系详情");
      expect(detail.querySelector('[data-kind="hostile"]')).toHaveAccessibleName("敌对 · 3 人");
      expect(detail.querySelector('[aria-label="2 人待识别"]')).toHaveTextContent("+2待识别");
      const person = detail.querySelector<HTMLButtonElement>(".system-person")!;
      expect(person).toHaveTextContent("Pilot One");
      expect(person.querySelector('[data-slot="avatar-fallback"]')).toHaveTextContent("PO");
      expect(detail.querySelector(".system-online-preview")).toHaveAccessibleName("查看全部 1 名在线角色");
      await act(async () => person.click());
      expect(detail.querySelector(".system-online-preview")).toBeNull();
      expect(detail).toHaveTextContent("Red Horizon");
      expect(detail).toHaveTextContent("Northern Threat");
      expect(detail.querySelector("a")).toHaveAttribute("href", "https://zkillboard.com/character/90000001/");
      await act(async () => person.click());
      await act(async () => detail.querySelector<HTMLButtonElement>(".system-online-preview")!.click());
      expect(detail.querySelector('[data-kind="online"]')).toHaveFocus();
      expect(detail.querySelector(".system-online-preview")).toBeNull();
      expect(detail).toHaveTextContent("Iona");
      expect(detail).not.toHaveTextContent("Pilot One");
      await act(async () => detail.querySelector<HTMLButtonElement>('[aria-label="查看相邻星系 0-UVHJ"]')!.click());
      expect(choose).toHaveBeenCalledWith(30003615);
      await act(async () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" })));
      expect(choose).toHaveBeenCalledWith(null);
      expect(document.documentElement.dataset.theme).toBe(theme);
    } finally {
      await act(async () => root.unmount());
      window.localStorage.removeItem(THEME_STORAGE_KEY);
      container.remove();
    }
  });

  test("shows unknown coverage in the mobile drawer without reporting zero hostiles", async () => {
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: query === "(max-width: 767px)", addEventListener: vi.fn(), removeEventListener: vi.fn(),
    }));
    const container = document.body.appendChild(document.createElement("div"));
    const root = createRoot(container);
    const choose = vi.fn();
    const current = { ...graphData.nodes[1], isSelected: true, currentHostileKnown: false, hostileCount: 0 };
    try {
      await act(async () => root.render(<TacticalStarMap
        graphData={{ ...graphData, nodes: [graphData.nodes[0], current] }} onSelectSystem={choose} />));
      const drawer = document.querySelector('[role="dialog"]')!;
      expect(drawer).toHaveAccessibleName("NCG-PW 星系详情");
      expect(drawer).toHaveAttribute("data-side", "bottom");
      const choice = drawer.querySelector<HTMLButtonElement>('[data-kind="hostile"]')!;
      expect(choice).toHaveAccessibleName("敌对 · 未知");
      await act(async () => choice.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })));
      expect(drawer).toHaveTextContent("暂无敌情数据");
      await act(async () => drawer.querySelector<HTMLButtonElement>('[data-slot="sheet-close"]')!.click());
      expect(choose).toHaveBeenCalledWith(null);
    } finally {
      await act(async () => root.unmount());
      container.remove();
    }
  });

  test("keeps the complete roster and live neighbor summaries when the selected system is crowded", async () => {
    const container = document.body.appendChild(document.createElement("div"));
    const root = createRoot(container);
    const choose = vi.fn();
    const pilots = Array.from({ length: 40 }, (_, index) => ({
      name: `Pilot ${index + 1}`, characterId: index + 1, monitoring: false, alerts: null,
    }));
    const neighbor = { ...graphData.nodes[0], onlinePilots: pilots.slice(0, 2), hostileCount: 1, currentHostileKnown: true };
    const selected = { ...graphData.nodes[1], onlinePilots: pilots, isSelected: true, hostileCount: 0,
      neighbors: [{ name: neighbor.name, systemId: neighbor.systemId! }, { name: "Unobserved", systemId: 99 }] };
    try {
      await act(async () => root.render(<ThemeProvider><TacticalStarMap
        graphData={{nodes: [neighbor, selected], links: graphData.links}} onSelectSystem={choose} /></ThemeProvider>));
      const roster = container.querySelector('[role="tabpanel"][data-state="active"]')!;
      expect(roster.querySelectorAll("li")).toHaveLength(40);
      expect(roster).toHaveTextContent("Pilot 40");
      const gate = container.querySelector<HTMLButtonElement>('[aria-label="查看相邻星系 0-UVHJ"]')!;
      expect(gate).toHaveAccessibleDescription("2 人在线，1 名敌对");
      expect(container.querySelector('[aria-label="查看相邻星系 Unobserved"]')).toHaveAccessibleDescription("0 人在线，敌情未知");
      expect(roster).not.toContainElement(gate);
      await act(async () => gate.click());
      expect(choose).toHaveBeenCalledWith(neighbor.systemId);
    } finally {
      await act(async () => root.unmount());
      container.remove();
    }
  });
});
