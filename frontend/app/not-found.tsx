import AppShell from "@/components/shell/AppShell";
import { ButtonLink } from "@/components/ui/Button";

export const metadata = { title: "Page not found · QuantPilot", robots: { index: false } };

export default function NotFound() {
  return (
    <AppShell title="Page not found">
      <div className="mx-auto max-w-xl py-12 sm:py-24">
        <p className="num text-16 font-medium text-brand">404</p>
        <h1 className="mt-3 text-3xl font-semibold tracking-tight text-fg">Page not found</h1>
        <p className="mt-4 text-16 leading-relaxed text-muted">
          This QuantPilot link may be out of date. Return to the project overview or explore the paired agent results.
        </p>
        <div className="mt-7 flex flex-wrap gap-3">
          <ButtonLink href="/" variant="primary">Back to Overview</ButtonLink>
          <ButtonLink href="/lab">Open the Eval Lab</ButtonLink>
        </div>
      </div>
    </AppShell>
  );
}
