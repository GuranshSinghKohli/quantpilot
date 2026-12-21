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
      className={cn("rounded-[6px] text-16 font-semibold tracking-[-0.02em] text-fg", className)}
    >
      QuantPilot
    </Link>
  );
}

function SideNav() {
  const pathname = usePathname();
  return (
    <>
      <div className="hidden border-r border-line bg-bg md:block">
        <nav aria-label="Primary" className="sticky top-0 flex h-screen flex-col">
          <div className="flex h-14 items-center px-5">
            <Wordmark />
          </div>
          <ul className="mt-2 space-y-0.5 px-3">
            {NAV.map(({ href, label, icon: Icon }) => {
              const active = isActive(pathname, href);
              return (
                <li key={href}>
                  <Link
                    href={href}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "flex min-h-10 items-center gap-3 rounded-control px-3 text-14 transition-colors duration-fast ease-out-expo",
                      active
                        ? "bg-raised font-medium text-fg ring-1 ring-inset ring-line"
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
                    "flex min-h-14 flex-col items-center justify-center gap-1 text-12 transition-colors duration-fast",
                    active ? "font-medium text-fg" : "text-muted hover:text-fg"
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
      className="inline-flex max-w-full items-center gap-2 truncate rounded-pill border border-line-strong bg-surface px-3 py-1 text-12 text-fg"
    >
      <span
        aria-hidden
        className={cn(
          "inline-block h-2 w-2 shrink-0 rounded-pill",
          state === "live" ? "bg-positive" : "bg-muted",
          state === "checking" && "animate-pulse"
        )}
      />
      <span className="truncate">{label}</span>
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
    <div className="min-h-screen md:grid md:grid-cols-[14rem_minmax(0,1fr)]">
      <a
        href="#main"
        className="sr-only z-50 rounded-control bg-brand px-4 py-2 text-14 font-medium text-brand-ink focus:not-sr-only focus:fixed focus:left-4 focus:top-3"
      >
        Skip to content
      </a>
      <SideNav />
      <div className="min-w-0">
        <header className="sticky top-0 z-20 border-b border-line bg-bg/90 backdrop-blur">
          <div className="mx-auto flex h-14 max-w-content items-center gap-4 px-4 sm:px-6 lg:px-8">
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
          className="mx-auto max-w-content px-4 pb-28 pt-8 focus:outline-none sm:px-6 md:pb-20 lg:px-8"
        >
          {children}
        </main>
      </div>
    </div>
  );
}
