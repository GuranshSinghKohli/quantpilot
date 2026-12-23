import type { Metadata } from "next";
import HomeIntro from "@/components/overview/HomeIntro";
import Overview from "@/components/overview/Overview";
import AppShell, { SourceChip } from "@/components/shell/AppShell";
import { loadStaticSnapshot } from "@/lib/labFile";

export const dynamic = "force-static";

export const metadata: Metadata = {
  title: "QuantPilot: research agents and a knowledge-graph grounding eval",
  description:
    "Source-backed LangGraph research agents, and a paired experiment testing whether knowledge-graph grounding reduces LLM agent hallucination.",
};

export default function Page() {
  const snapshot = loadStaticSnapshot();
  return (
    <AppShell
      title="Overview"
      source={
        <>
          <HomeIntro />
          <SourceChip state="static" label={`Static snapshot · ${snapshot.meta.experiment_id}`} />
        </>
      }
    >
      <Overview snapshot={snapshot} />
    </AppShell>
  );
}
