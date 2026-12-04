import { useRef, type CSSProperties, type ReactNode } from "react";
import { Sheet, SheetClose, SheetContent, SheetTitle } from "../mira/sheet";
import { X } from "lucide-react";
import { msg } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { Button } from "../button";
import "./dialog.css";
import "./controls.css";

type DialogProps = {
  open: boolean;
  title: ReactNode;
  label?: string;
  id?: string;
  children: ReactNode;
  footer?: ReactNode;
  className?: string;
  style?: CSSProperties;
  width?: string | number;
  busy?: boolean;
  onClose: () => void;
  restoreFocus?: () => void;
};

export function Drawer({ open, title, label, id, children, footer, className, style, width, busy, onClose, restoreFocus, placement = "right" }:
  DialogProps & { placement?: "left" | "right" }) {
  const opener = useRef<HTMLElement | null>(null);
  const titleContent = label ? <><SheetTitle className="sr-only">{label}</SheetTitle>{title}</> :
    <SheetTitle className="ui-dialog-title">{title}</SheetTitle>;
  return <Sheet open={open} onOpenChange={(next) => { if (!next && !busy) onClose(); }}>
    <SheetContent side={placement} showCloseButton={false} overlayClassName="ui-dialog-overlay" id={id} aria-label={label ?? (typeof title === "string" ? title : undefined)}
      aria-modal="true" aria-describedby={undefined} aria-busy={busy || undefined}
      className={cn("ui-dialog-surface ui-drawer", className)}
      data-placement={placement} style={{ width, ...style }}
      onOpenAutoFocus={() => { opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null; }}
      onCloseAutoFocus={(event) => {
        event.preventDefault();
        if (restoreFocus) restoreFocus();
        else if (opener.current?.isConnected) opener.current.focus();
      }}
      onPointerDownOutside={(event) => { if (busy) event.preventDefault(); }}
      onEscapeKeyDown={(event) => { if (busy) event.preventDefault(); }}>
      <div className="ui-drawer-content">
        <header className="ui-dialog-header ui-drawer-header">
          {titleContent}
          <SheetClose asChild>
            <Button type="button" aria-label={msg("关闭")} variant="ghost" size="icon-sm" disabled={busy}>
              <X size={18} aria-hidden="true" />
            </Button>
          </SheetClose>
        </header>
        <div className="ui-dialog-body ui-drawer-body">{children}</div>
        {footer ? <div className="ui-dialog-footer">{footer}</div> : null}
      </div>
    </SheetContent>
  </Sheet>;
}
