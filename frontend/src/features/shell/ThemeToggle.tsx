import { ThemeSelect } from "@/components/ui";

import { useTheme } from "./ThemeContext";

export function ThemeToggle({ className = "" }: { className?: string }) {
  const { preference, setPreference } = useTheme();
  return <ThemeSelect value={preference} onChange={setPreference} className={className} />;
}
