"use client";

import { useEffect, useState } from "react";
import { cn } from "@/lib/utils";

export const LAB_SECTIONS = [
  { id: "results", label: "Results" },
  { id: "forest", label: "Forest plot" },
  { id: "daily", label: "Daily" },
  { id: "outcomes", label: "Outcomes" },
  { id: "audit", label: "Audit" },
  { id: "method", label: "Method" },
  { id: "caveats", label: "Caveats" },
] as const;

export default function SectionNav() {
  const [active, setActive] = useState<string>(LAB_SECTIONS[0].id);

  useEffect(() => {
    if (typeof IntersectionObserver === "undefined") return;
    const visible = new Map<string, boolean>();
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) visible.set(entry.target.id, entry.isIntersecting);
        const first = LAB_SECTIONS.find((section) => visible.get(section.id));
        if (first) setActive(first.id);
      },
      { rootMargin: "-128px 0px -55% 0px" }
    );
    for (const section of LAB_SECTIONS) {
      const node = document.getElementById(section.id);
      if (node) observer.observe(node);
    }
    return () => observer.disconnect();
  }, []);

  return (
    <nav
      aria-label="On this page"
      className="sticky top-14 z-10 -mx-4 border-b border-line bg-bg/90 px-4 backdrop-blur sm:-mx-6 sm:px-6 lg:-mx-8 lg:px-8"
    >
      <ul className="flex gap-1 overflow-x-auto py-2">
        {LAB_SECTIONS.map((section) => (
          <li key={section.id}>
            <a
              href={`#${section.id}`}
              aria-current={active === section.id ? "location" : undefined}
              onClick={() => setActive(section.id)}
              className={cn(
                "inline-flex min-h-8 items-center whitespace-nowrap rounded-[8px] px-3 text-14 transition-colors duration-fast ease-out-expo",
                active === section.id ? "bg-raised font-medium text-fg ring-1 ring-inset ring-white/10" : "text-muted hover:text-fg"
              )}
            >
              {section.label}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
