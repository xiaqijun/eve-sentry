import { useLayoutEffect, useRef, type ComponentProps, type RefObject } from "react";
import { X } from "lucide-react";
import { Button, Drawer } from "./ui";
import { useDesktopWindow } from "../features/shell/WindowToolbar";

type InspectorProps = Pick<ComponentProps<typeof Drawer>, "title" | "label" | "className" | "children" | "onClose"> & {
  recordId?: string;
  trigger: RefObject<HTMLButtonElement | null>;
};

export function RecordInspector({ recordId, trigger, title, label, className, children, onClose }: InspectorProps) {
  const desktop = useDesktopWindow();
  const panel = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    if (desktop && recordId) panel.current?.focus({ preventScroll: true });
  }, [desktop, recordId]);

  const restoreFocus = () => {
    const target = trigger.current?.isConnected ? trigger.current : document.getElementById("management-content");
    target?.focus({ preventScroll: true });
  };
  if (!desktop) return <Drawer open={Boolean(recordId)} label={label} title={title} className={className}
    width="min(480px, 100vw)" onClose={onClose} restoreFocus={restoreFocus}>{children}</Drawer>;
  if (!recordId) return null;
  const close = () => { onClose(); restoreFocus(); };
  return <aside aria-label={label ?? (typeof title === "string" ? title : "详情")} tabIndex={-1} ref={panel}
    className={`record-inspector ${className ?? ""}`}
    onKeyDown={event => {
      if (event.key === "Escape" && !event.defaultPrevented && event.currentTarget.contains(event.target as Node)) {
        event.stopPropagation();
        close();
      }
    }}>
    <header className="inspector-heading">
      {typeof title === "string" ? <h2>{title}</h2> : title}
      <Button variant="ghost" size="icon-sm" aria-label="关闭详情" icon={<X size={16}/>} onClick={close} />
    </header>
    <div className="inspector-body">{children}</div>
  </aside>;
}
