import Link from "next/link";
import type { ButtonHTMLAttributes, ReactNode } from "react";
import { cn } from "@/lib/utils";

type Variant = "primary" | "secondary" | "ghost";

const BASE =
  "inline-flex min-h-11 items-center justify-center gap-2 rounded-control px-4 py-2 text-center text-14 font-medium " +
  "transition-colors duration-fast ease-out-expo disabled:cursor-not-allowed disabled:opacity-50 " +
  "[&>svg]:shrink-0 motion-safe:[&>.lucide-arrow-right]:transition-transform motion-safe:hover:[&>.lucide-arrow-right]:translate-x-1";

const VARIANT: Record<Variant, string> = {
  primary: "bg-brand text-brand-ink hover:bg-brand-hover disabled:hover:bg-brand",
  secondary: "border border-line-strong bg-surface text-fg shadow-subtle hover:bg-raised",
  ghost: "text-muted hover:bg-raised hover:text-fg",
};

export function buttonClass(variant: Variant = "secondary", className?: string) {
  return cn(BASE, VARIANT[variant], className);
}

export function Button({
  variant = "secondary",
  className,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant }) {
  return <button type="button" className={buttonClass(variant, className)} {...rest} />;
}

export function ButtonLink({
  href,
  variant = "secondary",
  className,
  external = false,
  children,
}: {
  href: string;
  variant?: Variant;
  className?: string;
  external?: boolean;
  children: ReactNode;
}) {
  if (external) {
    return (
      <a href={href} target="_blank" rel="noreferrer" className={buttonClass(variant, className)}>
        {children}
      </a>
    );
  }
  return (
    <Link href={href} className={buttonClass(variant, className)}>
      {children}
    </Link>
  );
}
