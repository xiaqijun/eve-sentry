import { msg } from "@/lib/i18n";
import { Button as DarwinButton } from "@pikoloo/darwin-ui/button";
import { DialogBody, DialogFooter, DialogHeader } from "@pikoloo/darwin-ui/dialog";
import { useState, type ReactNode, type RefObject } from "react";
import { AlertDialog, Dialog } from "radix-ui";
import { X } from "lucide-react";
import { Button } from "../button";
import { cn } from "@/lib/utils";
import "./dialog.css";

function useReturnFocus(returnFocusRef?: RefObject<HTMLElement | null>) {
  const [opener] = useState(() => document.activeElement);
  return (event: Event) => {
    const target = returnFocusRef?.current ?? opener;
    if (target instanceof HTMLElement && target !== document.body && target.isConnected) {
      event.preventDefault();
      target.focus();
    }
  };
}

export function Modal({
  title,
  close,
  children,
  footer,
  busy = false,
  className,
  size = "form",
  layout,
  onEscapeKeyDown,
  returnFocusRef,
}: {
  title: string;
  close: () => void;
  children: ReactNode;
  footer?: ReactNode;
  busy?: boolean;
  className?: string;
  size?: "compact" | "form";
  layout?: "darwin";
  onEscapeKeyDown?: (event: KeyboardEvent) => void;
  returnFocusRef?: RefObject<HTMLElement | null>;
}) {
  const restoreFocus = useReturnFocus(returnFocusRef);
  const darwin = layout === "darwin";
  const Header = darwin ? DialogHeader : "header";
  const Body = darwin ? DialogBody : "div";
  const Footer = darwin ? DialogFooter : "footer";
  const CloseButton = darwin ? DarwinButton : Button;
  return (
    <Dialog.Root
      open
      onOpenChange={(open) => {
        if (!open && !busy) close();
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="ui-dialog-overlay" />
        <Dialog.Content
          className={cn("ui-dialog-surface ui-modal", className)}
          data-size={size}
          data-layout={layout}
          aria-describedby={undefined}
          aria-busy={busy}
          onCloseAutoFocus={restoreFocus}
          onEscapeKeyDown={(e) => {
            if (busy) e.preventDefault();
            else onEscapeKeyDown?.(e);
          }}
          onPointerDownOutside={(e) => {
            if (busy) e.preventDefault();
          }}
        >
          <Header className="ui-modal-header">
            <Dialog.Title>{title}</Dialog.Title>
            <CloseButton type="button" variant={darwin ? "ghost" : "outline"} size="icon" aria-label={msg("关闭")} onClick={close} disabled={busy}>
              <X size={18} aria-hidden="true" />
            </CloseButton>
          </Header>
          <Body className="ui-modal-body">{children}</Body>
          {footer && <Footer className="ui-modal-footer">{footer}</Footer>}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

export function ConfirmDialog({
  title,
  description,
  busy = false,
  error,
  onConfirm,
  onClose,
  confirmLabel = msg("确认"),
  returnFocusRef,
}: {
  title: string;
  description: ReactNode;
  busy?: boolean;
  error?: string;
  onConfirm: () => void;
  onClose: () => void;
  confirmLabel?: string;
  returnFocusRef?: RefObject<HTMLElement | null>;
}) {
  const restoreFocus = useReturnFocus(returnFocusRef);
  return (
    <AlertDialog.Root
      open
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      <AlertDialog.Portal>
        <AlertDialog.Overlay className="ui-dialog-overlay" />
        <AlertDialog.Content
          className="ui-dialog-surface ui-confirm"
          onCloseAutoFocus={restoreFocus}
          aria-busy={busy}
          onEscapeKeyDown={(e) => {
            if (busy) e.preventDefault();
          }}
        >
          <AlertDialog.Title>{title}</AlertDialog.Title>
          <AlertDialog.Description className="ui-dialog-description">
            {description}
          </AlertDialog.Description>
          {error && (
            <p role="alert" className="ui-dialog-error">
              {error}
            </p>
          )}
          <div className="ui-dialog-actions">
            <AlertDialog.Cancel asChild>
              <Button variant="outline" disabled={busy}>
                {msg("取消")}
              </Button>
            </AlertDialog.Cancel>
            <Button
              variant="destructive"
              disabled={busy}
              aria-busy={busy}
              onClick={onConfirm}
            >
              {busy ? msg("正在处理") : confirmLabel}
            </Button>
          </div>
        </AlertDialog.Content>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}
