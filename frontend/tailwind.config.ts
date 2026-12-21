import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      screens: {
        desk: "880px",
      },
      colors: {
        bg: "rgb(var(--qp-bg) / <alpha-value>)",
        surface: "rgb(var(--qp-surface) / <alpha-value>)",
        raised: "rgb(var(--qp-raised) / <alpha-value>)",
        line: "rgb(var(--qp-border) / <alpha-value>)",
        "line-strong": "rgb(var(--qp-border-strong) / <alpha-value>)",
        fg: "rgb(var(--qp-text) / <alpha-value>)",
        muted: "rgb(var(--qp-muted) / <alpha-value>)",
        brand: {
          DEFAULT: "rgb(var(--qp-accent) / <alpha-value>)",
          hover: "rgb(var(--qp-accent-hover) / <alpha-value>)",
          ink: "rgb(var(--qp-accent-ink) / <alpha-value>)",
        },
        positive: "rgb(var(--qp-positive) / <alpha-value>)",
        negative: "rgb(var(--qp-negative) / <alpha-value>)",
        warn: "rgb(var(--qp-warn) / <alpha-value>)",
        // Legacy desk names, mapped onto the same tokens.
        letterbox: "rgb(var(--qp-bg) / <alpha-value>)",
        panel: "rgb(var(--qp-surface) / <alpha-value>)",
        hud: {
          DEFAULT: "rgb(var(--qp-border) / <alpha-value>)",
          deep: "rgb(var(--qp-raised) / <alpha-value>)",
          line: "rgb(var(--qp-border) / <alpha-value>)",
        },
        osd: "rgb(var(--qp-text) / <alpha-value>)",
        readout: "rgb(var(--qp-muted) / <alpha-value>)",
        "lab-muted": "rgb(var(--qp-muted) / <alpha-value>)",
        caution: {
          DEFAULT: "rgb(var(--qp-accent) / <alpha-value>)",
          deep: "rgb(var(--qp-accent-hover) / <alpha-value>)",
          50: "rgb(var(--qp-negative) / 0.08)",
          100: "rgb(var(--qp-accent) / 0.08)",
          200: "rgb(var(--qp-accent) / <alpha-value>)",
          300: "rgb(var(--qp-accent) / <alpha-value>)",
          400: "rgb(var(--qp-accent) / <alpha-value>)",
          500: "rgb(var(--qp-accent) / <alpha-value>)",
          600: "rgb(var(--qp-accent-hover) / <alpha-value>)",
        },
        accent: "rgb(var(--qp-accent) / <alpha-value>)",
        magenta: "rgb(var(--qp-warn) / <alpha-value>)",
        cyan: "rgb(var(--qp-accent) / <alpha-value>)",
        up: "rgb(var(--qp-positive) / <alpha-value>)",
        down: "rgb(var(--qp-negative) / <alpha-value>)",
        emerald: { 400: "rgb(var(--qp-positive) / <alpha-value>)", 500: "rgb(var(--qp-positive) / <alpha-value>)" },
        green: { 400: "rgb(var(--qp-positive) / <alpha-value>)", 500: "rgb(var(--qp-positive) / <alpha-value>)" },
        red: {
          200: "rgb(var(--qp-negative) / <alpha-value>)",
          300: "rgb(var(--qp-negative) / <alpha-value>)",
          400: "rgb(var(--qp-negative) / <alpha-value>)",
          500: "rgb(var(--qp-negative) / <alpha-value>)",
        },
        amber: { 400: "rgb(var(--qp-warn) / <alpha-value>)", 500: "rgb(var(--qp-warn) / <alpha-value>)" },
      },
      fontFamily: {
        display: ["var(--font-sans)", "Inter", "system-ui", "sans-serif"],
        sans: ["var(--font-sans)", "Inter", "system-ui", "sans-serif"],
        mono: ["var(--font-mono)", "JetBrains Mono", "ui-monospace", "monospace"],
        serif: ["var(--font-sans)", "Inter", "system-ui", "sans-serif"],
      },
      fontSize: {
        tick: ["0.75rem", { lineHeight: "1rem" }],
        "14": ["0.875rem", { lineHeight: "1.25rem" }],
        "15": ["0.9375rem", { lineHeight: "1.5rem" }],
        "16": ["1rem", { lineHeight: "1.5rem" }],
        "20": ["1.25rem", { lineHeight: "1.75rem", letterSpacing: "-0.01em" }],
        "28": ["1.75rem", { lineHeight: "2.125rem", letterSpacing: "-0.02em" }],
        "40": ["2.5rem", { lineHeight: "2.875rem", letterSpacing: "-0.025em" }],
      },
      maxWidth: {
        content: "1200px",
      },
      transitionDuration: {
        fast: "150ms",
        base: "200ms",
      },
      borderRadius: {
        control: "10px",
        card: "12px",
        pill: "9999px",
      },
      boxShadow: {
        subtle: "0 1px 2px rgb(var(--qp-shadow) / 0.06)",
        pop: "0 8px 24px -8px rgb(var(--qp-shadow) / 0.18), 0 2px 6px rgb(var(--qp-shadow) / 0.08)",
        neon: "none",
        "neon-lg": "none",
        magenta: "none",
        cyan: "none",
      },
      letterSpacing: {
        osd: "0",
        readout: "0",
      },
      keyframes: {
        "bar-fill": {
          from: { transform: "scaleX(0)" },
          to: { transform: "scaleX(1)" },
        },
        "tape-run": {
          from: { transform: "translateX(0)" },
          to: { transform: "translateX(-50%)" },
        },
        "rec-blink": {
          "0%, 100%": { opacity: "1" },
          "50%": { opacity: "0" },
        },
        blink: {
          "50%": { opacity: "0" },
        },
      },
      animation: {
        "bar-fill": "bar-fill 0.7s cubic-bezier(0.4, 0, 0.2, 1) both",
        "tape-run": "tape-run 28s linear infinite",
        "rec-blink": "blink 1s step-end infinite",
        blink: "blink 1s step-end infinite",
      },
    },
  },
  plugins: [],
};

export default config;
