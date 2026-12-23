"use client";

import gsap from "gsap";
import { useEffect, useRef, type ReactNode } from "react";
import { usePrefersReducedMotion } from "@/components/motion/usePrefersReducedMotion";

export default function PageEnter({ children }: { children: ReactNode }) {
  const root = useRef<HTMLDivElement>(null);
  const reduced = usePrefersReducedMotion();

  useEffect(() => {
    const node = root.current;
    if (!node || reduced) return;
    const items = node.querySelectorAll("[data-enter]");
    if (items.length === 0) return;
    const entrance = gsap.fromTo(
      items,
      { y: 12 },
      {
        y: 0,
        duration: 0.4,
        stagger: { amount: 0.2 },
        ease: "expo.out",
        overwrite: true,
      }
    );
    return () => { entrance.revert(); };
  }, [reduced]);

  return <div ref={root}>{children}</div>;
}
