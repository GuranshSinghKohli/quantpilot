"use client";

import { useEffect, useRef, useState } from "react";
import { ROLLING_DAYS, metricLabel, niceMax, pct, rollingMean, type Arm, type DailySeries } from "@/lib/lab";
import { ARM_COLOR, ARM_LABEL, ARMS, CHART } from "./palette";

function useWidth(initial: number) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(initial);
  useEffect(() => {
    const node = ref.current;
    if (!node || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(280, entry.contentRect.width)));
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  return [ref, width] as const;
}

function shortDate(iso: string): string {
  const [, month, day] = iso.split("-");
  return `${Number(month)}/${Number(day)}`;
}

export default function TrendChart({ series, metric }: { series: DailySeries[]; metric: string }) {
  const [ref, width] = useWidth(720);
  const lines = ARMS.map((arm) => ({ arm, line: series.find((s) => s.arm === arm) })).filter(
    (item): item is { arm: Arm; line: DailySeries } => !!item.line
  );
  const dates = lines[0]?.line.points.map((p) => p.date) ?? [];
  const values = lines.flatMap(({ line }) => line.points.map((p) => p.value));
  const top = niceMax(values);
  const compact = width < 520;
  const height = compact ? 240 : 300;
  const pad = { left: compact ? 40 : 48, right: 12, top: 12, bottom: 28 };
  const innerW = width - pad.left - pad.right;
  const innerH = height - pad.top - pad.bottom;
  const x = (index: number) => pad.left + (dates.length <= 1 ? innerW / 2 : (index / (dates.length - 1)) * innerW);
  const y = (value: number) => pad.top + innerH - (value / top) * innerH;
  const yTicks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * top);
  const every = Math.max(1, Math.ceil(dates.length / (compact ? 4 : 8)));
  const xTicks = dates.map((_, index) => index).filter((index) => index % every === 0);
  const lastIndex = dates.length - 1;
  if (lastIndex > 0 && xTicks[xTicks.length - 1] !== lastIndex) {
    if (lastIndex - xTicks[xTicks.length - 1] < every * 0.75) xTicks.pop();
    xTicks.push(lastIndex);
  }

  function path(line: DailySeries): string {
    let d = "";
    let open = false;
    rollingMean(line.points.map((point) => point.value)).forEach((value, index) => {
      if (value == null) {
        open = false;
        return;
      }
      d += `${open ? "L" : "M"}${x(index).toFixed(1)},${y(value).toFixed(1)}`;
      open = true;
    });
    return d;
  }

  const means = lines.map(({ arm, line }) => {
    const defined = line.points.filter((p) => p.value != null);
    return { arm, days: defined.length, of: line.points.length };
  });

  return (
    <div ref={ref} className="w-full" data-testid="trend-chart" data-chart="trend" data-metric={metric}>
      <svg
        width={width}
        height={height}
        role="img"
        aria-label={`${metricLabel(metric)}, ${ROLLING_DAYS}-day average with daily values, grounded and ungrounded, ${dates[0] ?? ""} to ${dates[dates.length - 1] ?? ""}`}
        className="block max-w-full"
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
        {lines.map(({ arm, line }) => (
          <g key={arm}>
            <path
              d={path(line)}
              data-series="rolling-mean"
              fill="none"
              stroke={ARM_COLOR[arm]}
              strokeWidth="2.5"
              strokeDasharray={arm === "ungrounded" ? "6 4" : undefined}
              strokeLinejoin="round"
            />
            {line.points.map((point, index) =>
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
      </svg>
      <p className="mt-3 text-14 leading-relaxed text-muted">
        <span className="font-medium text-fg">Line = {ROLLING_DAYS}-day average</span> (trailing {ROLLING_DAYS} session days; it
        starts once {Math.ceil(ROLLING_DAYS / 2)} of them have data). Faint dots are the daily values; hover one for its rate
        and n. Days with data:{" "}
        {means.map((m, i) => (
          <span key={m.arm}>
            {i > 0 ? ", " : ""}
            {ARM_LABEL[m.arm].toLowerCase()} {m.days}/{m.of}
          </span>
        ))}
        . The forest plot pools all days.
      </p>
    </div>
  );
}
