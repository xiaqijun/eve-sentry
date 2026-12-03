import { useId, type FormEventHandler, type ReactNode, type RefObject } from "react";
import { msg } from "@/lib/i18n";
import { Button as DarwinButton } from "@pikoloo/darwin-ui/button";
import { Modal } from "./dialog";
import { Button } from "../button";

// Short business forms share the existing Modal and keep actions outside scrolling content.
export function FormDialog({
  title,
  formLabel = title,
  close,
  busy = false,
  disabled = false,
  submitLabel = msg("保存"),
  destructive = false,
  size = "compact",
  layout,
  className,
  children,
  extraActions,
  onSubmit,
  showSubmit = true,
  returnFocusRef,
}: {
  title: string;
  formLabel?: string;
  close: () => void;
  busy?: boolean;
  disabled?: boolean;
  submitLabel?: string;
  destructive?: boolean;
  size?: "compact" | "form";
  layout?: "darwin";
  className?: string;
  children: ReactNode;
  extraActions?: ReactNode;
  onSubmit: FormEventHandler<HTMLFormElement>;
  showSubmit?: boolean;
  returnFocusRef?: RefObject<HTMLElement | null>;
}) {
  const id = useId();
  const darwin = layout === "darwin";
  const ActionButton = darwin ? DarwinButton : Button;
  return (
    <Modal
      title={title}
      close={close}
      busy={busy}
      size={size}
      layout={layout}
      returnFocusRef={returnFocusRef}
      footer={
        <>
          {extraActions}
          <ActionButton
            type="button"
            variant={darwin ? "secondary" : "outline"}
            data-dialog-action={darwin ? "secondary" : undefined}
            disabled={busy}
            autoFocus={destructive}
            onClick={close}
          >
            {msg("取消")}
          </ActionButton>
          {showSubmit && (
            <ActionButton
              type="submit"
              form={id}
              variant={destructive ? "destructive" : "default"}
              data-dialog-action={darwin ? (destructive ? "destructive" : "primary") : undefined}
              disabled={busy || disabled}
              aria-busy={busy}
            >
              {busy ? msg("正在提交") : submitLabel}
            </ActionButton>
          )}
        </>
      }
    >
      <form
        id={id}
        className={className}
        aria-label={formLabel}
        onSubmit={(e) => {
          e.preventDefault();
          if (!busy && !disabled) onSubmit(e);
        }}
      >
        {children}
      </form>
    </Modal>
  );
}
