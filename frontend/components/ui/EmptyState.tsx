import { CircleAlert, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

export function EmptyState({
  icon: Icon,
  title,
  description,
  children,
  tone = "neutral",
  className,
  actionsClassName,
  role,
}: {
  icon?: LucideIcon;
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
  tone?: "neutral" | "error";
  className?: string;
  actionsClassName?: string;
  role?: "status" | "alert";
}) {
  return (
    <div
      role={role}
      className={cn("rounded-card border border-dashed border-line-strong bg-surface/60 px-5 py-8 sm:px-8 sm:py-10", className)}
    >
      {Icon && (
        <span
          className={cn(
            "mb-4 inline-flex h-10 w-10 items-center justify-center rounded-control border border-line bg-raised",
            tone === "error" ? "text-negative" : "text-muted"
          )}
        >
          <Icon aria-hidden className="h-5 w-5" strokeWidth={1.75} />
        </span>
      )}
      <h2 className="text-20 font-semibold text-fg">{title}</h2>
      {description && <div className="mt-2 max-w-[60ch] text-16 leading-relaxed text-muted">{description}</div>}
      {children && <div className={cn("mt-5 space-y-4", actionsClassName)}>{children}</div>}
    </div>
  );
}

export function ErrorState({ title, description, children }: { title: ReactNode; description?: ReactNode; children?: ReactNode }) {
  return (
    <EmptyState icon={CircleAlert} tone="error" role="alert" title={title} description={description}>
      {children}
    </EmptyState>
  );
}
