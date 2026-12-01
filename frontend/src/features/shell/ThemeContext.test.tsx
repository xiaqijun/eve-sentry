import "@testing-library/jest-dom/vitest";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { THEME_STORAGE_KEY, ThemeProvider, useTheme } from "./ThemeContext";
import { ThemeToggle } from "./ThemeToggle";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean })
  .IS_REACT_ACT_ENVIRONMENT = true;

function ThemeProbe() {
  const { theme, setPreference } = useTheme();
  return <>
    <span data-testid="theme">{theme}</span>
    <button onClick={() => setPreference("dark")}>暗色</button>
    <button onClick={() => setPreference("system")}>跟随系统</button>
  </>;
}

describe("ThemeProvider", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  const matchMedia = window.matchMedia;

  beforeEach(() => {
    localStorage.clear();
    document.documentElement.removeAttribute("data-theme");
    document.body.removeAttribute("data-theme");
    vi.stubGlobal("matchMedia", vi.fn().mockReturnValue({ matches: false }));
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    container.remove();
    vi.stubGlobal("matchMedia", matchMedia);
  });

  it("restores a saved theme and synchronizes the document", async () => {
    localStorage.setItem(THEME_STORAGE_KEY, "dark");
    await act(async () => root.render(<ThemeProvider><ThemeProbe /></ThemeProvider>));

    expect(container).toHaveTextContent("dark");
    expect(document.documentElement).toHaveAttribute("data-theme", "dark");
    expect(document.documentElement).toHaveClass("dark");
    expect(document.body).toHaveAttribute("data-theme", "dark");
  });

  it("follows the system preference when no saved value exists", async () => {
    vi.stubGlobal("matchMedia", vi.fn().mockReturnValue({ matches: true }));
    await act(async () => root.render(<ThemeProvider><ThemeProbe /></ThemeProvider>));
    expect(container.querySelector('[data-testid="theme"]')).toHaveTextContent("dark");
  });

  it("persists an explicit theme and resumes tracking the system when selected", async () => {
    const media = new EventTarget();
    vi.stubGlobal("matchMedia", vi.fn().mockReturnValue(Object.assign(media, { matches: false })));
    await act(async () => root.render(<ThemeProvider><ThemeToggle /><ThemeProbe /></ThemeProvider>));
    expect(container.querySelector('[role="combobox"]')).toHaveAccessibleName("主题");
    const buttons = [...container.querySelectorAll("button")];
    await act(async () => buttons.find((button) => button.textContent === "暗色" && !button.hasAttribute("role"))?.click());
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    expect(document.body).toHaveAttribute("data-theme", "dark");
    await act(async () => buttons.find((button) => button.textContent === "跟随系统" && !button.hasAttribute("role"))?.click());
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("system");
    expect(document.body).toHaveAttribute("data-theme", "light");
    expect(document.documentElement).not.toHaveClass("dark");
    await act(async () => media.dispatchEvent(Object.assign(new Event("change"), { matches: true })));
    expect(document.body).toHaveAttribute("data-theme", "dark");
  });
});
