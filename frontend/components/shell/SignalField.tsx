import { memo } from "react";

// A family of engraved contours, not a chart. Each route uses a different
// projection of the same paired paths. No random coordinates or animation loop.
type Scene = "lab" | "research";

function contour(scene: Scene, t: number) {
  const x = Math.round(92 * t);
  const y = Math.round(55 * t);
  switch (scene) {
    case "lab":
      return `M 8 ${189+y} C 123 ${287-y} 139 ${10+y} 248 ${78+y}
        S 350 ${278-y} 472 ${114-y}
        M 8 ${106-y} C 122 ${-5+y} 148 ${294-y} 251 ${232-y}
        S 363 ${17+y} 472 ${195+y}`;
    case "research":
      return `M ${238+x} ${32+y} C ${70+x} ${20-y} ${46+x} ${262-y} ${231-x} ${276-y}
        S ${414-x} ${44+y} ${238+x} ${32+y} Z`;
  }
}

const nodes = [[57, 163], [148, 77], [300, 44], [411, 110], [380, 210], [237, 268], [108, 245]];

export const SignalField = memo(function SignalField({ scene }: { scene: Scene }) {
  return (
    <div className={`signal-field signal-${scene}`} aria-hidden="true">
      <svg viewBox="0 0 480 310" fill="none" stroke="currentColor" focusable="false">
        <g strokeWidth=".8" opacity=".45">
          <ellipse cx="240" cy="156" rx="231" ry="90" transform="rotate(-19 240 156)" strokeDasharray="2 5" />
          <ellipse cx="240" cy="156" rx="215" ry="109" transform="rotate(25 240 156)" />
          <path d="M57 163 148 77 300 44 411 110 380 210 237 268 108 245Z M148 77 380 210 M108 245 300 44" strokeDasharray="3 5" />
        </g>
        <g className="signal-weave" data-hero-motion strokeWidth="1.15">
          {Array.from({ length: 32 }, (_, i) => (
            <path key={i} d={contour(scene, i / 31)} opacity={0.35 + i / 58} />
          ))}
          <path className="signal-trace" d={contour(scene, 0.52)} pathLength="100" strokeWidth="3" strokeLinecap="round" />
        </g>
        {nodes.map(([cx, cy], i) => (
          <g key={cx} transform={`translate(${cx} ${cy})`}>
            <circle r={i % 2 ? 5 : 3} fill="rgb(var(--qp-bg))" strokeWidth="1.5" />
            {i % 2 === 1 && <circle r="2" fill="currentColor" stroke="none" />}
          </g>
        ))}
      </svg>
    </div>
  );
});
