import { verdict, verdictDetail, type Arm, type PairedMetric, type Verdict } from "@/lib/lab";
import { Badge, type Tone } from "@/components/ui/Badge";
import { Tooltip } from "@/components/ui/Tooltip";
import { ARM_COLOR, ARM_LABEL, ARMS } from "./palette";

/** Arm marker: circle for grounded, square for ungrounded, so colour is never the only cue. */
export function ArmSwatch({ arm, size = 10 }: { arm: Arm; size?: number }) {
  return (
    <svg aria-hidden width={size} height={size} viewBox="0 0 10 10" className="shrink-0">
      {arm === "grounded" ? (
        <circle cx="5" cy="5" r="4.5" fill={ARM_COLOR.grounded} />
      ) : (
        <rect x="0.5" y="0.5" width="9" height="9" fill={ARM_COLOR.ungrounded} />
      )}
    </svg>
  );
}

export function ArmLegend({ dashed = false }: { dashed?: boolean }) {
  return (
    <ul className="flex flex-wrap items-center gap-x-4 gap-y-1 text-14 text-muted" aria-label="Arms">
      {ARMS.map((arm) => (
        <li key={arm} className="flex items-center gap-2">
          {dashed ? (
            <svg aria-hidden width="26" height="10" viewBox="0 0 26 10">
              <line
                x1="1"
                x2="25"
                y1="5"
                y2="5"
                stroke={ARM_COLOR[arm]}
                strokeWidth="2"
                strokeDasharray={arm === "ungrounded" ? "5 3" : undefined}
              />
              {arm === "grounded" ? (
                <circle cx="13" cy="5" r="3" fill={ARM_COLOR[arm]} />
              ) : (
                <rect x="10" y="2" width="6" height="6" fill={ARM_COLOR[arm]} />
              )}
            </svg>
          ) : (
            <ArmSwatch arm={arm} />
          )}
          <span className="text-fg">{ARM_LABEL[arm]}</span>
        </li>
      ))}
    </ul>
  );
}

export const VERDICT_TONE: Record<Verdict["tone"], Tone> = {
  better: "positive",
  worse: "negative",
  unclear: "neutral",
  changed: "neutral",
};

/** Plain-language chip; hover or focus shows the exact difference and CI. */
export function VerdictChip({
  item,
  align = "center",
  definition,
}: {
  item: PairedMetric | undefined;
  align?: "start" | "center" | "end";
  definition?: string;
}) {
  const v: Verdict = verdict(item);
  return (
    <Tooltip
      content={
        <>
          {verdictDetail(item)}
          {definition && <span className="mt-2 block text-muted">Rate: {definition}</span>}
        </>
      }
      align={align}
    >
      <button type="button" data-testid="verdict-chip" className="cursor-default rounded-pill">
        <Badge tone={VERDICT_TONE[v.tone]} dot>
          {v.text}
        </Badge>
      </button>
    </Tooltip>
  );
}
