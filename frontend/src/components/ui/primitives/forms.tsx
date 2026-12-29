import { Input as MiraInput } from "../mira/input";
import { ChevronDown, Eye, EyeOff } from "lucide-react";
import { Popover } from "radix-ui";
import { Switch as MiraSwitch } from "../mira/switch";
import { Field as MiraField, FieldLabel } from "../mira/field";
import { cloneElement, createContext, useContext, useId, useState } from "react";
import type { ComponentProps, ReactElement, ReactNode } from "react";
import { msg } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { SearchInput as SearchField } from "./search-input";
import "./controls.css";

type InputProps = Omit<ComponentProps<"input">, "onChange"> & {
  onChange?: (value: string) => void;
  placeholder?: string;
  allowClear?: boolean;
};

function TextInput({ className, onChange, type = "text", ...props }: Omit<ComponentProps<typeof MiraInput>, "onChange"> & {
  onChange?: (value: string) => void;
}) {
  return <MiraInput {...props} type={type} className={cn("ui-input", className)}
    onChange={onChange ? (event) => onChange(event.currentTarget.value) : undefined} />;
}

function Password({ className, onChange, allowClear, ...props }: InputProps) {
  const [visible, setVisible] = useState(false);
  return <div className={cn("ui-input-inner-wrapper", className)}>
    <MiraInput {...props} className="ui-input" type={visible ? "text" : "password"}
      onChange={onChange ? (event) => onChange(event.currentTarget.value) : undefined} />
    <button type="button" disabled={props.disabled} aria-label={visible ? msg("隐藏密码") : msg("显示密码")} aria-pressed={visible}
      className="ui-input-action" onClick={() => setVisible((value) => !value)}>
      {visible ? <EyeOff size={16} /> : <Eye size={16} />}
    </button>
  </div>;
}

function SearchInput({ allowClear, value, onChange, className, ...props }: InputProps) {
  return <SearchField {...props} role="searchbox" className={cn("ui-input", className, !allowClear && "search-without-clear")}
    value={String(value ?? "")} onChange={(event) => onChange?.(event.currentTarget.value)} onClear={() => onChange?.("")} />;
}

export const Input = Object.assign(TextInput, { Password, Search: SearchInput });

export function Field({ label, children }: { label: string; children: ReactElement<{ id?: string }> }) {
  const fieldId = useId();
  const id = children.props.id ?? fieldId;
  return <MiraField className="ui-form-item">
    <FieldLabel className="ui-form-label-item" htmlFor={id}>{label}</FieldLabel>
    {cloneElement(children, { id })}
  </MiraField>;
}

export function Switch({ checked, onChange, className, ...props }: Omit<ComponentProps<typeof MiraSwitch>, "onChange" | "onCheckedChange"> & {
  onChange?: (checked: boolean) => void;
}) {
  return <MiraSwitch {...props} type="button" checked={checked} onCheckedChange={onChange} className={cn("ui-switch", className)} />;
}

type MultiSelectItems<Value extends string | number> = {
  label: string;
  value: Value[];
  onValueChange: (value: Value[]) => void;
  options: Array<{ value: Value; label: string }>;
};

export function MultiSelect<Value extends string | number>({ id, label, value, onValueChange, options, disabled, placeholder, children }:
  MultiSelectItems<Value> & { id?: string; disabled?: boolean; placeholder: string; children?: ReactNode }) {
  const preview = value.slice(0, 3).map(item => options.find(option => option.value === item)?.label ?? item);
  return <Popover.Root>
    <Popover.Trigger id={id} type="button" aria-label={label} disabled={disabled} className="ui-select-trigger w-full text-start">
      <span className="min-w-0 flex-1 truncate">
        {value.length ? preview.join("、") : placeholder}
        {value.length > 3 ? ` +${value.length - 3}` : ""}
      </span><ChevronDown size={16} aria-hidden="true" />
    </Popover.Trigger>
    <Popover.Portal>
      <Popover.Content className="ui-multi-select" align="start" sideOffset={4} collisionPadding={8} aria-label={label}>
        {children ?? <MultiSelectOptions label={label} value={value} options={options} onValueChange={onValueChange} />}
      </Popover.Content>
    </Popover.Portal>
  </Popover.Root>;
}

// Radix mounts this subtree only while the popover is open.
function MultiSelectOptions<Value extends string | number>({ label, value, options, onValueChange }: MultiSelectItems<Value>) {
  const [search, setSearch] = useState("");
  const chosen = new Set(value);
  const query = search.trim().toLocaleLowerCase();
  const visible = query ? options.filter(option => option.label.toLocaleLowerCase().includes(query)) : options;
  return <>
    <SearchField role="searchbox" aria-label={msg("搜索{0}", label)} placeholder={msg("搜索")} value={search}
      onChange={(event) => setSearch(event.currentTarget.value)} onClear={() => setSearch("")} />
    <div className="ui-multi-options">
      {visible.map((option) => <label key={option.value} className="ui-select-option">
        <input type="checkbox" checked={chosen.has(option.value)} onChange={(event) => {
          onValueChange(event.currentTarget.checked ? [...value, option.value] : value.filter((item) => item !== option.value));
        }} />
        {option.label}
      </label>)}
      {!visible.length ? <p className="p-2 text-sm text-muted-foreground">{msg("没有匹配的选项")}</p> : null}
    </div>
    {value.length ? <button type="button" className="ui-multi-clear" onClick={() => onValueChange([])}>{msg("清空选择")}</button> : null}
  </>;
}

type RadioValue = string | number;
const RadioContext = createContext<{ name: string; value: RadioValue; onChange: (value: RadioValue) => void; disabled?: boolean } | null>(null);

function RadioGroup<Value extends RadioValue>({ value, onChange, children, disabled, direction, type, "aria-label": label }:
  { value: Value; onChange: (value: Value) => void; children: ReactNode; disabled?: boolean; direction?: "vertical"; type?: "button"; "aria-label": string }) {
  const name = useId();
  return (
    <fieldset aria-label={label} className={cn("ui-radio-group", type === "button" && "ui-radio-buttons", direction === "vertical" && "flex-col")} disabled={disabled}>
      <RadioContext.Provider value={{ name, value, onChange: (next) => onChange(next as Value), disabled }}>{children}</RadioContext.Provider>
    </fieldset>
  );
}

function RadioOption({ value, disabled, children }: { value: RadioValue; disabled?: boolean; children: ReactNode }) {
  const group = useContext(RadioContext);
  if (!group) throw new Error("RadioOption requires a RadioGroup");
  return <label className="ui-radio">
    <input type="radio" name={group.name} value={value} checked={group.value === value}
      disabled={disabled || group.disabled} onChange={() => group.onChange(value)} />
    <span>{children}</span>
  </label>;
}

export const Radio = Object.assign(RadioOption, { Group: RadioGroup });
