import { ArrowRight } from "lucide-react";
import { useCampaignsAcrossWorkspaces, useMe } from "../api/queries";
import { formatMicros } from "../lib/budget";
import { Link } from "../lib/router";
import { Button, buttonClass } from "../components/ui/Button";
import { EmptyState } from "../components/ui/EmptyState";
import { ProblemNotice } from "../components/ui/Notice";
import { SkeletonRows } from "../components/ui/Skeleton";
import { OutcomeChip, StatusChip } from "../components/ui/Status";

// Journal uses the authorized campaign list, not a global event stream.
function recordedDate(value?: string | null) {
  const timestamp = Date.parse(value ?? "");
  return Number.isFinite(timestamp) ? timestamp : Number.NEGATIVE_INFINITY;
}

export function JournalScreen() {
  const me = useMe();
  const across = useCampaignsAcrossWorkspaces();
  const entries = [...(across.data ?? [])].sort((a, b) =>
    recordedDate(b.campaign.created_at) - recordedDate(a.campaign.created_at),
  );

  return (
    <div className="grid gap-6">
      <header className="border-b border-line pb-4">
        <p className="text-xs font-medium text-muted">Research history</p>
        <h1 className="workspace-title">Journal</h1>
        <p className="mt-1 max-w-prose text-sm text-muted">
          Campaigns you can access, newest first. Open a campaign for its full record.
        </p>
      </header>
      {me.isError ? (
        <section aria-label="Session unavailable" className="grid gap-3">
          <ProblemNotice error={me.error} />
          <Button className="w-fit" disabled={me.isFetching} onClick={() => void me.refetch()}>Retry session check</Button>
        </section>
      ) : across.isPending ? (
        <div role="status" className="grid gap-2">
          <p className="text-sm text-muted">Loading campaign history</p>
          <SkeletonRows rows={4} />
        </div>
      ) : across.isError ? (
        <section aria-label="Campaign history unavailable" className="grid gap-3">
          <ProblemNotice error={across.error} />
          <Button className="w-fit" disabled={across.isFetching} onClick={() => void across.refetch()}>Retry campaign history</Button>
        </section>
      ) : entries.length === 0 ? (
        <EmptyState
          title="The journal is empty"
          description="No campaigns are available in this view. Create a campaign draft inside a project to start its record."
        />
      ) : (
        <ol aria-label="Campaign history" className="divide-y divide-line border-b border-line">
          {entries.map(({ scope, campaign }) => {
            const created = recordedDate(campaign.created_at);
            const path = [scope.workspaceId, scope.projectId, campaign.id].map(encodeURIComponent);
            return (
              <li key={path.join("/")} className="grid gap-2 py-4 sm:grid-cols-[8rem_minmax(0,1fr)] sm:gap-4">
                <div className="pt-0.5 text-xs text-muted">
                  {Number.isFinite(created)
                    ? <time dateTime={new Date(created).toISOString()}>{new Date(created).toLocaleString()}</time>
                    : "Creation date not recorded"}
                </div>
                <div className="min-w-0">
                  <div className="flex flex-wrap items-start gap-x-3 gap-y-2">
                    <h2 className="min-w-0 break-words text-sm font-semibold">{campaign.objective}</h2>
                    <div className="flex flex-wrap gap-1">
                      <StatusChip status={campaign.status} />
                      {campaign.outcome ? <OutcomeChip outcome={campaign.outcome} /> : null}
                    </div>
                  </div>
                  {campaign.hypothesis && <p className="mt-1 break-words text-sm text-muted">{campaign.hypothesis}</p>}
                  <dl className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
                    <div className="flex gap-1"><dt>Budget cap:</dt><dd className="tnum">{formatMicros(campaign.budget_limit_micros)}</dd></div>
                    <div className="flex gap-1"><dt>Recorded events:</dt><dd className="tnum">{campaign.event_sequence}</dd></div>
                  </dl>
                  <Link to={`/w/${path[0]}/p/${path[1]}/c/${path[2]}`}
                    className={buttonClass("ghost", "mt-1 min-h-11")}
                    aria-label={`Open campaign: ${campaign.objective}`}>Open campaign <ArrowRight size={15} aria-hidden /></Link>
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}
