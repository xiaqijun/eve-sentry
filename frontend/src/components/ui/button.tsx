import { cva, type VariantProps } from "class-variance-authority";
import { LoaderCircle } from "lucide-react";
import { Slot } from "radix-ui";
import type { ComponentProps, ReactNode } from "react";
import { cn } from "@/lib/utils";

const buttonVariants = cva(
  "button-motion inline-flex shrink-0 items-center justify-center gap-2 rounded-lg text-sm font-medium text-center outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
  {
    variants: {
      variant: {
        default: "bg-primary text-primary-foreground hover:bg-primary-hover",
        destructive:
          "bg-destructive text-white hover:bg-destructive/90 focus-visible:ring-destructive/20 dark:bg-destructive/60 dark:focus-visible:ring-destructive/40",
        outline:
          "border bg-background shadow-xs hover:bg-accent hover:text-accent-foreground dark:border-input dark:bg-input/30 dark:hover:bg-input/50",
        secondary:
          "bg-secondary text-secondary-foreground hover:bg-secondary/80",
        ghost:
          "hover:bg-accent hover:text-accent-foreground dark:hover:bg-accent/50",
        link: "text-primary underline-offset-4 hover:underline",
      },
      size: {
        default:
          "min-h-11 h-auto max-w-full whitespace-normal break-words px-4 py-2 has-[>svg]:px-3",
        xs: "h-6 gap-1 rounded-md px-2 text-xs has-[>svg]:px-1.5 [&_svg:not([class*='size-'])]:size-3",
        sm: "h-8 gap-1.5 rounded-md px-3 has-[>svg]:px-2.5",
        lg: "h-10 rounded-md px-6 has-[>svg]:px-4",
        icon: "size-11",
        "icon-xs": "size-6 rounded-md [&_svg:not([class*='size-'])]:size-3",
        "icon-sm": "size-8",
        "icon-lg": "size-10",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  },
);

type ButtonProps = ComponentProps<"button"> & VariantProps<typeof buttonVariants> & {
  asChild?: boolean;
  icon?: ReactNode;
  loading?: boolean;
  long?: boolean;
  shape?: "circle" | "square";
  status?: "danger";
};

const consoleVariants: Partial<Record<NonNullable<ButtonProps["variant"]>, string>> = {
  default: "ui-btn-primary",
  secondary: "ui-btn-outline",
  outline: "ui-btn-outline",
  ghost: "ui-btn-text",
};

export function Button({
  asChild = false, icon, loading, long, shape, status,
  variant = "secondary", size = "default", type = "button", className, children, disabled, ...props
}: ButtonProps) {
  const variantClass = variant && consoleVariants[variant];
  const classes = cn("ui-btn", variantClass, long && "w-full", shape === "circle" && "rounded-full",
    status === "danger" && "ui-btn-status-danger text-red-700 dark:text-red-300",
    disabled && "ui-btn-disabled", loading && "ui-btn-loading", className);
  const actualSize = icon && !children
    ? size === "xs" ? "icon-xs" : size === "sm" ? "icon-sm" : size === "default" ? "icon" : size
    : size;
  const inactive = Boolean(disabled || loading);
  const sharedProps = {
    ...props,
    "data-slot": "button",
    "data-variant": variant,
    "data-size": actualSize,
    "aria-busy": loading || undefined,
    className: cn(buttonVariants({ variant, size: actualSize }), classes),
  };

  if (asChild) {
    return <Slot.Root {...sharedProps} aria-disabled={inactive || undefined}
      tabIndex={inactive ? -1 : props.tabIndex}
      onClickCapture={inactive ? (event) => { event.preventDefault(); event.stopPropagation(); } : props.onClickCapture}>
      {children}
    </Slot.Root>;
  }
  return <button {...sharedProps} type={type} disabled={inactive}>
    {loading ? <LoaderCircle aria-hidden="true" className="ui-btn-icon animate-spin" size={16} /> :
      icon ? <span className="ui-btn-icon" aria-hidden="true">{icon}</span> : null}
    {children}
  </button>;
}
