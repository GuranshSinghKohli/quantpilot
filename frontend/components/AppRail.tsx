"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useLenis } from "lenis/react";
import { cn } from "@/lib/utils";
import type { ToolsTab } from "@/components/ToolsDock";

const DEPARTMENTS = [
  { id: "investigate", label: "Investigate", href: "/investigate" },
  { id: "dashboard", label: "Dashboard", href: "/dashboard" },
  { id: "lab", label: "Eval Lab", href: "/lab" },
  { id: "history", label: "Reports", tab: "history" as ToolsTab },
] as const;

export default function AppRail({
  onTool,
}: {
  onTool?: (tab: ToolsTab) => void;
}) {
  const pathname = usePathname();
  const lenis = useLenis();
  const onDesk = pathname === "/investigate";

  return (
    <nav
      aria-label="Departments"
      className="z-30 border-b border-hud bg-letterbox"
    >
      <ul className="flex items-stretch overflow-x-auto px-2 sm:px-3">
        {DEPARTMENTS.map((item, i) => {
          const active =
            item.id === "investigate"
              ? onDesk
              : item.id === "dashboard"
                ? pathname === "/dashboard" ||
                  pathname.startsWith("/investigations/") ||
                  pathname.startsWith("/companies/")
                : item.id === "lab"
                  ? pathname === "/lab"
                  : false;
          const className = cn(
            "inline-flex min-h-11 items-center whitespace-nowrap px-3 py-2.5 text-14 font-medium",
            "hover:bg-caution/10 hover:text-caution hover:shadow-neon",
            active ? "text-caution" : "text-readout",
            i > 0 && "border-l border-hud"
          );

          if (item.id === "dashboard" || item.id === "lab" || (item.id === "investigate" && !onDesk)) {
            return (
              <li key={item.id} className="flex">
                <Link href={item.href} className={className} aria-current={active ? "page" : undefined}>
                  {item.label}
                </Link>
              </li>
            );
          }

          if (item.id === "investigate") {
            return (
              <li key={item.id} className="flex">
                <button
                  type="button"
                  aria-current="page"
                  className={className}
                  onClick={() => {
                    if (lenis) lenis.scrollTo("#move-under-investigation", { offset: -24 });
                    else document.getElementById("move-under-investigation")?.scrollIntoView();
                  }}
                >
                  {item.label}
                </button>
              </li>
            );
          }

          return (
            <li key={item.id} className="flex">
              {onDesk && onTool ? (
                <button
                  type="button"
                  className={className}
                  onClick={() => onTool(item.tab)}
                >
                  {item.label}
                </button>
              ) : (
                <Link
                  href={`/investigate?tool=${item.tab}`}
                  className={className}
                >
                  {item.label}
                </Link>
              )}
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
