import type { Metadata } from "next";
import ResearchDesk from "@/components/research/ResearchDesk";

export const dynamic = "force-static";

export const metadata: Metadata = {
  title: "Research agent · QuantPilot",
  description: "Evidence-backed market and technology research. Findings keep their verification status and source URLs.",
};

export default function ResearchPage() {
  return <ResearchDesk />;
}
