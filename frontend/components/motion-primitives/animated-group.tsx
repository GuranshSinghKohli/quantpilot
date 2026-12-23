"use client";

import gsap from "gsap";
import React, { useEffect, useRef, type ReactNode } from "react";
import { usePrefersReducedMotion } from "@/components/motion/usePrefersReducedMotion";

export type PresetType =
  | "fade"
  | "slide"
  | "scale"
  | "blur"
  | "blur-slide"
  | "zoom"
  | "flip"
  | "bounce"
  | "rotate"
  | "swing";

export type AnimatedGroupProps = {
  children: ReactNode;
  className?: string;
  variants?: unknown;
  preset?: PresetType;
  as?: React.ElementType;
  asChild?: React.ElementType;
};

export function AnimatedGroup({
  children,
  className,
  as: Tag = "div",
}: AnimatedGroupProps) {
  const root = useRef<HTMLElement | null>(null);
  const reduced = usePrefersReducedMotion();

  useEffect(() => {
    const node = root.current;
    if (!node || reduced) return;
    const items = Array.from(node.children);
    const entrance = gsap.fromTo(
      items,
      { y: 10 },
      {
        y: 0,
        duration: 0.3,
        stagger: { amount: 0.2 },
        ease: "expo.out",
        overwrite: true,
      }
    );
    return () => { entrance.revert(); };
  }, [children, reduced]);

  return (
    <Tag ref={root} className={className}>
      {children}
    </Tag>
  );
}
