"use client";

import { useEffect, useState } from "react";
import AppShell, { SourceChip } from "@/components/shell/AppShell";
import { Skeleton } from "@/components/ui/Skeleton";
import { isLabSnapshot, labApiUrl, type LabSnapshot, type LabSource } from "@/lib/lab";
import LabDashboard from "./LabDashboard";

type Load = { phase: "loading" } | { phase: "ready"; snapshot: LabSnapshot; source: LabSource; notice: string | null };

export function LabSkeleton() {
  return (
    <div data-testid="lab-skeleton" aria-busy="true" aria-label="Loading the lab snapshot" className="space-y-10">
      <div className="space-y-4">
        <Skeleton className="h-10 w-full max-w-xl" />
        <Skeleton className="h-6 w-full max-w-2xl" />
        <Skeleton className="h-4 w-80 max-w-full" />
      </div>
      <div className="grid gap-4 md:grid-cols-3">
        {[0, 1, 2].map((i) => (
          <Skeleton key={i} className="h-64 rounded-card" />
        ))}
      </div>
      <Skeleton className="h-96 rounded-card" />
    </div>
  );
}

/** Static mode renders the committed snapshot. API mode shows a skeleton, then the live snapshot or a stated fallback. */
export default function LabView({
  initial,
  source,
  apiBase = process.env.NEXT_PUBLIC_API_URL,
  fetchImpl,
}: {
  initial: LabSnapshot;
  source: LabSource;
  apiBase?: string;
  fetchImpl?: typeof fetch;
}) {
  const [load, setLoad] = useState<Load>(
    source === "api" ? { phase: "loading" } : { phase: "ready", snapshot: initial, source: "static", notice: null }
  );

  useEffect(() => {
    if (source !== "api") return;
    const fallback = (notice: string) => setLoad({ phase: "ready", snapshot: initial, source: "static", notice });
    const base = (apiBase ?? "").trim();
    if (!base) {
      fallback("NEXT_PUBLIC_LAB_SOURCE=api but NEXT_PUBLIC_API_URL is not set.");
      return;
    }
    const controller = new AbortController();
    (fetchImpl ?? fetch)(labApiUrl(base, initial.meta.experiment_id), { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const body: unknown = await response.json();
        if (!isLabSnapshot(body) || !body.per_model?.length) throw new Error("unexpected response shape");
        setLoad({ phase: "ready", snapshot: body, source: "api", notice: null });
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        const reason = error instanceof Error ? error.message : "unknown error";
        fallback(`The lab API could not be read (${reason}).`);
      });
    return () => controller.abort();
  }, [source, apiBase, fetchImpl, initial]);

  const experiment = initial.meta.experiment_id;
  const chip =
    load.phase === "loading" ? (
      <SourceChip state="checking" label="Live API · loading" />
    ) : load.source === "api" ? (
      <SourceChip state="live" label={`Live API · ${load.snapshot.meta.experiment_id}`} />
    ) : (
      <SourceChip state="static" label={`Static snapshot · ${experiment}`} />
    );

  return (
    <AppShell title="Eval Lab" source={chip}>
      {load.phase === "loading" ? (
        <LabSkeleton />
      ) : (
        <LabDashboard snapshot={load.snapshot} source={load.source} notice={load.notice} />
      )}
    </AppShell>
  );
}
