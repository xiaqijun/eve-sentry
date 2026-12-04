import { type ComponentProps, type ReactElement, type ReactNode } from "react";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "../mira/dropdown-menu";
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
    <DropdownMenu {...props}>
      <DropdownMenuTrigger asChild>{trigger}</DropdownMenuTrigger>
      <DropdownMenuContent className="ui-menu-content w-max" align="end" collisionPadding={8} aria-label={label}>
        {children}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function ActionMenuItem({ className, destructive, ...props }: ComponentProps<typeof DropdownMenuItem> & { destructive?: boolean }) {
  return <DropdownMenuItem variant={destructive ? "destructive" : "default"} {...props} className={cn("ui-menu-item", destructive && "ui-menu-item-destructive", className)} />;
}
