import { readFileSync } from "node:fs";
import path from "node:path";
import type { Metadata } from "next";
import LabView from "@/components/lab/LabView";
import { LAB_STATIC_PATH, isLabSnapshot, labSource } from "@/lib/lab";

export const metadata: Metadata = {
  title: "QuantPilot Eval Lab: grounded vs ungrounded twins",
  description:
    "Paired evaluation of grounded and ungrounded LLM paper-trading agents on a T+1 replay: forest plot of every paired difference with 95% block-bootstrap CIs.",
};

function loadSnapshot() {
  const file = path.join(process.cwd(), "public", LAB_STATIC_PATH);
  const parsed: unknown = JSON.parse(readFileSync(file, "utf8"));
  if (!isLabSnapshot(parsed)) {
    throw new Error(`${LAB_STATIC_PATH} is not a lab-snapshot-v1 document`);
  }
  return parsed;
}

export default function LabPage() {
  return <LabView initial={loadSnapshot()} source={labSource(process.env.NEXT_PUBLIC_LAB_SOURCE)} />;
}
