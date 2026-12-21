import { CircleAlert, CircleCheck, Info, TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

type CalloutTone = "info" | "warn" | "error" | "success";

const TONE: Record<CalloutTone, { box: string; icon: string; Icon: typeof Info }> = {
  info: { box: "border-line bg-raised", icon: "text-muted", Icon: Info },
  warn: { box: "border-warn/30 bg-warn/[0.06]", icon: "text-warn", Icon: TriangleAlert },
  error: { box: "border-negative/30 bg-negative/[0.06]", icon: "text-negative", Icon: CircleAlert },
  success: { box: "border-positive/30 bg-positive/[0.06]", icon: "text-positive", Icon: CircleCheck },
};

export function Callout({
  tone = "info",
  title,
  role,
  className,
  children,
}: {
  tone?: CalloutTone;
  title?: ReactNode;
  role?: "alert" | "status";
  className?: string;
  children?: ReactNode;
}) {
  const { box, icon, Icon } = TONE[tone];
  return (
    <div role={role} className={cn("flex gap-3 rounded-control border px-4 py-3 text-14", box, className)}>
      <Icon aria-hidden className={cn("mt-0.5 h-4 w-4 shrink-0", icon)} strokeWidth={2} />
      <div className="min-w-0 space-y-1 leading-relaxed">
        {title && <p className="font-medium text-fg">{title}</p>}
        {children && <div className="text-fg">{children}</div>}
      </div>
    </div>
  );
}
