import type { Arm } from "@/lib/lab";
import { ARM_COLOR } from "./palette";

const FG = "#E6E8EB";
const MUTED = "#8A93A0";
const BOX = "#181C22";
const EDGE = "rgba(255,255,255,0.16)";

interface BoxSpec {
  x: number;
  y: number;
  w: number;
  h: number;
  title: string;
  lines: string[];
  arm?: Arm;
}

function Box({ x, y, w, h, title, lines, arm }: BoxSpec) {
  const stroke = arm ? ARM_COLOR[arm] : EDGE;
  const textX = x + (arm ? 34 : 16);
  return (
    <g>
      <rect x={x} y={y} width={w} height={h} rx={10} fill={BOX} stroke={stroke} strokeOpacity={arm ? 0.7 : 1} />
      {arm === "grounded" && <circle cx={x + 19} cy={y + 23} r={6} fill={ARM_COLOR.grounded} />}
      {arm === "ungrounded" && <rect x={x + 13} y={y + 17} width={12} height={12} fill={ARM_COLOR.ungrounded} />}
      <text x={textX} y={y + 28} fill={FG} fontSize={14} fontWeight={600}>
        {title}
      </text>
      {lines.map((line, i) => (
        <text key={line} x={x + 16} y={y + 52 + i * 19} fill={MUTED} fontSize={13}>
          {line}
        </text>
      ))}
    </g>
  );
}

function Arrow({ d, marker }: { d: string; marker: string }) {
  return <path d={d} fill="none" stroke={MUTED} strokeWidth={1.5} markerEnd={`url(#${marker})`} />;
}

function Defs({ id }: { id: string }) {
  return (
    <defs>
      <marker id={id} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
        <path d="M0,0 L10,5 L0,10 z" fill={MUTED} />
      </marker>
    </defs>
  );
}

export default function TwinTestDiagram({
  twins,
  models,
  styles,
  days,
  ciLevel,
}: {
  twins: number;
  models: number;
  styles: number;
  days: number;
  ciLevel: string;
}) {
  const pairLines = ["model, style, risk level", "news, session day, seed", `${twins} twins = ${models} × ${styles} × 2 arms`];
  const grounded = ["sees Neo4j candidate paths", "and must cite one"];
  const ungrounded = ["same prompt and news,", "no graph paths"];
  const scoring = ["same validator, risk engine", "and fill simulator;", "attempt 1 is scored"];
  const paired = ["grounded − ungrounded", `per day, over ${days} days`, `bootstrap → ${ciLevel} CI`];
  const label = `One pair shares the ${pairLines[0]} and ${pairLines[1]}. It splits into a grounded twin that ${grounded.join(" ")} and an ungrounded twin with the ${ungrounded.join(" ")}. Both are scored with the ${scoring.join(" ")}. The paired metric is ${paired.join(" ")}.`;

  return (
    <figure data-testid="twin-test-diagram">
      <svg viewBox="0 0 980 232" role="img" aria-label={label} className="hidden w-full md:block" fontFamily="var(--font-sans), Inter, sans-serif">
        <Defs id="twin-arrow-h" />
        <Box x={0} y={46} w={230} h={140} title="One pair, held equal" lines={pairLines} />
        <Box x={286} y={6} w={220} h={96} title="Grounded twin" lines={grounded} arm="grounded" />
        <Box x={286} y={130} w={220} h={96} title="Ungrounded twin" lines={ungrounded} arm="ungrounded" />
        <Box x={562} y={56} w={196} h={120} title="Same scoring" lines={scoring} />
        <Box x={790} y={56} w={190} h={120} title="Paired metric" lines={paired} />
        <Arrow marker="twin-arrow-h" d="M230,104 C258,104 258,54 284,54" />
        <Arrow marker="twin-arrow-h" d="M230,128 C258,128 258,178 284,178" />
        <Arrow marker="twin-arrow-h" d="M506,54 C534,54 534,104 560,104" />
        <Arrow marker="twin-arrow-h" d="M506,178 C534,178 534,128 560,128" />
        <Arrow marker="twin-arrow-h" d="M758,116 L788,116" />
      </svg>
      <svg viewBox="0 0 340 592" role="img" aria-label={label} className="w-full md:hidden" fontFamily="var(--font-sans), Inter, sans-serif">
        <Defs id="twin-arrow-v" />
        <Box x={0} y={0} w={340} h={124} title="One pair, held equal" lines={pairLines} />
        <Box x={0} y={164} w={164} h={108} title="Grounded" lines={["sees graph paths,", "must cite one"]} arm="grounded" />
        <Box x={176} y={164} w={164} h={108} title="Ungrounded" lines={["same prompt,", "no graph paths"]} arm="ungrounded" />
        <Box x={0} y={312} w={340} h={120} title="Same scoring" lines={scoring} />
        <Box x={0} y={472} w={340} h={120} title="Paired metric" lines={paired} />
        <Arrow marker="twin-arrow-v" d="M110,124 L82,162" />
        <Arrow marker="twin-arrow-v" d="M230,124 L258,162" />
        <Arrow marker="twin-arrow-v" d="M82,272 L110,310" />
        <Arrow marker="twin-arrow-v" d="M258,272 L230,310" />
        <Arrow marker="twin-arrow-v" d="M170,432 L170,470" />
      </svg>
    </figure>
  );
}
