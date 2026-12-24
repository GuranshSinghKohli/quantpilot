"use client";

import { Moon, Sun } from "lucide-react";
import { useSyncExternalStore } from "react";
import { applyTheme, isTheme, readStoredTheme, storeTheme, systemTheme, type Theme } from "@/lib/theme";

function currentTheme(): Theme {
  const current = document.documentElement.dataset.theme;
  return isTheme(current) ? current : systemTheme();
}

function subscribe(notify: () => void) {
  const query = window.matchMedia?.("(prefers-color-scheme: dark)");
  const follow = (event: MediaQueryListEvent) => {
    if (readStoredTheme()) return;
    applyTheme(event.matches ? "dark" : "light");
    notify();
  };
  query?.addEventListener?.("change", follow);
  window.addEventListener("qp-theme-change", notify);
  return () => {
    query?.removeEventListener?.("change", follow);
    window.removeEventListener("qp-theme-change", notify);
  };
}

/** Light/dark switch. Follows prefers-color-scheme until the user picks; the pick is saved when storage allows. */
export default function ThemeToggle() {
  // The inline head script sets the DOM theme before hydration.
  const dark = useSyncExternalStore(subscribe, currentTheme, () => "light") === "dark";
  return (
    <button
      type="button"
      data-testid="theme-toggle"
      aria-pressed={dark}
      aria-label="Dark theme"
      title={dark ? "Switch to light theme" : "Switch to dark theme"}
      onClick={() => {
        const next: Theme = dark ? "light" : "dark";
        applyTheme(next);
        storeTheme(next);
        window.dispatchEvent(new window.Event("qp-theme-change"));
      }}
      className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-control text-muted transition-colors duration-fast hover:bg-raised hover:text-fg motion-safe:[&>svg]:transition-transform motion-safe:hover:[&>svg]:rotate-12"
    >
      <Moon aria-hidden className="hidden h-5 w-5 [[data-theme=dark]_&]:block" />
      <Sun aria-hidden className="h-5 w-5 [[data-theme=dark]_&]:hidden" />
    </button>
  );
}
