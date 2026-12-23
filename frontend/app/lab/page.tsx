import type { Metadata } from "next";
import LabView from "@/components/lab/LabView";
import { labSource } from "@/lib/lab";
import { loadStaticSnapshot } from "@/lib/labFile";

export const dynamic = "force-static";

export const metadata: Metadata = {
  title: "Eval Lab: does knowledge-graph grounding reduce hallucination? · QuantPilot",
  description:
    "Paired evaluation of grounded and ungrounded LLM paper-trading agents on a T+1 replay: every paired difference with a 95% block-bootstrap CI.",
};

export default function LabPage() {
  const source = labSource(process.env.LAB_SOURCE ?? process.env.NEXT_PUBLIC_LAB_SOURCE);
  return <LabView initial={loadStaticSnapshot()} source={source} />;
}
