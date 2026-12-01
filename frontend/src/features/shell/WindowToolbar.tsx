import { createContext, useContext, useSyncExternalStore, type ReactNode } from "react";
import { createPortal } from "react-dom";

export const ToolbarSlot = createContext<HTMLDivElement | null>(null);

export function WindowToolbar({ children }: { children: ReactNode }) {
  const target = useContext(ToolbarSlot);
  return target ? createPortal(children, target) : children;
}

const desktopQuery = "(min-width: 1001px)";
const subscribe = (notify: () => void) => {
  const query = window.matchMedia(desktopQuery);
  query.addEventListener?.("change", notify);
  return () => query.removeEventListener?.("change", notify);
};
export function useDesktopWindow() {
  return useSyncExternalStore(subscribe, () => window.matchMedia(desktopQuery).matches, () => false);
}
