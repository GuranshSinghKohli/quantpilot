"use client";

/* Replaces the root layout, so globals.css is not loaded: plain inline styles in the light theme. */
export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <html lang="en">
      <body
        style={{
          margin: 0,
          minHeight: "100vh",
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "center",
          background: "#FAFAF9",
          color: "#1C1917",
          fontFamily: "Inter, system-ui, sans-serif",
        }}
      >
        <h2 style={{ fontSize: "1.75rem", fontWeight: 600, letterSpacing: "-0.02em", margin: 0 }}>Something went wrong</h2>
        <p style={{ color: "#6B6760", marginTop: "0.75rem" }}>{error.message}</p>
        <button
          type="button"
          onClick={() => reset()}
          style={{
            marginTop: "1.5rem",
            padding: "0.6rem 1rem",
            border: 0,
            borderRadius: 10,
            background: "#3B5BDB",
            color: "#FFFFFF",
            fontWeight: 500,
            cursor: "pointer",
          }}
        >
          Try again
        </button>
      </body>
    </html>
  );
}
