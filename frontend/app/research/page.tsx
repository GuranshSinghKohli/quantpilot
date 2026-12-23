import { pageMetadata } from "@/lib/site";
import ResearchDesk from "@/components/research/ResearchDesk";

export const dynamic = "force-static";

export const metadata = pageMetadata(
  "/research",
  "Research agent · QuantPilot",
  "Evidence-backed market and technology research. Findings keep their verification status and source URLs.",
);

export default function ResearchPage() {
  return <ResearchDesk />;
}
