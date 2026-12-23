import { Hash } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/** Section title with a hover/focus anchor link, an optional brief, and a right-hand slot for controls. */
export function SectionHeader({
  anchor,
  title,
  description,
  aside,
  className,
}: {
  anchor?: string;
  title: ReactNode;
  description?: ReactNode;
  aside?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-wrap items-start justify-between gap-x-6 gap-y-3", className)}>
      <div className="min-w-0 max-w-[68ch]">
        <h2 className="group flex items-center gap-2 text-20 font-semibold text-fg sm:text-28">
          {title}
          {anchor && (
            <a
              href={`#${anchor}`}
              aria-label={`Link to ${typeof title === "string" ? title : anchor}`}
              className="shrink-0 rounded-[6px] p-1 text-muted opacity-0 transition-opacity duration-fast hover:text-fg focus-visible:opacity-100 group-hover:opacity-100"
            >
              <Hash aria-hidden className="h-4 w-4" />
            </a>
          )}
        </h2>
        {description && <div className="mt-1.5 text-16 leading-relaxed text-muted">{description}</div>}
      </div>
      {aside && <div className="flex min-w-0 max-w-full flex-wrap items-center gap-3">{aside}</div>}
    </div>
  );
}
