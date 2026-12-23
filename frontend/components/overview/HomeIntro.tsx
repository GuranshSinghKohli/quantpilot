"use client";

import { ArrowRight, RotateCcw } from "lucide-react";
import { useEffect, useRef } from "react";

const SEEN = "qp-intro-seen";
// Only a direct home load runs this parser-inserted script. Leave the page
// visible if storage, scripting or motion is unavailable.
const prepare = `try {
  if (!location.hash && matchMedia("(prefers-reduced-motion: no-preference)").matches &&
      !sessionStorage.getItem("${SEEN}")) {
    sessionStorage.setItem("${SEEN}", "1");
    document.documentElement.dataset.qpIntro = "open";
  }
} catch {}`;

/** Two families of curves converge on the same horizon as the atlas. */
export function Horizon({ id }: { id: string }) {
  return (
    <svg aria-hidden className="qp-horizon" viewBox="0 0 1440 440" preserveAspectRatio="none" fill="none" stroke="currentColor">
      <defs>
        <g id={id}>
          {Array.from({ length: 37 }, (_, i) => (
            <path key={i} opacity={0.15 + i / 65} strokeWidth={i % 9 === 0 ? 1.6 : 0.85}
              d={`M-60 ${40 + 6*i} C190 ${-90 + 10*i} 330 ${385 - 6*i} 625 ${228 + 2*i}
                  S1070 ${-45 + 9*i} 1500 ${230 - 5*i}`} />
          ))}
        </g>
      </defs>
      <g className="qp-swell">
        <use href={`#${id}`} />
        <use href={`#${id}`} transform="translate(1440 50) scale(-1 1.15)" opacity=".62" />
      </g>
      <path d="M-20 270 C315 46 440 398 799 241 S1250 46 1460 165" strokeWidth="3" strokeDasharray="0 13" strokeLinecap="round" opacity=".7" />
    </svg>
  );
}

function OrbitMark() {
  return (
    <svg className="qp-orbit" aria-hidden viewBox="-120 -100 240 200" fill="none" stroke="currentColor">
      <g className="qp-orbits">
        {[0, 60, 120].map((angle) => (
          <g key={angle} transform={`rotate(${angle - 18})`}>
            <ellipse rx="102" ry="46" opacity=".45" strokeWidth=".9" />
            <circle cx="102" r="4" fill="currentColor" />
            <circle cx="-102" r="3" fill="rgb(var(--qp-bg))" />
          </g>
        ))}
      </g>
      <circle r="81" strokeDasharray="1 6" strokeLinecap="round" opacity=".6" />
      <g className="qp-monogram" strokeWidth="8" strokeLinecap="round">
        <circle cx="-3" cy="-3" r="32" pathLength="1" fill="rgb(var(--qp-bg))" />
        <path d="M-29 16 -3 -3 24 -22 M-3 -3 35 35" pathLength="1" />
        <circle cx="-3" cy="-3" r="7" fill="currentColor" stroke="none" />
      </g>
    </svg>
  );
}

export default function HomeIntro() {
  const skip = useRef<HTMLButtonElement>(null);
  const replay = useRef<HTMLButtonElement>(null);

  function dismiss() {
    const root = document.documentElement;
    const manual = root.dataset.qpIntro === "replay";
    delete root.dataset.qpIntro;
    if (manual) replay.current?.focus({ preventScroll: true });
    else if (document.activeElement === skip.current) document.getElementById("main")?.focus({ preventScroll: true });
  }

  useEffect(() => {
    const root = document.documentElement;
    const overlay = skip.current;
    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    function interrupt() {
      if (root.dataset.qpIntro) dismiss();
    }
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape" || event.key === "Tab") interrupt();
    }
    // CSS can finish before React hydrates on a slow connection.
    if (root.dataset.qpIntro && overlay && getComputedStyle(overlay).visibility === "hidden") dismiss();
    window.addEventListener("keydown", onKey);
    window.addEventListener("wheel", interrupt, { passive: true });
    window.addEventListener("hashchange", interrupt);
    motion.addEventListener("change", interrupt);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("wheel", interrupt);
      window.removeEventListener("hashchange", interrupt);
      motion.removeEventListener("change", interrupt);
      // Strict Mode re-runs mount effects without detaching the element.
      if (!overlay?.isConnected) delete root.dataset.qpIntro;
    };
  }, []);

  return (
    <>
      <script dangerouslySetInnerHTML={{ __html: prepare }} />
      <button
        ref={replay}
        type="button"
        aria-label="Replay intro"
        title="Replay intro"
        className="qp-replay-intro hidden h-11 items-center justify-center gap-2 rounded-control px-2 text-14 text-muted hover:bg-raised hover:text-fg"
        onClick={() => {
          document.documentElement.dataset.qpIntro = "replay";
          skip.current?.focus({ preventScroll: true });
        }}
      >
        <RotateCcw size={16} aria-hidden />
        <span className="hidden lg:inline">Replay intro</span>
      </button>
      <button
        ref={skip}
        type="button"
        className="qp-intro"
        aria-label="Skip intro"
        onClick={dismiss}
        onAnimationEnd={(event) => { if (event.target === event.currentTarget) dismiss(); }}
      >
        <Horizon id="qp-intro-waves" />
        <span className="qp-intro-lockup" aria-hidden>
          <OrbitMark />
          <span className="qp-intro-word">QuantPilot</span>
          <span className="qp-intro-subtitle">From market events to verified research.</span>
        </span>
        <span className="qp-skip">
          Skip intro <ArrowRight aria-hidden size={17} />
        </span>
      </button>
    </>
  );
}
