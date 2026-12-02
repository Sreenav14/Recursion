import { ArrowRight } from "lucide-react";
import { useCampaigns } from "../../api/queries";
import { Link } from "../../lib/router";
import type { ProjectScope } from "../../lib/types";
import { ArtifactsTab } from "./ArtifactsTab";
import { buttonClass } from "../../components/ui/Button";
import { EmptyState } from "../../components/ui/EmptyState";
import { ProblemNotice } from "../../components/ui/Notice";
import { SkeletonRows } from "../../components/ui/Skeleton";
import { OutcomeChip, StatusChip } from "../../components/ui/Status";

/**
 * Project Reports (handoff §5: reports + evidence). Two honest parts:
 *  - Published campaign reports: a campaign's immutable report exists
 *    only after completion, so this lists the project's COMPLETED
 *    campaigns from the real list endpoint and links to each report.
 *  - Evidence artifacts: the project's registered artifacts
 *    (ArtifactsTab), with hash-verified downloads.
 * There is no cross-project report endpoint in the contract, and none
 * is invented here.
 */
export function ReportsTab({ scope, durable = false, archived = false }: {
  scope: ProjectScope; durable?: boolean; archived?: boolean;
}) {
  const campaigns = useCampaigns(scope);
  const completed = (campaigns.data?.items ?? []).filter(
    (c) => c.status === "completed" && (!durable || c.verification_status === "independently_evaluated"),
  );

  return (
    <div className="grid gap-8">
      <section aria-label="Published campaign reports" className="grid gap-3">
        <h2 className="text-[15px] font-semibold">Published campaign reports</h2>
        {campaigns.isPending ? (
          <SkeletonRows rows={2} />
        ) : campaigns.isError ? (
          <ProblemNotice error={campaigns.error} />
        ) : completed.length === 0 ? (
          <EmptyState
            title="No reports yet"
            description={durable
              ? "Independently evaluated campaigns publish their outcome, reproducibility details and settled spend."
              : "Completed development campaigns publish their outcome, split scores and selected configuration."}
          />
        ) : (
          completed.map((campaign) => (
            <div
              key={campaign.id}
              className="flex flex-wrap items-center gap-3 rounded-lg border border-line bg-panel px-4 py-3.5"
            >
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium">{campaign.objective}</p>
                <p className="tnum truncate font-mono text-[11px] text-subtle">{campaign.id}</p>
              </div>
              <StatusChip status={campaign.status} />
              {campaign.outcome ? <OutcomeChip outcome={campaign.outcome}
                independentlyEvaluated={campaign.verification_status === "independently_evaluated"} /> : null}
              <Link
                to={`/w/${scope.workspaceId}/p/${scope.projectId}/c/${campaign.id}?tab=report`}
               className={buttonClass()}>Read report <ArrowRight size={15} aria-hidden /></Link>
            </div>
          ))
        )}
      </section>
      <ArtifactsTab scope={scope} archived={archived} />
    </div>
  );
}
