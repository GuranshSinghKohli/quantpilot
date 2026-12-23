import { Callout } from "@/components/ui/Callout";
import { proposalMix, type HallucinationHeadline, type LabSnapshot } from "@/lib/lab";

export function HeadlineDisclosures({
  snapshot,
  headline,
  className,
}: {
  snapshot: LabSnapshot;
  headline: HallucinationHeadline;
  className?: string;
}) {
  return (
    <Callout title="Read this carefully" className={className}>
      <ul className="list-disc space-y-1.5 pl-4">
        <li>{proposalMix(snapshot, headline)}</li>
        <li>We chose the per-sell metric after the run.</li>
        <li>
          <code className="break-words">sell_not_held</code> counts only the first rejection reason. An earlier check
          can mask a sell of an unheld stock.
        </li>
        <li>
          {/* The accepted path count comes from the eval-v3 order audit, not the aggregate snapshot. */}
          Only 12 accepted orders used graph paths across both models. This measures the grounded setup, not graph
          reasoning. The eval-v3 returns leak let ungrounded twins see returns for tickers reached through hidden paths.
        </li>
      </ul>
    </Callout>
  );
}
