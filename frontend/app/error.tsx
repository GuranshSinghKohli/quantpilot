"use client";

export default function Error({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-bg px-8 py-16 text-fg">
      <h2 className="text-28 font-semibold">Something went wrong</h2>
      <p className="mt-3 max-w-md text-center text-14 text-muted">{error.message || "An unexpected error occurred."}</p>
      <button
        type="button"
        onClick={() => reset()}
        className="mt-6 inline-flex min-h-10 items-center rounded-control bg-brand px-4 text-14 font-medium text-brand-ink transition-colors duration-fast hover:bg-brand-hover"
      >
        Try again
      </button>
    </div>
  );
}
