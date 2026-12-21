import type { HTMLAttributes, ReactNode } from "react";
import { cn } from "@/lib/utils";

type CardProps = HTMLAttributes<HTMLElement> & {
  as?: "div" | "section" | "article" | "aside";
  padded?: boolean;
  children: ReactNode;
};

/** Surface panel: 1px hairline, 12px radius, near-flat shadow. Cards never nest. */
export function Card({ as: Tag = "div", padded = true, className, children, ...rest }: CardProps) {
  return (
    <Tag
      className={cn(
        "rounded-card border border-line bg-surface shadow-subtle",
        padded && "p-5 sm:p-6",
        className
      )}
      {...rest}
    >
      {children}
    </Tag>
  );
}
