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
      className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-control border border-line text-muted transition-colors duration-fast hover:bg-raised hover:text-fg"
    >
      {dark ? <Moon aria-hidden className="h-4 w-4" /> : <Sun aria-hidden className="h-4 w-4" />}
    </button>
  );
}
