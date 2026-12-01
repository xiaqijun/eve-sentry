import { describe, expect, it } from "vitest";
import shell from "../../../index.html?raw";
import { THEME_STORAGE_KEY } from "./ThemeContext";

describe("appearance before React starts", () => {
  it.each([
    ["dark", "light", "dark"],
    ["light", "dark", "light"],
    ["system", "dark", "dark"],
    ["invalid", "light", "light"],
    [null, "dark", "dark"],
  ])("applies %s with a %s system appearance", (saved, system, expected) => {
    const page = new DOMParser().parseFromString(shell, "text/html");
    const bootstrap = page.head.querySelector("script:not([src]):not([type=module])");
    expect(bootstrap).not.toBeNull();
    const run = new Function("document", "matchMedia", "localStorage", bootstrap!.textContent);
    const matchMedia = (query: string) => ({
      matches: query === "(prefers-color-scheme: dark)" && system === "dark",
    });
    run(page, matchMedia, {
      getItem(key: string) {
        if (saved === null) throw new Error("Storage unavailable");
        return key === THEME_STORAGE_KEY ? saved : null;
      },
    });
    expect(page.documentElement.dataset.theme).toBe(expected);
    expect(page.documentElement.style.colorScheme).toBe(expected);
    expect(page.documentElement.classList.contains("dark")).toBe(expected === "dark");
  });
});
