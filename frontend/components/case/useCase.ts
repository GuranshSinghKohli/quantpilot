"use client";

import { useCallback, useEffect, useState } from "react";
import { fetchInvestigation } from "@/lib/api";
import { EXAMPLE_CASE, EXAMPLE_CASE_ID } from "@/lib/exampleCase";
import type { InvestigationDetail } from "@/types";

const SETTLED = new Set(["complete", "failed", "skipped_market_noise"]);

/**
 * Owns the active case so every column reads one source of truth. Polls only
 * while the pipeline is still working, then stops.
 */
export function useCase(investigationId: number | null) {
  const [result, setResult] = useState<{
    id: number;
    detail: InvestigationDetail | null;
    error: string | null;
  } | null>(null);
  const example = investigationId === EXAMPLE_CASE_ID;
  const remoteId = example ? null : investigationId;
  const current = result?.id === remoteId ? result : null;

  const load = useCallback((id: number, signal?: AbortSignal) =>
    fetchInvestigation(id).then(
      (detail) => {
        if (!signal?.aborted) setResult({ id, detail, error: null });
        return detail;
      },
      () => {
        if (!signal?.aborted) setResult((prev) => ({
          id,
          detail: prev?.id === id ? prev.detail : null,
          error: "Could not load this case. It may have been deleted.",
        }));
        return null;
      }
    ), []);

  useEffect(() => {
    if (remoteId == null) return;
    const controller = new AbortController();
    let timer: number | undefined;
    void load(remoteId, controller.signal).then((next) => {
      if (controller.signal.aborted || !next || SETTLED.has(String(next.status))) return;
      timer = window.setInterval(async () => {
        const polled = await load(remoteId, controller.signal);
        if (polled && SETTLED.has(String(polled.status))) window.clearInterval(timer);
      }, 4000);
    });

    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [remoteId, load]);

  return {
    detail: example ? EXAMPLE_CASE : current?.detail ?? null,
    loading: remoteId != null && !current,
    error: current?.error ?? null,
    reload: useCallback(() => remoteId == null ? undefined : load(remoteId), [remoteId, load]),
  };
}

export function humanStance(stance: string): string {
  switch (stance) {
    case "supports_move":
      return "supports the move";
    case "contradicts":
    case "contradicts_move":
      return "argues against";
    case "neutral":
      return "context only";
    case "unknown":
    case "":
      return "direction unclear";
    default:
      return stance.replace(/_/g, " ");
  }
}

/* The band and the tallies already carry the move and the challenge outcome.
   Repeating them inside the summary made the same fact read three times, so
   those sentences are dropped here rather than at the source. */
export function tidySummary(summary: string, ticker?: string): string {
  /* Sentence ends only where a period follows a non-digit, so "2.86%" stays
     one number instead of becoming two sentences. */
  const sentences = summary
    .split(/(?<=[^\d][.!?])\s+(?=[A-Z(])/)
    .map((s) => s.trim())
    .filter(Boolean);

  const kept = sentences.filter((s, index) => {
    if (/devil'?s advocate/i.test(s)) return false;
    /* "Leading cause: …" restates the top-ranked claim shown right below. */
    if (/^leading cause:/i.test(s)) return false;
    if (
      index === 0 &&
      ticker &&
      new RegExp(`^${ticker}\\b[^.]*\\b(rose|fell)\\b`, "i").test(s)
    ) {
      return false;
    }
    return true;
  });

  return (kept.length > 0 ? kept : sentences).join(" ").trim();
}

export function humanSource(sourceType: string): string {
  switch (sourceType) {
    case "sec_filing":
      return "SEC filing";
    case "news":
      return "News";
    case "price":
      return "Price data";
    case "ir_page":
      return "Investor relations";
    case "earnings":
      return "Earnings";
    case "macro":
      return "Macro";
    default:
      return sourceType.replace(/_/g, " ");
  }
}
