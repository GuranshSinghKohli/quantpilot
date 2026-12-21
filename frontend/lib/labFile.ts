import { readFileSync } from "node:fs";
import path from "node:path";
import { LAB_STATIC_PATH, isLabSnapshot, type LabSnapshot } from "@/lib/lab";

/** Server-only: the committed snapshot under public/, read at build time. */
export function loadStaticSnapshot(): LabSnapshot {
  const file = path.join(process.cwd(), "public", LAB_STATIC_PATH);
  const parsed: unknown = JSON.parse(readFileSync(file, "utf8"));
  if (!isLabSnapshot(parsed)) {
    throw new Error(`${LAB_STATIC_PATH} is not a lab-snapshot-v1 document`);
  }
  return parsed;
}
