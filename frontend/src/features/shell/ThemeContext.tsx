import { createContext, type ReactNode, useContext, useEffect, useLayoutEffect, useMemo, useState } from "react";
import type { ThemePreference } from "@/components/ui/primitives/theme-select";

export type ThemeMode = "light" | "dark";

export const THEME_STORAGE_KEY = "eve-sentry-theme";

interface ThemeContextValue {
  theme: ThemeMode;
  preference: ThemePreference;
  setPreference: (preference: ThemePreference) => void;
}

const ThemeContext = createContext<ThemeContextValue>({
  theme: "light",
  preference: "system",
  setPreference: () => undefined,
});

function preferredTheme(): ThemePreference {
  try {
    const saved = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (saved === "light" || saved === "dark") {
      return saved;
    }
  } catch {
    // Storage can be unavailable in hardened browser contexts.
  }
  return "system";
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [preference, setPreference] = useState(preferredTheme);
  const [systemDark, setSystemDark] = useState(() => window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false);
  const theme = preference === "system" ? systemDark ? "dark" : "light" : preference;

  useEffect(() => {
    const system = window.matchMedia?.("(prefers-color-scheme: dark)");
    const onSystemChange = (event: MediaQueryListEvent) => setSystemDark(event.matches);
    const onStorageChange = (event: StorageEvent) => {
      if (event.key === THEME_STORAGE_KEY || event.key === null) setPreference(preferredTheme());
    };
    system?.addEventListener?.("change", onSystemChange);
    window.addEventListener("storage", onStorageChange);
    return () => {
      system?.removeEventListener?.("change", onSystemChange);
      window.removeEventListener("storage", onStorageChange);
    };
  }, []);

  useLayoutEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.classList.toggle("dark", theme === "dark");
    document.documentElement.style.colorScheme = theme;
    document.body.dataset.theme = theme;
    return () => {
      delete document.documentElement.dataset.theme;
      document.documentElement.classList.remove("dark");
      document.documentElement.style.colorScheme = "";
      delete document.body.dataset.theme;
    };
  }, [theme]);

  useEffect(() => {
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, preference);
    } catch {
      // Browser storage is optional for the current session.
    }
  }, [preference]);

  const value = useMemo<ThemeContextValue>(() => ({ theme, preference, setPreference }), [theme, preference]);

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme(): ThemeContextValue {
  return useContext(ThemeContext);
}
