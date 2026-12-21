"use client";

import { Check, Copy } from "lucide-react";
import { useState } from "react";
import { cn } from "@/lib/utils";

/** Shell commands with a copy button. Lines starting with # render as comments. */
export function CodeBlock({ code, label = "Commands", className }: { code: string; label?: string; className?: string }) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  }

  return (
    <div className={cn("overflow-hidden rounded-control border border-line bg-bg", className)}>
      <div className="flex items-center justify-between border-b border-line px-3 py-1.5">
        <span className="text-12 text-muted">{label}</span>
        <button
          type="button"
          onClick={copy}
          className="inline-flex min-h-8 items-center gap-1.5 rounded-[8px] px-2 text-12 text-muted transition-colors duration-fast hover:bg-white/[0.05] hover:text-fg"
        >
          {copied ? <Check aria-hidden className="h-3.5 w-3.5 text-success" /> : <Copy aria-hidden className="h-3.5 w-3.5" />}
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <pre tabIndex={0} aria-label={label} className="overflow-x-auto px-4 py-3 text-14 leading-relaxed">
        <code className="font-mono">
          {code.split("\n").map((line, index) => (
            <span key={index} className={cn("block", line.trimStart().startsWith("#") ? "text-muted" : "text-fg")}>
              {line || " "}
            </span>
          ))}
        </code>
      </pre>
      <span aria-live="polite" className="sr-only">
        {copied ? "Copied to clipboard" : ""}
      </span>
    </div>
  );
}
