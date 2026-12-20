"use client";

import { useEffect, useState } from "react";
import DeskChrome from "@/components/intelligence/DeskChrome";
import { isLabSnapshot, labApiUrl, type LabSnapshot, type LabSource } from "@/lib/lab";
import LabDashboard from "./LabDashboard";

/** Static mode renders the committed snapshot. API mode fetches the live snapshot and says so if it falls back. */
export default function LabView({ initial, source }: { initial: LabSnapshot; source: LabSource }) {
  const [snapshot, setSnapshot] = useState<LabSnapshot>(initial);
  const [active, setActive] = useState<LabSource>("static");
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    if (source !== "api") return;
    const base = (process.env.NEXT_PUBLIC_API_URL ?? "").trim();
    if (!base) {
      setNotice("NEXT_PUBLIC_LAB_SOURCE=api but NEXT_PUBLIC_API_URL is not set. Showing the committed snapshot.");
      return;
    }
    const controller = new AbortController();
    fetch(labApiUrl(base, initial.meta.experiment_id), { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const body: unknown = await response.json();
        if (!isLabSnapshot(body)) throw new Error("unexpected response shape");
        setSnapshot(body);
        setActive("api");
        setNotice(null);
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        const reason = error instanceof Error ? error.message : "unknown error";
        setNotice(`The lab API could not be read (${reason}). Showing the committed snapshot.`);
      });
    return () => controller.abort();
  }, [source, initial.meta.experiment_id]);

  return (
    <DeskChrome>
      <LabDashboard snapshot={snapshot} source={active} notice={notice} />
    </DeskChrome>
  );
}
