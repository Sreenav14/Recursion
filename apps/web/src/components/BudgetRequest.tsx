import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { refreshAfterMutation, useMe } from "../api/queries";
import { useSession } from "../api/session";
import { dollarsToMicros, parseMicros } from "../lib/budget";
import { useIdempotentAction } from "../lib/idempotency";
import { Link } from "../lib/router";
import type { CampaignScope, CampaignView } from "../lib/types";
import { Button } from "./ui/Button";
import { Field, Input, Textarea } from "./ui/Input";
import { ProblemNotice } from "./ui/Notice";

export function BudgetRequest({ scope, campaign, stale }: { scope: CampaignScope; campaign: CampaignView; stale: boolean }) {
  const { client } = useSession();
  const me = useMe();
  const queryClient = useQueryClient();
  const action = useIdempotentAction();
  const [open, setOpen] = useState(false);
  const [amount, setAmount] = useState("");
  const [reason, setReason] = useState("");
  const [sent, setSent] = useState(false);
  const role = me.data?.workspace_roles?.[scope.workspaceId];
  const nextCap = dollarsToMicros(amount);
  const validCap = nextCap !== null && BigInt(nextCap) > parseMicros(campaign.budget_limit_micros);
  const request = useMutation({
    mutationFn: (cap: number) => action.run(
      JSON.stringify(["budget-increase", scope.campaignId, cap, reason.trim()]),
      (key) => client.requestBudgetIncrease(scope, cap, reason.trim(), key),
    ),
    onSuccess: () => {
      setSent(true);
      setOpen(false);
      setAmount("");
      setReason("");
      void refreshAfterMutation(queryClient, ["campaign", scope.workspaceId, scope.projectId, scope.campaignId]);
      void refreshAfterMutation(queryClient, ["campaigns-across"]);
      void refreshAfterMutation(queryClient, ["inbox-approvals"]);
    },
  });
  if ((role !== "owner" && role !== "developer") ||
      !["draft", "paused", "awaiting_approval"].includes(campaign.status)) return null;

  return (
    <div className="grid gap-2">
      {sent && <p className="text-sm text-positive" role="status">Request sent. <Link to="/inbox">Open Inbox</Link></p>}
      {!open ? <div><Button disabled={stale} onClick={() => setOpen(true)}>Request budget increase</Button></div> : (
        <form className="grid gap-3" onSubmit={(event) => {
          event.preventDefault();
          if (nextCap !== null && validCap && reason.trim() && !stale) request.mutate(nextCap);
        }}>
          <Field label="New total cap (USD)" htmlFor="budget-increase-cap"
            hint="This is the new total limit after approval.">
            <Input id="budget-increase-cap" inputMode="decimal" value={amount}
              onChange={(event) => setAmount(event.target.value)} />
          </Field>
          <Field label="Reason for increase" htmlFor="budget-increase-reason">
            <Textarea id="budget-increase-reason" rows={2} maxLength={2000} value={reason}
              onChange={(event) => setReason(event.target.value)} />
          </Field>
          {request.isError && <ProblemNotice error={request.error} />}
          <div className="flex flex-wrap gap-2">
            <Button disabled={request.isPending} onClick={() => { setOpen(false); request.reset(); }}>Cancel request</Button>
            <Button type="submit" variant="primary" disabled={!validCap || !reason.trim() || stale || request.isPending}>
              {request.isPending ? "Sending…" : "Send for approval"}
            </Button>
          </div>
        </form>
      )}
    </div>
  );
}
