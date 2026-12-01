import { type ComponentProps } from "react";
import { Tabs as Primitive } from "radix-ui";
import { cn } from "@/lib/utils";
import "./controls.css";

function List({ className, ...props }: ComponentProps<typeof Primitive.List>) {
  return <Primitive.List {...props} className={cn("ui-tabs-list", className)} />;
}

function Trigger({ className, ...props }: ComponentProps<typeof Primitive.Trigger>) {
  return <Primitive.Trigger {...props} className={cn("ui-tabs-tab", className)} />;
}

export const Tabs = { Root: Primitive.Root, List, Trigger, Content: Primitive.Content };
