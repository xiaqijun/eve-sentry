import "@testing-library/jest-dom/vitest";
import { act, forwardRef, useImperativeHandle } from "react";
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
  zoomToFit: vi.fn(),
}));

vi.mock("react-force-graph-2d", () => ({
  default: forwardRef((props: Record<string, unknown>, ref) => {
    useImperativeHandle(ref, () => ({
      graph2ScreenCoords: forceGraphMock.graph2ScreenCoords,
      pauseAnimation: forceGraphMock.pauseAnimation,
      resumeAnimation: forceGraphMock.resumeAnimation,
      screen2GraphCoords: forceGraphMock.screen2GraphCoords,
      zoomToFit: forceGraphMock.zoomToFit,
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
      await act(async () => root.render(<TacticalStarMap graphData={data} locationSlot={toolbar}
        onLocateSystem={locate} onSelectSystem={select} />));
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
      expect(document.querySelector('[role="dialog"]')).toHaveTextContent("NCG-PW · 敌对详情");
    } finally {
      await act(async () => root.unmount());
      toolbar.remove();
      container.remove();
    }
  });

  test("preserves the user zoom when refreshed graph data arrives", async () => {
    vi.useFakeTimers();
    forceGraphMock.zoomToFit.mockClear();
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);

    await act(async () => {
      root.render(
        <TacticalStarMap graphData={graphData} onSelectSystem={() => {}} />,
      );
    });
    act(() => vi.advanceTimersByTime(400));

    expect(forceGraphMock.zoomToFit).toHaveBeenCalledTimes(2);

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

    expect(forceGraphMock.zoomToFit).toHaveBeenCalledTimes(2);

    await act(async () => {
      root.render(
        <TacticalStarMap
          fitSignal={1}
          graphData={refreshedGraphData}
          onSelectSystem={() => {}}
        />,
      );
    });
    act(() => vi.advanceTimersByTime(400));

    expect(forceGraphMock.zoomToFit).toHaveBeenCalledTimes(4);

    await act(async () => {
      root.unmount();
    });
    container.remove();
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

  test("keeps the graph renderable when motion is reduced and pauses it when hidden", async () => {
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
    expect(container.querySelector(".reduce-motion")).toBeInTheDocument();
    hidden.mockReturnValue(true);
    await act(async () => document.dispatchEvent(new Event("visibilitychange")));
    expect(forceGraphMock.pauseAnimation).toHaveBeenCalled();

    await act(async () => {
      reducedMotionRoot.unmount();
    });
    container.remove();
  });

  test("uses the pre-render hook only to lay out hostile summaries", async () => {
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);

    await act(async () => {
      root.render(
        <TacticalStarMap graphData={graphData} onSelectSystem={() => {}} />,
      );
    });

    const onRenderFramePre = forceGraphMock.latestProps?.onRenderFramePre as Function;
    const fillRect = vi.fn();
    expect(onRenderFramePre).toEqual(expect.any(Function));
    onRenderFramePre({ fillRect } as unknown as CanvasRenderingContext2D, 1);
    expect(fillRect).not.toHaveBeenCalled();

    await act(async () => {
      root.unmount();
    });
    container.remove();
  });

  test("shows a readable empty state when there are no live hostile targets", async () => {
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);

    await act(async () => {
      root.render(
        <TacticalStarMap
          graphData={{ links: [], nodes: [] }}
          onSelectSystem={() => {}}
        />,
      );
    });

    const emptyState = container.querySelector(".tactical-star-map-empty");
    expect(emptyState).toHaveTextContent("暂无实时敌对目标");
    expect(container.querySelector('[data-testid="force-graph"]')).toBeInTheDocument();

    await act(async () => {
      root.unmount();
    });
    container.remove();
  });

  test("draws system labels and compact threat badges without legacy HUD text", async () => {
    const monitoredGraphData: TacticalGraphData = {
      ...graphData,
      nodes: graphData.nodes.map((node) =>
        node.id === "0-UVHJ"
          ? {
              ...node,
              hostileCount: 3,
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
    const strokeColors: string[] = [];
    let context: CanvasRenderingContext2D;
    const stroke = vi.fn(() => strokeColors.push(String(context.strokeStyle)));
    const measureText = vi.fn((text: string) => ({ width: text.length * 6 }));
    context = {
      save: vi.fn(),
      restore: vi.fn(),
      beginPath: vi.fn(),
      arc,
      fill: vi.fn(),
      stroke,
      fillRect: vi.fn(),
      strokeRect: vi.fn(),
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
    expect(fillText).toHaveBeenCalledWith("3", expect.any(Number), expect.any(Number));
    expect(fillText).not.toHaveBeenCalledWith("敌:", expect.any(Number), expect.any(Number));
    expect(fillText).not.toHaveBeenCalledWith("损:", expect.any(Number), expect.any(Number));
    expect(fillText).not.toHaveBeenCalledWith("1", expect.any(Number), expect.any(Number));
    expect(strokeColors).toContain("rgba(214, 69, 61, 0.24)");
    expect(arc.mock.calls.length).toBeGreaterThanOrEqual(5);

    await act(async () => {
      root.unmount();
    });
    container.remove();
  });

  test.each(["light", "dark"])("shows identity without ratings in %s hostile details", async (theme) => {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme);
    const hostileMembers = [
      {
        characterId: 90000001,
        name: "Pilot One",
        corporation: "Red Horizon",
        alliance: "Northern Threat",
        threatLevel: "high" as const,
        threatScore: 88,
      },
      {
        characterId: 90000002,
        name: "Pilot Two",
        corporation: "Red Horizon",
        alliance: "Northern Threat",
        threatLevel: "medium" as const,
        threatScore: 61,
      },
    ];
    const hostileCard = {
      ...graphData.nodes[1],
      id: "hostile-summary:NCG-PW",
      name: "NCG-PW",
      kind: "hostile-summary" as const,
      x: 304,
      y: 150,
      fx: 304,
      fy: 150,
      hostileAnchorX: 180,
      hostileAnchorY: 150,
      hostileCount: 2,
      threatLevel: "high" as const,
      threatScore: 88,
      hostileIntel: hostileMembers[0],
      hostileMembers,
    };
    const hostileGraphData: TacticalGraphData = {
      nodes: [...graphData.nodes, hostileCard],
      links: [
        ...graphData.links,
        {
          source: "NCG-PW",
          target: hostileCard.id,
          kind: "hostile-intel",
        },
      ],
    };
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);

    await act(async () => {
      root.render(
        <ThemeProvider>
          <TacticalStarMap
            graphData={hostileGraphData}
            onSelectSystem={() => {}}
          />
        </ThemeProvider>,
      );
    });

    const fillText = vi.fn();
    const fillRect = vi.fn();
    const strokeRect = vi.fn();
    const lineTo = vi.fn();
    const context = {
      save: vi.fn(),
      restore: vi.fn(),
      translate: vi.fn(),
      scale: vi.fn(),
      beginPath: vi.fn(),
      moveTo: vi.fn(),
      lineTo,
      arc: vi.fn(),
      fill: vi.fn(),
      stroke: vi.fn(),
      fillRect,
      strokeRect,
      fillText,
      measureText: vi.fn((text: string) => ({ width: text.length * 5 })),
      setLineDash: vi.fn(),
    } as unknown as CanvasRenderingContext2D;
    let drawNode = forceGraphMock.latestProps?.nodeCanvasObject;
    let drawLink = forceGraphMock.latestProps?.linkCanvasObject;
    let layoutNodes = forceGraphMock.latestProps?.onRenderFramePre;
    let onNodeClick = forceGraphMock.latestProps?.onNodeClick as Function;

    expect(drawNode).toEqual(expect.any(Function));
    expect(layoutNodes).toEqual(expect.any(Function));
    (layoutNodes as Function)(context, 1);
    expect(hostileCard.hostileCardHidden).toBe(true);

    await act(async () => {
      onNodeClick(hostileGraphData.nodes[1]);
    });
    drawNode = forceGraphMock.latestProps?.nodeCanvasObject;
    drawLink = forceGraphMock.latestProps?.linkCanvasObject;
    layoutNodes = forceGraphMock.latestProps?.onRenderFramePre;
    onNodeClick = forceGraphMock.latestProps?.onNodeClick as Function;
    (layoutNodes as Function)(context, 1);
    expect(hostileCard.hostileCardHidden).toBe(false);
    expect(document.body).toHaveTextContent("NCG-PW · 敌对详情");
    expect(document.body).toHaveTextContent("Pilot One");
    expect(document.body).toHaveTextContent("Pilot Two");
    expect(document.body).toHaveTextContent("2 名敌对");
    expect(document.body.querySelector(
      'a[aria-label="查看 Pilot One 的 zKillboard 战报"]',
    )).toHaveAttribute(
      "href",
      "https://zkillboard.com/character/90000001/",
    );
    expect(document.body.querySelector(
      'a[aria-label="查看 Pilot One 的 zKillboard 战报"]',
    )).toHaveAttribute("target", "_blank");
    (drawNode as Function)(hostileCard, context, 1);
    expect(fillText).toHaveBeenCalledWith("Pilot One", expect.any(Number), expect.any(Number));
    expect(document.body).not.toHaveTextContent(/高危|严重|中危|低危/);
    expect(fillText.mock.calls.map((call) => call[0]).join(" ")).not.toMatch(/高危|严重|中危|低危|88/);
    expect(fillText).toHaveBeenCalledWith("Red Horizon", expect.any(Number), expect.any(Number));
    expect(fillText).toHaveBeenCalledWith("Northern Threat", expect.any(Number), expect.any(Number));
    expect(fillText).toHaveBeenCalledWith("+1", expect.any(Number), expect.any(Number));
    expect(fillRect.mock.calls.length).toBeGreaterThanOrEqual(4);
    // The retired score track and animated score bar must not be painted.
    expect(fillRect.mock.calls.some((call) => call[3] === 3)).toBe(false);
    expect(strokeRect).toHaveBeenCalled();
    expect(document.documentElement.dataset.theme).toBe(theme);

    (drawLink as Function)(
      {
        ...hostileGraphData.links[1],
        source: graphData.nodes[1],
        target: hostileCard,
      },
      context,
    );
    expect(lineTo).toHaveBeenCalledTimes(3);

    (layoutNodes as Function)(context, 0.2);
    expect(hostileCard.hostileCardHidden).toBe(true);

    (layoutNodes as Function)(context, 1);
    expect(hostileCard.hostileCardHidden).toBe(false);
    onNodeClick = forceGraphMock.latestProps?.onNodeClick as Function;
    await act(async () => {
      onNodeClick(hostileGraphData.nodes[1]);
    });
    layoutNodes = forceGraphMock.latestProps?.onRenderFramePre;
    (layoutNodes as Function)(context, 1);
    expect(hostileCard.hostileCardHidden).toBe(false);

    window.localStorage.removeItem(THEME_STORAGE_KEY);
    await act(async () => {
      root.unmount();
    });
    container.remove();
  });
});
