import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { refreshAfterMutation, useInboxApprovals, useMe } from "../api/queries";
import { useSession } from "../api/session";
import { Button, buttonClass } from "../components/ui/Button";
import { Dialog } from "../components/ui/Dialog";
import { EmptyState } from "../components/ui/EmptyState";
import { Notice, ProblemNotice } from "../components/ui/Notice";
import { SkeletonRows } from "../components/ui/Skeleton";
import { formatMicrosExact } from "../lib/budget";
import { useIdempotentAction } from "../lib/idempotency";
import { ApiError } from "../lib/problem";
import { Link } from "../lib/router";
import type { BudgetDecision } from "../lib/types";

type ApprovalItem = ReturnType<typeof useInboxApprovals>["items"][number];

function BudgetChange({ approval }: { approval: ApprovalItem["approval"] }) {
  return (
    <dl className="flex flex-wrap gap-x-6 gap-y-2 text-xs">
      <div><dt className="text-muted">Current cap</dt><dd className="tnum font-semibold">{formatMicrosExact(approval.base_budget_limit_micros)}</dd></div>
      <div><dt className="text-muted">Requested cap</dt><dd className="tnum font-semibold">{formatMicrosExact(approval.proposed_budget_limit_micros)}</dd></div>
    </dl>
  );
}

export function InboxScreen() {
  const inbox = useInboxApprovals();
  const me = useMe();
  const { client } = useSession();
  const queryClient = useQueryClient();
  const action = useIdempotentAction();
  const [selection, setSelection] = useState<{ item: ApprovalItem; decision: BudgetDecision } | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const decide = useMutation({
    mutationFn: ({ item, decision }: NonNullable<typeof selection>) => action.run(
      `approval:${item.scope.campaignId}:${item.approval.id}:${item.approval.action_sha256}:${decision}`,
      (key) => client.decideBudgetApproval(item.scope, item.approval, decision, key),
    ),
    onSuccess: (result, { item }) => {
      setSelection(null);
      setFeedback(result.status === "approved" ? "Budget increase approved." : "Budget increase denied.");
      const { workspaceId, projectId, campaignId } = item.scope;
      void refreshAfterMutation(queryClient, ["campaign", workspaceId, projectId, campaignId]);
      void refreshAfterMutation(queryClient, ["campaign-budget", workspaceId, projectId, campaignId]);
      void refreshAfterMutation(queryClient, ["campaigns-across"]);
      return refreshAfterMutation(queryClient, ["inbox-approvals"]);
    },
    onError: (error) => {
      if (error instanceof ApiError && [403, 404, 409].includes(error.status)) {
        void refreshAfterMutation(queryClient, ["inbox-approvals"]);
        void refreshAfterMutation(queryClient, ["me"]);
      }
    },
  });
  const selected = selection?.item;
  const canDecide = selected && me.data?.workspace_roles?.[selected.scope.workspaceId] === "owner";
  const checking = inbox.pending || inbox.fetching || me.isPending || me.isFetching;
  const requestUnavailable = Boolean(inbox.error || me.isError);
  const stillPending = selected && inbox.items.some(({ scope, approval }) =>
    scope.workspaceId === selected.scope.workspaceId &&
    scope.projectId === selected.scope.projectId &&
    scope.campaignId === selected.scope.campaignId &&
    approval.id === selected.approval.id && approval.action_sha256 === selected.approval.action_sha256 &&
    Date.parse(approval.expires_at) > Date.now());

  function open(item: ApprovalItem, decision: BudgetDecision) {
    decide.reset();
    setFeedback(null);
    setSelection({ item, decision });
  }

  return (
    <div className="grid gap-6">
      <header className="border-b border-line pb-4">
        <p className="text-xs font-medium text-muted">Campaign decisions</p>
        <h1 className="workspace-title">Inbox</h1>
        <p className="mt-1 text-sm text-muted">Review pending campaign budget increases here. Experiment approvals stay on their research plans.</p>
      </header>
      {feedback && <Notice tone="info">{feedback}</Notice>}
      {inbox.error || me.error ? (
        <section aria-label="Inbox unavailable" className="studio-panel grid justify-items-start gap-3 p-4">
          <ProblemNotice error={me.error ?? inbox.error} />
          {me.isError ? <Button disabled={me.isFetching} onClick={() => void me.refetch()}>Retry session check</Button>
            : <Button disabled={inbox.fetching} onClick={() => void inbox.retry()}>Retry Inbox</Button>}
        </section>
      ) :
        inbox.pending ? <SkeletonRows rows={3} /> :
        inbox.items.length === 0 ?
          <EmptyState title="Nothing is waiting on you" description="New budget requests will appear here." /> :
          <ul aria-label="Pending budget increases" className="grid min-w-0 gap-4">
            {inbox.items.map((item) => {
              const { scope, campaign, approval } = item;
              const owner = me.data?.workspace_roles?.[scope.workspaceId] === "owner";
              const campaignPath = `/w/${encodeURIComponent(scope.workspaceId)}/p/${encodeURIComponent(scope.projectId)}/c/${encodeURIComponent(scope.campaignId)}`;
              const expiry = Date.parse(approval.expires_at);
              return (
                <li key={approval.id} className="studio-panel grid gap-3 p-4 sm:p-5">
                  <div>
                    <h2 className="break-words text-sm font-semibold">{campaign.objective}</h2>
                    <p className="mt-1 break-words text-sm text-muted">{approval.reason}</p>
                  </div>
                  <BudgetChange approval={approval} />
                  <p className="break-words text-xs text-muted">
                    Requested by {approval.requested_by}.{" "}
                    {Number.isFinite(expiry)
                      ? <>Expires <time dateTime={new Date(expiry).toISOString()}>{new Date(expiry).toLocaleString()}</time>.</>
                      : "Expiry not reported."}
                  </p>
                  <div className="flex flex-wrap items-center gap-2">
                    <Link to={campaignPath} className={buttonClass("ghost", "min-h-11")}
                      aria-label={`Open campaign: ${campaign.objective}`}>Open campaign</Link>
                    {owner ? (
                      <>
                        <Button className="min-h-11" onClick={() => open(item, "denied")}>Deny</Button>
                        <Button className="min-h-11" variant="primary" onClick={() => open(item, "approved")}>Approve</Button>
                      </>
                    ) : <span className="text-xs text-muted">Workspace owner decision required</span>}
                  </div>
                </li>
              );
            })}
          </ul>}
      <Dialog
        open={selection !== null}
        title={selection?.decision === "approved" ? "Approve budget increase?" : "Deny budget increase?"}
        onClose={() => { if (!decide.isPending) setSelection(null); }}
        footer={
          <>
            <Button disabled={decide.isPending} onClick={() => setSelection(null)}>Back</Button>
            <Button variant={selection?.decision === "approved" ? "primary" : "danger"}
              disabled={checking || requestUnavailable || !canDecide || !stillPending || decide.isPending}
              onClick={() => {
                if (!checking && !requestUnavailable && canDecide && stillPending && !decide.isPending && selection) {
                  if (Date.parse(selection.item.approval.expires_at) <= Date.now()) {
                    void inbox.retry();
                    return;
                  }
                  decide.mutate(selection);
                }
              }}>
              {decide.isPending ? "Saving…" : selection?.decision === "approved" ? "Confirm approval" : "Confirm denial"}
            </Button>
          </>
        }
      >
        {selected && (
          <div className="grid gap-2 text-sm">
            <p>{selected.campaign.objective}</p>
            <BudgetChange approval={selected.approval} />
            {selected.campaign.status === "awaiting_approval" && (
              <p className="text-muted">{selection?.decision === "approved"
                ? "Approval will queue the campaign to continue."
                : "Denial will leave the campaign paused."}</p>
            )}
            <dl className="grid gap-1 break-all font-mono text-xs text-muted">
              <dt>Workspace, project and campaign</dt>
              <dd>{selected.scope.workspaceId}<br />{selected.scope.projectId}<br />{selected.scope.campaignId}</dd>
              <dt>Action SHA-256</dt>
              <dd>{selected.approval.action_sha256}</dd>
            </dl>
            {checking ? <p className="text-muted" role="status">Checking the current request.</p>
              : requestUnavailable ? <Notice tone="warning">The current request or your access could not be verified. Close this dialog and try again when the Inbox is available.</Notice>
              : !stillPending ? <Notice tone="warning">This request is no longer pending.</Notice>
              : !canDecide ? <Notice tone="warning">Workspace owner access is required to decide this request.</Notice>
              : null}
            {decide.isError && <ProblemNotice error={decide.error} />}
          </div>
        )}
      </Dialog>
    </div>
  );
}
