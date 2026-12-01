import { ThemeSelect } from "@/components/ui/primitives/theme-select";

import { useTheme } from "./ThemeContext";

export function ThemeToggle({ className = "" }: { className?: string }) {
  const { preference, setPreference } = useTheme();
  return <ThemeSelect value={preference} onChange={setPreference} className={className} />;
}
