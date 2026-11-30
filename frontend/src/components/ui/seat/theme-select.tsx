import { Monitor, Moon, Sun } from "lucide-react";
import { msg } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { Select } from "./select";

export type ThemePreference = "system" | "light" | "dark";

export function ThemeSelect({ value, onChange, className }: {
  value: ThemePreference;
  onChange: (value: ThemePreference) => void;
  className?: string;
}) {
  return <Select label={msg("主题")} value={value} className={cn("theme-switch", className)}
    onValueChange={(value) => onChange(value as ThemePreference)}
    options={[
      { value: "system", label: msg("跟随系统"), leading: <Monitor size={18} aria-hidden="true" /> },
      { value: "light", label: msg("浅色"), leading: <Sun size={18} aria-hidden="true" /> },
      { value: "dark", label: msg("暗色"), leading: <Moon size={18} aria-hidden="true" /> },
    ]} />;
}
