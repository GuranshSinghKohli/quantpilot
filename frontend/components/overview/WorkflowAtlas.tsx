"use client";

import { ArrowLeft, ArrowRight, Building2, ChartNoAxesCombined, FileText, Network, Newspaper, ScanSearch, ShieldCheck } from "lucide-react";
import { memo, useState } from "react";

// Coordinates are illustrative, not scores or event counts.
const stages = [
  { name: "Event", icon: Newspaper, x: 56, y: 173, detail: "Source adapters capture news and market bars for replay." },
  { name: "Entity", icon: Building2, x: 115, y: 98, detail: "Company aliases resolve mentions to canonical Postgres entities." },
  { name: "Relationship", icon: Network, x: 194, y: 149, detail: "Neo4j paths give the grounded twin relationships it can cite." },
  { name: "Market", icon: ChartNoAxesCombined, x: 258, y: 56, detail: "Session windows compare a move with its benchmark, without inferring cause." },
  { name: "Research", icon: ScanSearch, x: 326, y: 141, detail: "LangGraph specialists work from a bounded evidence package." },
  { name: "Verification", icon: ShieldCheck, x: 404, y: 94, detail: "The verifier checks claims against sources and flags conflicting evidence." },
  { name: "Report", icon: FileText, x: 466, y: 175, detail: "The report separates findings, exclusions and limitations." },
];

// Project a corrugated surface onto a diamond. Draw back to front in
// diagonal slices so the nearer ridges occlude the lines behind them.
function ridge(i: number) {
  const depth = i / 48;
  const half = 245 * (1 - Math.abs(2 * depth - 1));
  const points = Array.from({ length: 33 }, (_, j) => {
    const x = (j / 16 - 1) * half;
    const peak = (cx: number, cz: number, w: number) =>
      Math.exp(-(((x - cx) / w) ** 2 + ((depth - cz) / 0.17) ** 2));
    const height = 137 * peak(-24, 0.43, 76) + 74 * peak(116, 0.5, 58) + 65 * peak(-126, 0.59, 70);
    return `${Math.round(260 + x)},${Math.round(84 + depth * 207 - height)}`;
  });
  return `M${points.join(" ")} V${Math.round(85 + depth * 207)} H${Math.round(260 - half)}Z`;
}

const ridges = Array.from({ length: 47 }, (_, i) => ridge(i + 1));
const route = stages.map(({ x, y }) => `${x},${y}`).join(" ");

const Terrain = memo(function Terrain() {
  return (
    <svg aria-hidden viewBox="0 0 520 340" fill="none" stroke="currentColor" className="absolute inset-0 w-full text-brand">
      <defs>
        <linearGradient id="atlas-height" gradientUnits="userSpaceOnUse" x1="0" y1="42" x2="0" y2="292">
          <stop stopColor="currentColor" stopOpacity=".82" />
          <stop offset=".55" stopColor="currentColor" stopOpacity=".24" />
          <stop offset="1" stopColor="currentColor" stopOpacity=".02" />
        </linearGradient>
        <path id="atlas-plane" d="M15 188 260 84 505 188 260 292Z" />
        {ridges.map((d, i) => <path key={i} id={`atlas-ridge-${i}`} d={d} />)}
      </defs>
      <g className="atlas-strata" data-hero-motion>
        <use href="#atlas-plane" y="38" opacity=".35" strokeDasharray="2 4" />
        <use href="#atlas-plane" y="22" fill="currentColor" fillOpacity=".08" opacity=".55" />
        {Array.from({ length: 19 }, (_, i) => (
          <path key={i} d={`M${15 + i * 12.25} ${210 - i * 5.2}l245 104`} opacity=".16" />
        ))}
        <use href="#atlas-plane" fill="rgb(var(--qp-bg))" />
        {ridges.map((_, i) => (
          <g key={i}>
            <use href={`#atlas-ridge-${i}`} fill="rgb(var(--qp-bg))" stroke="none" />
            <use href={`#atlas-ridge-${i}`} fill="url(#atlas-height)" strokeOpacity=".7" strokeWidth=".95" />
          </g>
        ))}
      </g>
      <g strokeWidth="1" strokeDasharray="3 4" opacity=".65">
        <path d="M56 173 258 56 466 175M115 98 326 141 194 149 404 94" />
        {stages.map(({ x, y }) => <path key={x} d={`M${x} ${y}V${292 - Math.abs(260 - x) * 104 / 245}`} />)}
      </g>
      <polyline points={route} stroke="rgb(var(--qp-bg))" strokeWidth="5" />
      <polyline points={route} strokeWidth="2" />
      <polyline points={route} pathLength="100" strokeWidth="5" strokeLinecap="round" className="atlas-trace" />
    </svg>
  );
});

export default function WorkflowAtlas() {
  const [active, setActive] = useState(2);
  const stage = stages[active];
  const step = (delta: number) => setActive((index) => (index + delta + stages.length) % stages.length);
  return (
    <figure className="mx-auto w-full max-w-[33rem] [container-type:inline-size]" aria-label="Explore the research workflow">
      <div className="relative isolate aspect-[520/340]">
        <Terrain />
        {stages.map(({ name, icon: Icon, x, y }, index) => (
          <button
            key={name}
            type="button"
            className="atlas-node"
            style={{ left: `${x / 5.2}%`, top: `${y / 3.4}%` }}
            aria-label={name}
            title={name}
            aria-pressed={index === active}
            onClick={() => setActive(index)}
            onPointerEnter={(e) => { if (e.pointerType === "mouse") setActive(index); }}
            onFocus={() => setActive(index)}
          >
            <Icon aria-hidden strokeWidth={1.8} />
          </button>
        ))}
      </div>
      <figcaption className="flex min-h-[7rem] items-start gap-3 border-t border-line-strong pt-3">
        <div className="min-w-0 flex-1" aria-live="polite" aria-atomic="true">
          <p className="text-16 font-semibold">{stage.name}</p>
          <p className="mt-1 text-pretty text-14 text-muted">{stage.detail}</p>
        </div>
        <div className="flex gap-1.5">
          <button className="atlas-step" type="button" onClick={() => step(-1)} aria-label="Previous workflow stage">
            <ArrowLeft aria-hidden size={18} />
          </button>
          <button className="atlas-step" type="button" onClick={() => step(1)} aria-label="Next workflow stage">
            <ArrowRight aria-hidden size={18} />
          </button>
        </div>
      </figcaption>
    </figure>
  );
}
