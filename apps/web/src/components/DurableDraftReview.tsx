import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useIdempotentAction } from "../lib/idempotency";
import { useSession } from "../api/session";
import type { CampaignScope } from "../lib/types";
import { Button } from "./ui/Button";
import { Field } from "./ui/Input";
import { ProblemNotice } from "./ui/Notice";
import { Select } from "./ui/Select";

const stopReasons: Record<string, string> = {
  development_target_met: "A candidate reached the development target.",
  development_review_failed: "The evaluator could not review the frozen development inputs.",
  round_limit: "The research round limit was reached.",
  wall_time_limit: "The research deadline was reached. No further proposals will be admitted.",
  candidate_limit: "The candidate limit was reached.",
  no_new_candidates: "The specialists proposed no new supported configuration.",
  model_outcome_uncertain: "An interrupted model request needs operator reconciliation.",
  model_request_failed: "The model gateway could not complete a request.",
  campaign_resource_limit: "Research reached the campaign limit for model attempts, tokens, or tool calls.",
  research_tool_grant_changed: "The specialist's evidence grant changed before dispatch.",
  research_evidence_unavailable: "Project knowledge search was unavailable to this research round.",
  cancelled: "Draft research was cancelled.",
  campaign_budget_exhausted: "The campaign has no budget for the next model request.",
  research_plan_rejected: "The proposed plan did not meet the research policy.",
  campaign_cancelled: "The campaign was cancelled.",
  quota_unconfigured: "Research is paused until an operator configures a quota window.",
  quota_exhausted: "Research is waiting for the next quota window.",
  provider_retry_exhausted: "The provider kept rejecting requests after three attempts.",
  round_inputs_changed: "Research inputs changed while this round was in progress.",
};

export function DurableDraftReview({ scope, writable, draft }: { scope: CampaignScope; writable: boolean; draft: boolean }) {
  const { client } = useSession();
  const idempotency = useIdempotentAction();
  const cache = useQueryClient();
  const [roundLimit, setRoundLimit] = useState("2");
  const scopeKey = [scope.workspaceId, scope.projectId, scope.campaignId];
  const research = useQuery({
    queryKey: ["draft-research", ...scopeKey],
    queryFn: () => client.draftResearch(scope),
    refetchInterval: ({ state }) => state.data?.status === "running" ? 2000 : false,
  });
  const reviews = useQuery({
    queryKey: ["development-reviews", ...scopeKey],
    queryFn: () => client.developmentReviews(scope),
    refetchInterval: ({ state }) =>
      state.data?.[0]?.status === "queued" || research.data?.status === "running" ? 2000 : false,
  });
  const queueReview = useMutation({
    mutationFn: () => client.developmentReviews(scope, true),
    onSuccess: async () => { await reviews.refetch(); },
  });
  const queueResearch = useMutation({
    mutationFn: () => client.draftResearch(scope, Number(roundLimit)),
    onSuccess: async () => { await research.refetch(); await reviews.refetch(); },
  });
  const changeResearch = useMutation({
    mutationFn: ({ action, version }: { action: "pause" | "resume" | "cancel"; version: string }) =>
      idempotency.run(JSON.stringify([...scopeKey, "draft-research", action, version]),
        key => client.changeDraftResearch(scope, action, version, key)),
    onSettled: async () => { await research.refetch(); },
  });
  const latest = reviews.data?.[0];
  const revision = latest?.revision;
  const researchStatus = research.data?.status;
  const { workspaceId, projectId, campaignId } = scope;
  useEffect(() => {
    if (!revision && !researchStatus) return;
    void cache.invalidateQueries({ queryKey: ["campaign", workspaceId, projectId, campaignId] });
    void cache.invalidateQueries({ queryKey: ["campaign-budget", workspaceId, projectId, campaignId] });
  }, [cache, revision, researchStatus, workspaceId, projectId, campaignId]);
  const visible = latest?.result;
  const run = research.data?.status === "unrequested" ? undefined : research.data;
  const error = queueReview.error ?? queueResearch.error ?? changeResearch.error ?? reviews.error ?? research.error;
  if (!draft && !latest && !run) return null;

  return (
    <section aria-label="Development review" className="grid min-w-0 gap-3 rounded-lg border border-line bg-panel p-4">
      <h2 className="font-semibold">Development review</h2>
      {error && <ProblemNotice error={error} />}
      {writable && draft && <div className="flex flex-wrap items-end gap-2">
        <Button disabled={queueReview.isPending || latest?.status === "queued" || run?.status === "running"}
          onClick={() => queueReview.mutate()}>Review frozen development data</Button>
        {!run && <><Field label="Research rounds" htmlFor="research-rounds">
          <Select id="research-rounds" value={roundLimit} onChange={event => setRoundLimit(event.target.value)}>
            <option value="1">1</option><option value="2">2</option><option value="3">3</option>
          </Select>
        </Field><Button disabled={queueResearch.isPending || research.isPending}
          onClick={() => queueResearch.mutate()}>Research candidates</Button></>}
        {(run?.status === "running" || run?.status === "paused") &&
          <Button disabled={changeResearch.isPending}
            onClick={() => changeResearch.mutate({ action: run.status === "running" ? "pause" : "resume",
              version: run.control_version })}>
            {run.status === "running" ? "Pause research" : "Resume research"}
          </Button>}
        {(run?.status === "running" || run?.status === "paused") &&
          <Button disabled={changeResearch.isPending}
            onClick={() => changeResearch.mutate({ action: "cancel", version: run.control_version })}>
            Cancel research
          </Button>}
      </div>}
      {latest?.status === "queued" && <p role="status" className="text-sm text-muted">Waiting for the evaluator.</p>}
      {latest?.status === "failed" && <p role="status" className="text-sm text-muted">The development review failed.</p>}
      {run && <div className="grid gap-1 text-sm">
        <p role="status">{run.next_eligible_at && run.status === "running"
          ? `Research can retry after ${new Date(run.next_eligible_at).toLocaleString()}.`
          : run.status === "running"
            ? `Research in progress. ${run.rounds_completed} of ${run.max_rounds} rounds completed.`
          : run.status === "paused" ? "Research paused."
            : stopReasons[run.stop_reason ?? ""] ?? "The research run ended."}</p>
        {run.status === "paused" && run.stop_reason && stopReasons[run.stop_reason] &&
          <p>{stopReasons[run.stop_reason]}</p>}
        {run.results.map(round => <details key={round.round}>
          <summary>Round {round.round} · {round.added_candidates} candidates added</summary>
          <ul className="mt-1 list-disc pl-5">
            {Object.entries(round.findings).map(([id, finding]) => <li key={id}>{finding.summary}</li>)}
          </ul>
        </details>)}
      </div>}
      {visible && <div className="grid gap-2 text-sm">
        <p>Checked {visible.questions_checked} of {visible.development_questions} questions. The baseline missed relevant documents on {visible.questions_with_misses}.</p>
        <div className="table-scroll" tabIndex={0} role="region" aria-label="Draft review records">
          <table className="w-full text-left">
            <thead><tr><th>Configuration</th><th>Recall@10</th><th>MRR@10</th></tr></thead>
            <tbody>{visible.experiments.map(row => <tr key={row.experiment_id} className="border-t border-line">
              <td>{row.kind} · b {row.config.bm25_b} · chunk {row.config.chunk_size}, overlap {row.config.chunk_overlap}</td>
              <td>{row.recall_at_10.toFixed(3)}</td><td>{row.mrr_at_10.toFixed(3)}</td>
            </tr>)}</tbody>
          </table>
        </div>
        {!!visible.examples.length && <details><summary>Baseline miss examples</summary>
          <ul className="mt-1 list-disc pl-5">
            {visible.examples.map(item => <li key={item.query_id}>{item.query} · missed {item.missed.map(doc => doc.name).join(", ")}</li>)}
          </ul>
        </details>}
      </div>}
    </section>
  );
}
