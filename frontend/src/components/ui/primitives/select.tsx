import { msg } from "@/lib/i18n";
import { Select as SelectRoot, SelectContent, SelectGroup, SelectItem, SelectLabel, SelectTrigger, SelectValue } from "../mira/select";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import "./select.css";

export type SelectOption = {
  value: string;
  label: string;
  leading?: ReactNode;
  group?: string;
};

export function Select({
  label,
  value,
  onValueChange,
  options,
  placeholder = msg("请选择"),
  className,
  disabled,
}: {
  label: string;
  value: string;
  onValueChange: (value: string) => void;
  options: SelectOption[];
  placeholder?: string;
  className?: string;
  disabled?: boolean;
}) {
  const selected = options.find((option) => option.value === value);
  // Radix reserves the empty value for placeholders; business filters use it for "all".
  const encode = (raw: string) => `option:${raw}`;
  const groups = [...new Set(options.map((option) => option.group ?? ""))];
  return (
    <SelectRoot disabled={disabled} value={selected ? encode(value) : ""}
      onValueChange={next => onValueChange(next.slice(7))}>
      <SelectTrigger aria-label={label} className={cn("ui-select-trigger", className)}>
        <span className="ui-select-value">
          {selected?.leading}
          <SelectValue placeholder={placeholder}>{selected?.label}</SelectValue>
        </span>
      </SelectTrigger>
      <SelectContent className="ui-select-content" position="popper" align="start" sideOffset={6} collisionPadding={12}>
        {groups.map(group => (
          <SelectGroup key={group}>
            {group && <SelectLabel className="ui-select-group-label">{group}</SelectLabel>}
            {options.filter(option => (option.group ?? "") === group).map(option => (
              <SelectItem key={option.value} value={encode(option.value)} textValue={option.label} className="ui-select-item">
                {option.leading}{option.label}
              </SelectItem>
            ))}
          </SelectGroup>
        ))}
      </SelectContent>
    </SelectRoot>
  );
}
