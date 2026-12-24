"use client";

import { Pause, Play, RotateCcw } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { ROLLING_DAYS, count, metricLabel, niceMax, pct, rollingMean, type DailySeries } from "@/lib/lab";
import { ARM_COLOR, ARM_LABEL, ARMS, CHART } from "./palette";

function useWidth(initial: number) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(initial);
  useEffect(() => {
    const node = ref.current;
    if (!node || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry.contentRect.width > 0) setWidth(entry.contentRect.width);
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  return [ref, width] as const;
}

function shortDate(iso: string): string {
  const [, month, day] = iso.split("-");
  return `${Number(month)}/${Number(day)}`;
}

// A session is a date, not an array offset: an absent observation must not
// shift either arm onto its neighbour's date or turn missing data into zero.
function replayData(series: DailySeries[]) {
  const dates = Array.from(new Set(series.flatMap((line) => line.points.map((p) => p.date)))).sort();
  const lines = ARMS.map((arm) => {
    const source = series.find((item) => item.arm === arm);
    const byDate = new Map(source?.points.map((p) => [p.date, p]));
    const points = dates.map((date) => byDate.get(date) ?? { date, value: null, n: null });
    const average = rollingMean(points.map((p) => p.value));
    return { arm, points, average, days: points.filter((p) => p.value != null).length };
  });
  return { dates, lines };
}

export default function TrendChart({ series, metric }: { series: DailySeries[]; metric: string }) {
  const [ref, width] = useWidth(720);
  const { dates, lines } = useMemo(() => replayData(series), [series]);
  const lastIndex = dates.length - 1;
  const [index, setIndex] = useState(lastIndex);
  const [playing, setPlaying] = useState(false);
  const current = Math.max(0, Math.min(index, lastIndex));
  useEffect(() => {
    if (!playing || current >= lastIndex) return;
    const timer = window.setTimeout(() => {
      setIndex(current + 1);
      if (current + 1 === lastIndex) setPlaying(false);
    }, 900);
    return () => window.clearTimeout(timer);
  }, [playing, current, lastIndex]);

  if (!dates.length) return <div ref={ref} className="text-14 text-muted">No daily observations for this selection.</div>;
  const values = lines.flatMap(({ points }) => points.map((p) => p.value));
  const top = niceMax(values);
  const compact = width < 520;
  const height = compact ? 240 : 300;
  const pad = { left: compact ? 40 : 48, right: 12, top: 12, bottom: 28 };
  const innerW = width - pad.left - pad.right;
  const innerH = height - pad.top - pad.bottom;
  const x = (index: number) => pad.left + (dates.length <= 1 ? innerW / 2 : (index / (dates.length - 1)) * innerW);
  const y = (value: number) => pad.top + innerH - (value / top) * innerH;
  const yTicks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * top);
  const every = Math.max(1, Math.ceil(dates.length / (width < 330 ? 3 : compact ? 4 : 8)));
  const xTicks = dates.map((_, index) => index).filter((index) => index % every === 0);
  if (lastIndex > 0 && xTicks[xTicks.length - 1] !== lastIndex) {
    if (lastIndex - xTicks[xTicks.length - 1] < every * 0.75) xTicks.pop();
    xTicks.push(lastIndex);
  }

  function path(average: (number | null)[]): string {
    let d = "";
    let open = false;
    average.forEach((value, index) => {
      if (value == null) {
        open = false;
        return;
      }
      d += `${open ? "L" : "M"}${x(index).toFixed(1)},${y(value).toFixed(1)}`;
      open = true;
    });
    return d;
  }

  function inspect(element: SVGSVGElement, clientX: number) {
    const offset = clientX - element.getBoundingClientRect().left - pad.left;
    const next = Math.round((offset / innerW) * lastIndex);
    setIndex(Math.max(0, Math.min(lastIndex, next)));
  }
  const date = dates[current];
  const daily = lines.map(({ arm, points }) => `${ARM_LABEL[arm]} ${pct(points[current].value)}`).join(", ");

  return (
    <div ref={ref} className="w-full" data-testid="trend-chart" data-chart="trend" data-metric={metric}>
      <div className="mb-5 grid grid-cols-2 gap-x-4 gap-y-3 border-y border-line py-4 lg:grid-cols-[1fr_1fr_1fr]">
        <div className="col-span-2 flex items-center gap-3 lg:col-span-1">
          <button
            type="button"
            disabled={lastIndex < 1}
            aria-label={playing ? "Pause replay" : "Play replay"}
            onClick={() => {
              if (!playing && current === lastIndex) setIndex(0);
              setPlaying(!playing);
            }}
            className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-brand text-brand-ink transition-colors hover:bg-brand-hover disabled:opacity-50"
          >
            {playing ? <Pause aria-hidden size={18} fill="currentColor" /> : <Play aria-hidden size={18} fill="currentColor" />}
          </button>
          <div>
            <p className="text-14 text-muted">Session {current + 1} of {dates.length}</p>
            <time className="num text-16 font-medium" dateTime={date}>{date}</time>
          </div>
        </div>
        {lines.map(({ arm, points, average }) => {
          const point = points[current];
          return (
            <div key={arm} data-arm={arm} className="min-w-0 lg:border-l lg:border-line lg:pl-5">
              <div className="flex flex-col gap-x-2 text-14 sm:flex-row sm:items-center">
                <span className="flex items-center gap-1.5 font-medium">
                  <span aria-hidden className="relative grid w-3 shrink-0 place-items-center sm:w-6" style={{ color: ARM_COLOR[arm] }}>
                    <span className={`absolute w-full border-t-2 ${arm === "ungrounded" ? "border-dashed" : ""}`} />
                    <span className={`h-2 w-2 bg-current ${arm === "grounded" ? "rounded-full" : ""}`} />
                  </span>
                  {ARM_LABEL[arm]}
                </span>
                <span className="num text-muted">{point.n == null ? "n/a" : `n=${count(point.n)}`}</span>
              </div>
              <div className="mt-1 flex flex-col gap-x-3 sm:flex-row sm:items-baseline">
                <span className="num text-20 font-medium">{pct(point.value)}</span>
                <span className="text-14 text-muted">{ROLLING_DAYS}d avg <span className="num">{pct(average[current])}</span></span>
              </div>
            </div>
          );
        })}
      </div>
      <svg
        width={width}
        height={height}
        role="img"
        aria-label={`${metricLabel(metric)}, ${ROLLING_DAYS}-day average with daily values, grounded and ungrounded, ${dates[0] ?? ""} to ${dates[dates.length - 1] ?? ""}`}
        className="block max-w-full cursor-crosshair touch-pan-y"
        onPointerMove={(e) => { if (!playing && e.pointerType === "mouse") inspect(e.currentTarget, e.clientX); }}
        onPointerDown={(e) => {
          setPlaying(false);
          inspect(e.currentTarget, e.clientX);
        }}
      >
        {yTicks.map((tick) => (
          <g key={tick}>
            <line x1={pad.left} x2={width - pad.right} y1={y(tick)} y2={y(tick)} stroke={CHART.grid} strokeWidth="1" />
            <text
              x={pad.left - 6}
              y={y(tick) + 3.5}
              textAnchor="end"
              fontSize="12"
              fill={CHART.axis}
              fontFamily="var(--font-mono), monospace"
            >
              {pct(tick, top < 0.1 ? 1 : 0)}
            </text>
          </g>
        ))}
        {xTicks.map((index) => (
          <text
            key={dates[index]}
            x={x(index)}
            y={height - 8}
            textAnchor={index === 0 ? "start" : index === lastIndex ? "end" : "middle"}
            fontSize="12"
            fill={CHART.axis}
            fontFamily="var(--font-mono), monospace"
          >
            {shortDate(dates[index])}
          </text>
        ))}
        {lines.map(({ arm, points, average }) => (
          <g key={arm}>
            <path
              d={path(average)}
              data-series="rolling-mean"
              fill="none"
              stroke={ARM_COLOR[arm]}
              strokeWidth="2.5"
              strokeDasharray={arm === "ungrounded" ? "6 4" : undefined}
              strokeLinejoin="round"
            />
            {points.map((point, index) =>
              point.value == null ? null : arm === "grounded" ? (
                <circle key={point.date} cx={x(index)} cy={y(point.value)} r="3" fill={ARM_COLOR[arm]} fillOpacity={0.35}>
                  <title>{`${ARM_LABEL[arm]} ${point.date}: ${pct(point.value)} (n=${point.n})`}</title>
                </circle>
              ) : (
                <rect
                  key={point.date}
                  x={x(index) - 3}
                  y={y(point.value) - 3}
                  width="6"
                  height="6"
                  fill={ARM_COLOR[arm]}
                  fillOpacity={0.35}
                >
                  <title>{`${ARM_LABEL[arm]} ${point.date}: ${pct(point.value)} (n=${point.n})`}</title>
                </rect>
              )
            )}
          </g>
        ))}
        <g aria-hidden pointerEvents="none">
          {playing && <path d={`M${x(current)} ${pad.top}H${x(lastIndex)}v${innerH}H${x(current)}Z`} fill={CHART.surface} opacity=".77" />}
          <path d={`M${x(current)} ${pad.top}v${innerH}`} stroke={CHART.axis} strokeDasharray="3 4" />
          {lines.map(({ arm, points }) => {
            const value = points[current].value;
            return value == null ? null : (
              <path
                key={arm}
                transform={`translate(${x(current)} ${y(value)})`}
                d={arm === "grounded" ? "M-5 0a5 5 0 1 0 10 0a5 5 0 1 0 -10 0" : "M-5 -5h10v10h-10Z"}
                fill={ARM_COLOR[arm]}
                stroke={CHART.surface}
                strokeWidth="2"
              />
            );
          })}
        </g>
      </svg>
      <div className="relative mt-2 flex items-center" style={{ paddingLeft: pad.left - 7, paddingRight: pad.right - 7 }}>
        <input
          type="range"
          aria-label="Replay session"
          aria-valuetext={`${date}, ${daily}`}
          min={0}
          max={lastIndex}
          value={current}
          disabled={lastIndex < 1}
          onChange={(event) => { setPlaying(false); setIndex(event.currentTarget.valueAsNumber); }}
          style={{ "--played": `${lastIndex ? current / lastIndex * 100 : 0}%` } as CSSProperties}
          className="replay-scrubber h-11 min-w-0 flex-1 cursor-pointer accent-brand"
        />
        <button
          type="button"
          aria-label="Reset to first session"
          title="Reset to first session"
          onClick={() => { setPlaying(false); setIndex(0); }}
          className="absolute -left-2 grid h-10 w-10 place-items-center rounded-control text-muted hover:bg-raised hover:text-fg"
        >
          <RotateCcw aria-hidden size={17} />
        </button>
      </div>
      <p className="mt-3 text-14 leading-relaxed text-muted">
        <span className="font-medium text-fg">Line = {ROLLING_DAYS}-day average</span> (trailing {ROLLING_DAYS} session days; it
        starts once {Math.ceil(ROLLING_DAYS / 2)} of them have data). Play or scrub to inspect daily rates and sample sizes.
        Faint dots show daily values. Days with data:{" "}
        {lines.map((m, i) => (
          <span key={m.arm}>
            {i > 0 ? ", " : ""}
            {ARM_LABEL[m.arm].toLowerCase()} {m.days}/{dates.length}
          </span>
        ))}
        . The forest plot pools all days.
      </p>
    </div>
  );
}
