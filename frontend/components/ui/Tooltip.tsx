"use client";

import {
  cloneElement,
  isValidElement,
  useEffect,
  useId,
  useState,
  type KeyboardEvent,
  type ReactElement,
  type ReactNode,
} from "react";
import { cn } from "@/lib/utils";

const SIDE = {
  top: "bottom-full mb-2",
  bottom: "top-full mt-2",
};

const ALIGN = {
  start: "left-0",
  center: "left-1/2 -translate-x-1/2",
  end: "right-0",
};

/**
 * Hover or keyboard focus shows the tip; Escape or blur hides it. The trigger
 * child gets aria-describedby, so screen readers read the same content.
 */
export function Tooltip({
  content,
  children,
  side = "top",
  align = "center",
  className,
  wrapperClassName,
  as: Tag = "span",
}: {
  as?: "span" | "div";
  content: ReactNode;
  children: ReactElement;
  side?: keyof typeof SIDE;
  align?: keyof typeof ALIGN;
  className?: string;
  wrapperClassName?: string;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const tip = document.getElementById(id);
    if (!tip) return;
    // Preserve the requested alignment unless it would clip a wrapped row's tooltip.
    function fit(node: HTMLElement) {
      node.style.translate = "";
      const { left, right } = node.getBoundingClientRect();
      const edge = document.documentElement.clientWidth - 8;
      const shift = left < 8 ? 8 - left : Math.min(0, edge - right);
      if (shift) node.style.translate = `${shift}px`;
    }
    const reposition = () => fit(tip);
    reposition();
    window.addEventListener("resize", reposition);
    return () => window.removeEventListener("resize", reposition);
  }, [id, open]);
  const trigger = isValidElement(children)
    ? cloneElement(children as ReactElement<Record<string, unknown>>, { "aria-describedby": id })
    : children;

  return (
    <Tag
      className={cn("relative", Tag === "span" ? "inline-flex" : "block", wrapperClassName)}
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
      onFocus={() => setOpen(true)}
      onBlur={() => setOpen(false)}
      onKeyDown={(event: KeyboardEvent) => {
        if (event.key === "Escape") setOpen(false);
      }}
    >
      {trigger}
      <Tag
        id={id}
        role="tooltip"
        hidden={!open}
        className={cn(
          "pointer-events-none absolute z-40 w-max max-w-[min(18rem,calc(100vw-1rem))] rounded-control border border-line-strong bg-raised px-3 py-2",
          "text-left text-14 leading-relaxed text-fg shadow-pop",
          SIDE[side],
          ALIGN[align],
          className
        )}
      >
        {content}
      </Tag>
    </Tag>
  );
}
