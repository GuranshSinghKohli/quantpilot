"use client";

import { useEffect, useRef, useState } from "react";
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
  const strip = useRef<HTMLUListElement>(null);

  useEffect(() => {
    const list = strip.current;
    const item = list?.querySelector<HTMLElement>('[aria-current="location"]');
    if (!list || !item) return;
    const left = item.offsetLeft;
    if (left < list.scrollLeft) list.scrollLeft = left;
    else if (left + item.offsetWidth > list.scrollLeft + list.clientWidth) {
      list.scrollLeft = left + item.offsetWidth - list.clientWidth;
    }
  }, [active]);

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
      className="sticky top-14 z-10 border-b border-line bg-bg"
    >
      <ul ref={strip} className="relative flex gap-5 overflow-x-auto sm:gap-6">
        {LAB_SECTIONS.map((section) => (
          <li key={section.id}>
            <a
              href={`#${section.id}`}
              aria-current={active === section.id ? "location" : undefined}
              onClick={() => setActive(section.id)}
              className={cn(
                "relative inline-flex min-h-12 items-center whitespace-nowrap text-14 font-medium transition-colors duration-fast focus-visible:outline-offset-[-2px]",
                "after:absolute after:inset-x-0 after:bottom-0 after:h-0.5 after:bg-brand motion-safe:after:transition-transform",
                active === section.id ? "text-brand after:scale-x-100" : "text-muted after:scale-x-0 hover:text-fg"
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
