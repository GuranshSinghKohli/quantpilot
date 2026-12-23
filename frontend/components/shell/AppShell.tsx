"use client";

import { FlaskConical, LayoutGrid, Telescope, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import { GithubMark } from "@/components/ui/GithubMark";
import ThemeToggle from "./ThemeToggle";
import { REPO_URL } from "@/lib/stack";
import { cn } from "@/lib/utils";

interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
}

export const NAV: NavItem[] = [
  { href: "/", label: "Overview", icon: LayoutGrid },
  { href: "/research", label: "Research", icon: Telescope },
  { href: "/lab", label: "Eval Lab", icon: FlaskConical },
];

function isActive(pathname: string | null, href: string) {
  if (!pathname) return false;
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

function Wordmark({ className }: { className?: string }) {
  return (
    <Link
      href="/"
      className={cn("inline-flex shrink-0 items-center gap-2 rounded-[6px] text-16 font-semibold tracking-[-0.02em] text-fg md:text-20", className)}
    >
      <svg aria-hidden viewBox="0 0 28 28" className="hidden h-7 w-7 text-brand sm:block" fill="none" stroke="currentColor" strokeWidth="2.5">
        <circle cx="13" cy="13" r="10" />
        <path d="m13 13 12 12M5 19l8-6 9-6" />
        <circle cx="13" cy="13" r="3" fill="currentColor" />
      </svg>
      QuantPilot
    </Link>
  );
}

function SideNav() {
  const pathname = usePathname();
  return (
    <>
      <div className="hidden border-r border-line bg-surface md:block">
        <nav aria-label="Primary" className="sticky top-0 flex h-screen flex-col">
          <div className="flex h-14 items-center border-b border-line px-5">
            <Wordmark />
          </div>
          <ul className="mt-6 space-y-1 px-3">
            {NAV.map(({ href, label, icon: Icon }) => {
              const active = isActive(pathname, href);
              return (
                <li key={href}>
                  <Link
                    href={href}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "flex min-h-11 items-center gap-3 rounded-control px-3 text-15 transition-colors duration-fast ease-out-expo",
                      active
                        ? "bg-brand/[0.08] font-semibold text-fg [&>svg]:text-brand"
                        : "text-muted hover:bg-raised hover:text-fg"
                    )}
                  >
                    <Icon aria-hidden className="h-[18px] w-[18px]" strokeWidth={1.75} />
                    {label}
                  </Link>
                </li>
              );
            })}
          </ul>
          <div className="mt-auto border-t border-line px-3 py-3">
            <a
              href={REPO_URL}
              target="_blank"
              rel="noreferrer"
              className="flex min-h-10 items-center gap-3 rounded-control px-3 text-14 text-muted transition-colors duration-fast hover:bg-raised hover:text-fg"
            >
              <GithubMark className="h-4 w-4" />
              Source on GitHub
            </a>
          </div>
        </nav>
      </div>

      <nav
        aria-label="Primary"
        className="fixed inset-x-0 bottom-0 z-30 border-t border-line bg-bg/95 pb-[env(safe-area-inset-bottom)] backdrop-blur md:hidden"
      >
        <ul className="grid grid-cols-3">
          {NAV.map(({ href, label, icon: Icon }) => {
            const active = isActive(pathname, href);
            return (
              <li key={href}>
                <Link
                  href={href}
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "flex min-h-14 flex-col items-center justify-center gap-1 text-14 transition-colors duration-fast",
                    active ? "font-semibold text-brand" : "text-muted hover:text-fg"
                  )}
                >
                  <Icon aria-hidden className="h-5 w-5" strokeWidth={active ? 2 : 1.75} />
                  {label}
                </Link>
              </li>
            );
          })}
        </ul>
      </nav>
    </>
  );
}

export type SourceState = "static" | "live" | "checking" | "offline";

/** Where the page's data comes from. Green only when a live API answered. */
export function SourceChip({ state, label }: { state: SourceState; label: string }) {
  return (
    <span
      data-testid="source-chip"
      data-state={state}
      title={label}
      className="inline-flex min-w-0 items-center gap-1.5 text-14 text-fg sm:gap-2 sm:rounded-pill sm:border sm:border-line sm:bg-surface sm:px-3 sm:py-1"
    >
      <span
        aria-hidden
        className={cn(
          "inline-block h-2 w-2 shrink-0 rounded-pill",
          state === "live" ? "bg-positive" : "bg-muted",
          state === "checking" && "animate-pulse"
        )}
      />
      <span className="hidden sm:inline">{label}</span>
      <span className="sm:hidden">{state === "static" ? "Snapshot" : state === "live" ? "Live API" : state === "checking" ? "Checking" : "Offline"}</span>
    </span>
  );
}

export default function AppShell({
  title,
  source,
  children,
}: {
  title: string;
  source?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="bench min-h-screen md:grid md:grid-cols-[12rem_minmax(0,1fr)] lg:grid-cols-[13rem_minmax(0,1fr)]">
      <a
        href="#main"
        className="sr-only z-50 rounded-control bg-brand px-4 py-2 text-14 font-medium text-brand-ink focus:not-sr-only focus:fixed focus:left-4 focus:top-3"
      >
        Skip to content
      </a>
      <SideNav />
      <div className="min-w-0">
        <header className="sticky top-0 z-20 border-b border-line bg-surface">
          <div className="mx-auto flex h-14 max-w-content items-center gap-2 px-4 sm:px-6 lg:px-8">
            <Wordmark className="md:hidden" />
            <p className="hidden truncate text-16 font-semibold text-fg md:block">{title}</p>
            <div className="ml-auto flex min-w-0 items-center gap-2">
              {source}
              <ThemeToggle />
            </div>
          </div>
        </header>
        <main
          id="main"
          tabIndex={-1}
          className="mx-auto max-w-content px-4 pb-28 pt-8 focus:outline-none sm:px-6 md:pb-20 lg:px-8 lg:pt-12"
        >
          {children}
        </main>
      </div>
    </div>
  );
}
