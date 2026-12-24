"use client";

import { useSyncExternalStore } from "react";

const query = "(prefers-reduced-motion: reduce)";

function subscribe(notify: () => void) {
  const media = window.matchMedia(query);
  media.addEventListener("change", notify);
  return () => media.removeEventListener("change", notify);
}

export function usePrefersReducedMotion() {
  // Never start a mount animation before the browser preference is known.
  return useSyncExternalStore(subscribe, () => window.matchMedia(query).matches, () => true);
}
