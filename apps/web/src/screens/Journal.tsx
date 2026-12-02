import { ArrowRight } from "lucide-react";
import { useCampaignsAcrossWorkspaces } from "../api/queries";
import { formatMicros } from "../lib/budget";
import { Link } from "../lib/router";
import { buttonClass } from "../components/ui/Button";
import { EmptyState } from "../components/ui/EmptyState";
import { ProblemNotice } from "../components/ui/Notice";
import { SkeletonRows } from "../components/ui/Skeleton";
import { OutcomeChip, StatusChip } from "../components/ui/Status";

/**
 * Journal (handbook ch.06 §1): the chronological research record,
 * composed from the authorized scoped campaign lists — there is no
 * global journal endpoint in the contract. Bounded to the first page
 * of projects per workspace and campaigns per project; the copy says
 * so rather than implying a complete archive.
 */
export function JournalScreen() {
  const across = useCampaignsAcrossWorkspaces();
  const entries = [...(across.data ?? [])].sort((a, b) =>
    (Date.parse(b.campaign.created_at ?? "") || 0) - (Date.parse(a.campaign.created_at ?? "") || 0),
  );

  return (
    <div className="grid gap-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Journal</h1>
        <p className="mt-1 max-w-prose text-sm text-muted">
          Campaigns across your workspaces, newest first.
        </p>
      </div>
      {across.isPending ? (
        <SkeletonRows rows={4} />
      ) : across.isError ? (
        <ProblemNotice error={across.error} />
      ) : entries.length === 0 ? (
        <EmptyState
          title="The journal is empty"
          description="No campaigns exist in your workspaces yet. Create a campaign draft inside a project and it will be recorded here."
        />
      ) : (
        <ol className="grid gap-3">
          {entries.map(({ scope, campaign }) => (
            <li
              key={campaign.id}
              className="flex flex-wrap items-center gap-3 rounded-lg border border-line bg-panel px-4 py-3.5"
            >
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium">{campaign.objective}</p>
                <p className="truncate text-sm text-muted">{campaign.hypothesis}</p>
                <p className="tnum truncate font-mono text-[11px] text-subtle">
                  {campaign.created_at ? new Date(campaign.created_at).toLocaleString() : campaign.id} · cap {formatMicros(campaign.budget_limit_micros)} ·{" "}
                  {campaign.event_sequence} events
                </p>
              </div>
              <StatusChip status={campaign.status} />
              {campaign.outcome ? <OutcomeChip outcome={campaign.outcome} /> : null}
              <Link to={`/w/${scope.workspaceId}/p/${scope.projectId}/c/${campaign.id}`} className={buttonClass()}>Open <ArrowRight size={15} aria-hidden /></Link>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
