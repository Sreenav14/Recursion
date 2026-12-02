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
  const stillPending = selected && inbox.items.some(({ approval }) =>
    approval.id === selected.approval.id && approval.action_sha256 === selected.approval.action_sha256 &&
    Date.parse(approval.expires_at) > Date.now());

  function open(item: ApprovalItem, decision: BudgetDecision) {
    decide.reset();
    setFeedback(null);
    setSelection({ item, decision });
  }

  return (
    <div className="grid gap-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Inbox</h1>
        <p className="mt-1 text-sm text-muted">Pending budget increases across your workspaces.</p>
      </header>
      {feedback && <Notice tone="info"><span role="status">{feedback}</span></Notice>}
      {inbox.error || me.error ? <ProblemNotice error={inbox.error ?? me.error} /> :
        inbox.pending ? <SkeletonRows rows={3} /> :
        inbox.items.length === 0 ?
          <EmptyState title="Nothing is waiting on you" description="New budget requests will appear here." /> :
          inbox.items.map((item) => {
            const { scope, campaign, approval } = item;
            const owner = me.data?.workspace_roles?.[scope.workspaceId] === "owner";
            const campaignPath = `/w/${scope.workspaceId}/p/${scope.projectId}/c/${scope.campaignId}`;
            return (
              <article key={approval.id} className="grid gap-3 rounded-lg border border-line bg-panel p-4">
                <div>
                  <h2 className="font-semibold">{campaign.objective}</h2>
                  <p className="mt-1 text-sm text-muted">{approval.reason}</p>
                </div>
                <p className="text-sm">Cap from {formatMicrosExact(approval.base_budget_limit_micros)} to{" "}
                  {formatMicrosExact(approval.proposed_budget_limit_micros)}</p>
                <p className="text-xs text-subtle">
                  Requested by {approval.requested_by} · Expires {new Date(approval.expires_at).toLocaleString()}
                </p>
                <div className="flex flex-wrap gap-2">
                  <Link to={campaignPath} className={buttonClass()}>Open campaign</Link>
                  {owner ? (
                    <>
                      <Button onClick={() => open(item, "denied")}>Deny</Button>
                      <Button variant="primary" onClick={() => open(item, "approved")}>Approve</Button>
                    </>
                  ) : <span className="self-center text-xs text-muted">Workspace owner decision required</span>}
                </div>
              </article>
            );
          })}
      <Dialog
        open={selection !== null}
        title={selection?.decision === "approved" ? "Approve budget increase?" : "Deny budget increase?"}
        onClose={() => { if (!decide.isPending) setSelection(null); }}
        footer={
          <>
            <Button disabled={decide.isPending} onClick={() => setSelection(null)}>Back</Button>
            <Button variant={selection?.decision === "approved" ? "primary" : "danger"}
              disabled={!canDecide || !stillPending || decide.isPending}
              onClick={() => selection && decide.mutate(selection)}>
              {decide.isPending ? "Saving…" : selection?.decision === "approved" ? "Confirm approval" : "Confirm denial"}
            </Button>
          </>
        }
      >
        {selected && (
          <div className="grid gap-2 text-sm">
            <p>{selected.campaign.objective}</p>
            <p>Cap from {formatMicrosExact(selected.approval.base_budget_limit_micros)} to{" "}
              {formatMicrosExact(selected.approval.proposed_budget_limit_micros)}</p>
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
            {inbox.pending ? <p className="text-muted" role="status">Checking the current request…</p> :
              !stillPending && <Notice tone="warning">This request is no longer pending.</Notice>}
            {decide.isError && <ProblemNotice error={decide.error} />}
          </div>
        )}
      </Dialog>
    </div>
  );
}
