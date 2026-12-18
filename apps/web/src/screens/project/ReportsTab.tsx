import { ArrowRight } from "lucide-react";
import { useCampaigns } from "../../api/queries";
import { Link } from "../../lib/router";
import type { ProjectScope } from "../../lib/types";
import { ArtifactsTab } from "./ArtifactsTab";
import { Button, buttonClass } from "../../components/ui/Button";
import { EmptyState } from "../../components/ui/EmptyState";
import { ProblemNotice } from "../../components/ui/Notice";
import { SkeletonRows } from "../../components/ui/Skeleton";
import { OutcomeChip } from "../../components/ui/Status";

export function ReportsTab({ scope, durable = false, archived = false }: {
  scope: ProjectScope; durable?: boolean; archived?: boolean;
}) {
  const campaigns = useCampaigns(scope);
  const completed = (campaigns.data?.items ?? []).filter(
    (c) => c.status === "completed" && (!durable || c.verification_status === "independently_evaluated"),
  );

  return (
    <div className="grid gap-8">
      {durable && <section aria-label="Research reports" className="grid min-w-0 gap-2">
        <h2 className="studio-heading">Research reports</h2>
        <p className="text-sm text-muted">Open a saved plan and choose Outputs to inspect the report, evidence and files available for that revision.</p>
        <Link className="inline-flex min-h-10 w-fit items-center gap-2 text-sm font-semibold text-brand underline underline-offset-4"
          to={`/w/${encodeURIComponent(scope.workspaceId)}/p/${encodeURIComponent(scope.projectId)}`}>
          Browse research plans <ArrowRight size={15} aria-hidden />
        </Link>
      </section>}
      <section aria-label="Campaign reports" className="studio-panel grid gap-3 p-4 sm:p-5">
        <h2 className="text-[15px] font-semibold">Retrieval campaign reports</h2>
        <p className="text-sm text-muted">Open a completed campaign to see its decision and check whether its report is ready to download.</p>
        {campaigns.isPending ? (
          <SkeletonRows rows={2} />
        ) : campaigns.isError ? (
          <div className="grid justify-items-start gap-3">
            <ProblemNotice error={campaigns.error} />
            <Button disabled={campaigns.isFetching} onClick={() => void campaigns.refetch()}>Retry reports</Button>
          </div>
        ) : completed.length === 0 ? (
          <EmptyState
            title="No campaigns ready for report review"
            description={durable
              ? "Independently evaluated campaigns publish their outcome, reproducibility details and settled spend."
              : "Completed development campaigns publish their outcome, split scores and selected configuration."}
          />
        ) : (
          <ul className="divide-y divide-line border-y border-line">
            {completed.map((campaign) => (
              <li key={campaign.id} className="grid gap-3 py-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center">
                <div className="min-w-0">
                  <h3 className="break-words text-sm font-semibold">{campaign.objective}</h3>
                  <div className="mt-1 flex flex-wrap items-center gap-2">
                    {campaign.outcome && <OutcomeChip outcome={campaign.outcome}
                      independentlyEvaluated={campaign.verification_status === "independently_evaluated"} />}
                    <p className="text-xs text-muted">{campaign.verification_status === "independently_evaluated"
                      ? "Independently evaluated" : "Independent evaluation not recorded"}</p>
                  </div>
                </div>
                <Link to={`/w/${encodeURIComponent(scope.workspaceId)}/p/${encodeURIComponent(scope.projectId)}/c/${encodeURIComponent(campaign.id)}?tab=report`}
                  className={buttonClass("ghost", "min-h-11 justify-self-start")}
                  aria-label={`Open report: ${campaign.objective}`}>
                  Open report <ArrowRight size={15} aria-hidden />
                </Link>
              </li>
            ))}
          </ul>
        )}
      </section>
      <ArtifactsTab scope={scope} archived={archived} />
    </div>
  );
}
