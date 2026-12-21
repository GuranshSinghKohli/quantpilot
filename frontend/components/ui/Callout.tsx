import { CircleAlert, CircleCheck, Info, TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

type CalloutTone = "info" | "warn" | "error" | "success";

const TONE: Record<CalloutTone, { box: string; icon: string; Icon: typeof Info }> = {
  info: { box: "border-info/30 bg-info/[0.07]", icon: "text-info", Icon: Info },
  warn: { box: "border-warn/30 bg-warn/[0.07]", icon: "text-warn", Icon: TriangleAlert },
  error: { box: "border-danger/30 bg-danger/[0.07]", icon: "text-danger", Icon: CircleAlert },
  success: { box: "border-success/30 bg-success/[0.07]", icon: "text-success", Icon: CircleCheck },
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
        {children && <div className="text-fg/85">{children}</div>}
      </div>
    </div>
  );
}
