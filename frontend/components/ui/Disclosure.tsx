import { ChevronDown } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/** Collapsed-by-default card built on <details>, so the content stays in the page for find-in-page and tests. */
export function Disclosure({
  title,
  hint,
  children,
  className,
  ...rest
}: {
  title: ReactNode;
  hint?: ReactNode;
  children: ReactNode;
  className?: string;
} & Record<`data-${string}`, string>) {
  return (
    <details className={cn("group rounded-card border border-line bg-surface shadow-subtle", className)} {...rest}>
      <summary className="flex min-h-16 cursor-pointer list-none items-center justify-between gap-4 rounded-card px-5 py-3 transition-colors duration-fast hover:bg-raised sm:px-6 [&::-webkit-details-marker]:hidden">
        <span className="min-w-0">
          <span className="block text-16 font-medium text-fg">{title}</span>
          {hint && <span className="mt-0.5 block text-14 text-muted">{hint}</span>}
        </span>
        <span className="flex shrink-0 items-center gap-1.5 text-14 font-medium text-brand">
          <span className="group-open:hidden">Show</span>
          <span className="hidden group-open:inline">Hide</span>
          <ChevronDown aria-hidden className="h-4 w-4 transition-transform duration-base group-open:rotate-180" />
        </span>
      </summary>
      <div className="border-t border-line p-5 sm:p-6">{children}</div>
    </details>
  );
}
