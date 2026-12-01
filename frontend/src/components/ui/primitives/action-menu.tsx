import { type ComponentProps, type ReactElement, type ReactNode } from "react";
import { DropdownMenu } from "radix-ui";
import { cn } from "@/lib/utils";
import "./controls.css";

export function ActionMenu({ label, trigger, children, ...props }: {
  label: string;
  trigger: ReactElement;
  children: ReactNode;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}) {
  return (
    <DropdownMenu.Root {...props}>
      <DropdownMenu.Trigger asChild>{trigger}</DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content className="ui-menu-content" align="end" sideOffset={4} collisionPadding={8} aria-label={label}>
          {children}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

export function ActionMenuItem({ className, destructive, ...props }: ComponentProps<typeof DropdownMenu.Item> & { destructive?: boolean }) {
  return <DropdownMenu.Item {...props} className={cn("ui-menu-item", destructive && "ui-menu-item-destructive", className)} />;
}
