"use client";

import { Moon, Sun } from "lucide-react";
import { useEffect, useState } from "react";
import { applyTheme, isTheme, readStoredTheme, storeTheme, systemTheme, type Theme } from "@/lib/theme";

/** Light/dark switch. Follows prefers-color-scheme until the user picks; the pick is saved when storage allows. */
export default function ThemeToggle() {
  const [theme, setTheme] = useState<Theme | null>(null);

  useEffect(() => {
    const current = document.documentElement.dataset.theme;
    setTheme(isTheme(current) ? current : systemTheme());
    if (readStoredTheme() || typeof window.matchMedia !== "function") return;
    const query = window.matchMedia("(prefers-color-scheme: dark)");
    const follow = (event: MediaQueryListEvent) => {
      if (readStoredTheme()) return;
      const next: Theme = event.matches ? "dark" : "light";
      applyTheme(next);
      setTheme(next);
    };
    query.addEventListener?.("change", follow);
    return () => query.removeEventListener?.("change", follow);
  }, []);

  const dark = theme === "dark";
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
        setTheme(next);
      }}
      className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-control text-muted transition-colors duration-fast hover:bg-raised hover:text-fg motion-safe:[&>svg]:transition-transform motion-safe:hover:[&>svg]:rotate-12"
    >
      {dark ? <Moon aria-hidden className="h-5 w-5" /> : <Sun aria-hidden className="h-5 w-5" />}
    </button>
  );
}
