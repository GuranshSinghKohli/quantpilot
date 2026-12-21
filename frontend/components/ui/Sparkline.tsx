export interface SparkSeries {
  values: (number | null)[];
  color: string;
  dashed?: boolean;
}

/** Inline trend. Gaps stay gaps; the y range starts at 0 so arms are comparable. */
export function Sparkline({
  series,
  label,
  height = 40,
  max,
}: {
  series: SparkSeries[];
  label: string;
  height?: number;
  max?: number;
}) {
  const all = series.flatMap((s) => s.values).filter((v): v is number => v != null);
  const top = max ?? Math.max(1e-9, ...all);
  const length = Math.max(...series.map((s) => s.values.length), 2);
  const x = (i: number) => (i / (length - 1)) * 100;
  const y = (v: number) => height - 2 - (v / top) * (height - 4);

  function path(values: (number | null)[]) {
    let d = "";
    let open = false;
    values.forEach((value, index) => {
      if (value == null) {
        open = false;
        return;
      }
      d += `${open ? "L" : "M"}${x(index).toFixed(2)},${y(value).toFixed(2)}`;
      open = true;
    });
    return d;
  }

  return (
    <svg
      role="img"
      aria-label={label}
      viewBox={`0 0 100 ${height}`}
      preserveAspectRatio="none"
      className="block w-full"
      style={{ height }}
    >
      <line x1="0" x2="100" y1={height - 2} y2={height - 2} stroke="rgba(255,255,255,0.08)" vectorEffect="non-scaling-stroke" />
      {series.map((s, index) => (
        <path
          key={index}
          d={path(s.values)}
          fill="none"
          stroke={s.color}
          strokeWidth={1.75}
          strokeDasharray={s.dashed ? "4 3" : undefined}
          strokeLinejoin="round"
          strokeLinecap="round"
          vectorEffect="non-scaling-stroke"
        />
      ))}
    </svg>
  );
}
