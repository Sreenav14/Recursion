import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight } from "lucide-react";
import { useState } from "react";
import { refreshAfterMutation, useCampaigns, useMe } from "../../api/queries";
import { useSession } from "../../api/session";
import { dollarsToMicros, formatMicros } from "../../lib/budget";
import { ApiError } from "../../lib/problem";
import { useIdempotentAction } from "../../lib/idempotency";
import { sha256Hex } from "../../api/client";
import { Link, navigate } from "../../lib/router";
import type { CampaignCreateInput, CandidateConfigInput, ProjectScope } from "../../lib/types";
import { Button, buttonClass } from "../../components/ui/Button";
import { EmptyState } from "../../components/ui/EmptyState";
import { Field, Input, Textarea } from "../../components/ui/Input";
import { ProblemNotice } from "../../components/ui/Notice";
import { SkeletonRows } from "../../components/ui/Skeleton";
import { Select } from "../../components/ui/Select";
import { OutcomeChip, StatusChip } from "../../components/ui/Status";
import { researchHistoryKey } from "../research/ResearchHistory";

/**
 * Campaign list + draft creation, shaped to CampaignSpec
 * (campaigns/service.py): objective, hypothesis, candidate limit, budget
 * cap and a predeclared minimum gain. Creating a draft spends nothing;
 * the spec is sealed later by freezing.
 */
export function CampaignsTab({ scope, durable = false, archived = false, initialObjective, researchPlanId }: {
  scope: ProjectScope; durable?: boolean; archived?: boolean; initialObjective?: string; researchPlanId?: string;
}) {
  const { client } = useSession();
  const queryClient = useQueryClient();
  const campaigns = useCampaigns(scope, initialObjective === undefined);
  const action = useIdempotentAction();
  const role = useMe().data?.workspace_roles?.[scope.workspaceId];
  const writable = !archived && (role === "owner" || role === "developer");

  const [objective, setObjective] = useState(initialObjective ?? "");
  const [hypothesis, setHypothesis] = useState("");
  const [candidateLimit, setCandidateLimit] = useState(10);
  const [budget, setBudget] = useState(researchPlanId ? "0.00" : "5.00");
  const [minimumGain, setMinimumGain] = useState("0.05");
  const [protocolId, setProtocolId] = useState("");
  const [baselineWeight, setBaselineWeight] = useState("0.75");
  const [candidateWeights, setCandidateWeights] = useState("0.0");
  const protocols = useQuery({
    queryKey: ["durable-protocols", scope.workspaceId, scope.projectId],
    queryFn: () => client.listDurableProtocols(scope),
    enabled: durable,
  });
  const selectedProtocol = protocols.data?.items.find((item) => item.id === protocolId);
  const semantic = selectedProtocol?.retrieval_operator === "semantic";
  const weights = candidateWeights.split(",").map((value) => value.trim());
  const bm25 = (weight: string): CandidateConfigInput => ({
    chunk_size: 512, chunk_overlap: 64, bm25_b: Number(weight), retrieval_mode: "bm25",
  });
  const semanticCandidates: CandidateConfigInput[] = semantic ? [
    { ...bm25("0.75"), retrieval_mode: "vector" },
    { ...bm25(baselineWeight), retrieval_mode: "hybrid", rrf_k: 60 },
  ] : [];
  const [localErrors, setLocalErrors] = useState<Record<string, string>>({});
  const [createError, setCreateError] = useState<unknown>(null);

  const budgetMicros = dollarsToMicros(budget);
  const gain = Number(minimumGain);
  const actionKey = `create-campaign:${scope.workspaceId}:${scope.projectId}`;

  const create = useMutation({
    mutationFn: async () => {
      const input: CampaignCreateInput = {
          objective: objective.trim(),
          hypothesis: hypothesis.trim(),
          candidate_limit: candidateLimit,
          budget_limit_micros: budgetMicros ?? 0,
          minimum_gain: selectedProtocol?.minimum_gain ?? gain,
          ...(durable ? { durable: { protocol_id: protocolId, baseline_config: bm25(baselineWeight),
            candidates: [...weights.map(bm25), ...semanticCandidates], start_immediately: false,
            research_plan_id: researchPlanId } } : {}),
      };
      const digest = await sha256Hex(new Blob([JSON.stringify(input)]));
      return action.run(`${actionKey}:${digest}`, (key) => client.createCampaign(scope, input, key));
    },
    onSuccess: (campaign) => {
      void refreshAfterMutation(queryClient, ["campaigns", scope.workspaceId, scope.projectId]);
      void refreshAfterMutation(queryClient, ["campaigns-across"]);
      if (researchPlanId) {
        void queryClient.invalidateQueries({ queryKey: researchHistoryKey(scope) });
        void queryClient.invalidateQueries({ queryKey: ["research-plan", scope.workspaceId, scope.projectId, researchPlanId] });
      }
      navigate(`/w/${scope.workspaceId}/p/${scope.projectId}/c/${campaign.id}`);
    },
    onError: (err) => {
      setCreateError(err);
      if (researchPlanId && err instanceof ApiError &&
          (err.code === "RESEARCH_PLAN_ALREADY_LINKED" || err.code === "RESEARCH_PLAN_SUPERSEDED")) {
        void queryClient.invalidateQueries({ queryKey: researchHistoryKey(scope) });
        void queryClient.invalidateQueries({ queryKey: ["research-plan", scope.workspaceId, scope.projectId, researchPlanId] });
      }
    },
  });

  const validate = (): boolean => {
    const errors: Record<string, string> = {};
    if (!objective.trim()) errors.objective = "An objective is required.";
    if (objective.length > 2000) errors.objective = "Objective is limited to 2,000 characters.";
    if (!hypothesis.trim()) errors.hypothesis = "A hypothesis is required.";
    if (hypothesis.length > 2000)
      errors.hypothesis = "Hypothesis is limited to 2,000 characters.";
    if (!Number.isInteger(candidateLimit) || candidateLimit < 1 || candidateLimit > 100)
      errors.candidate_limit = "A whole number between 1 and 100.";
    if (budgetMicros === null) errors.budget_limit_micros = "Enter a valid USD amount, e.g. 5.00.";
    if (!durable && (minimumGain.trim() === "" || Number.isNaN(gain) || gain < 0 || gain > 1))
      errors.minimum_gain = "A number between 0 and 1, e.g. 0.05.";
    if (durable) {
      const validWeight = (value: string) => !!value.trim() && Number(value) >= 0 && Number(value) <= 1;
      if (!selectedProtocol) errors.protocol = "Select a saved evaluation protocol.";
      else if (selectedProtocol.available === false) errors.protocol = "The frozen local model is unavailable.";
      if (!validWeight(baselineWeight)) errors.baseline = "Enter a BM25 b between 0 and 1.";
      const candidates = weights.map(Number);
      if (weights.length + semanticCandidates.length > candidateLimit || weights.some((weight) => !validWeight(weight))
          || new Set(candidates).size !== weights.length || candidates.includes(Number(baselineWeight))) {
        errors.weights = "Enter distinct BM25 b values between 0 and 1, different from the baseline.";
      }
    }
    setLocalErrors(errors);
    return Object.keys(errors).length === 0;
  };

  const serverErrors = createError instanceof ApiError ? createError.fieldErrors() : {};
  const errors = { ...localErrors, ...serverErrors };

  return (
    <div className="grid gap-8">
      {initialObjective === undefined && <section aria-label="Campaigns" className="grid gap-3">
        {campaigns.isPending ? (
          <SkeletonRows rows={2} />
        ) : campaigns.isError ? (
          <div className="grid justify-items-start gap-2">
            <ProblemNotice error={campaigns.error} />
            <Button disabled={campaigns.isFetching} onClick={() => void campaigns.refetch()}>Retry campaigns</Button>
          </div>
        ) : campaigns.data.items.length === 0 ? (
          <EmptyState
            title="No retrieval campaigns yet"
            description={durable ? "This section compares retrieval configurations. General research plans and experiments are in Research." : "Retrieval campaigns compare search configurations on public or synthetic data."}
          />
        ) : (
          campaigns.data.items.map((campaign) => (
            <div
              key={campaign.id}
              className="flex flex-wrap items-center gap-3 rounded-lg border border-line bg-panel px-4 py-3.5"
            >
              <div className="min-w-0 flex-1 basis-56">
                <p className="break-words font-medium">{campaign.objective}</p>
                <details className="tnum text-xs text-subtle">
                  <summary>Revision {campaign.row_version} · {campaign.event_sequence} events</summary>
                  <code className="break-all">{campaign.id}</code>
                </details>
              </div>
              <span className="tnum text-sm text-muted">
                cap {formatMicros(campaign.budget_limit_micros)}
              </span>
              <StatusChip status={campaign.status} />
              {campaign.outcome ? <OutcomeChip outcome={campaign.outcome}
                independentlyEvaluated={campaign.verification_status === "independently_evaluated"} /> : null}
              <Link to={`/w/${scope.workspaceId}/p/${scope.projectId}/c/${campaign.id}`} className={buttonClass()} aria-label={`Open campaign: ${campaign.objective}`}>Open <ArrowRight size={15} aria-hidden /></Link>
            </div>
          ))
        )}
      </section>}

      {!writable && (archived || role === "viewer") && (
        <p className="text-sm text-muted">
          {archived ? "Archived projects are read-only." : "A workspace owner or developer can create a campaign."}
        </p>
      )}
      {writable && <section aria-label="New campaign" className="rounded-lg border border-line bg-panel p-5">
        <h2 className="text-[15px] font-semibold">{initialObjective !== undefined ? "Retrieval experiment setup" : durable ? "New retrieval campaign" : "New retrieval campaign draft"}</h2>
        <p className="mt-1 text-sm text-muted">
          A candidate must clear the minimum Recall@10 gain on validation and confirmation to qualify.
        </p>
        <form
          className="mt-4 grid gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            setCreateError(null);
            if (validate()) create.mutate();
          }}
        >
          <Field label="Objective" htmlFor="objective" error={errors.objective}>
            <Textarea
              id="objective"
              value={objective}
              readOnly={Boolean(researchPlanId)}
              onChange={(event) => setObjective(event.target.value)}
              placeholder="Improve document retrieval recall while meeting the latency constraint"
              rows={2}
              maxLength={2000}
            />
          </Field>
          <Field label="Hypothesis" htmlFor="hypothesis" error={errors.hypothesis}>
            <Textarea
              id="hypothesis"
              value={hypothesis}
              onChange={(event) => setHypothesis(event.target.value)}
              placeholder="Length normalization (b below 0.75) improves Recall@10 on long documents"
              rows={2}
              maxLength={2000}
            />
          </Field>
          <div className="grid gap-4 sm:grid-cols-3">
            <Field label="Candidate limit" htmlFor="candidate-limit" error={errors.candidate_limit}>
              <Input
                id="candidate-limit"
                type="number"
                min={1}
                max={100}
                value={candidateLimit}
                onChange={(event) => setCandidateLimit(Number(event.target.value))}
              />
            </Field>
            <Field
              label="Budget limit (USD)"
              htmlFor="budget"
              error={errors.budget_limit_micros}
              hint={
                budgetMicros !== null
                  ? `= ${budgetMicros.toLocaleString("en-US")} integer micros. An authorization cap, not an estimate.`
                  : "Stored as integer USD micros."
              }
            >
              <Input
                id="budget"
                value={budget}
                onChange={(event) => setBudget(event.target.value)}
                inputMode="decimal"
                placeholder="5.00"
              />
            </Field>
            {!durable && <Field
              label="Minimum gain (Recall@10)"
              htmlFor="minimum-gain"
              error={errors.minimum_gain}
              hint="0.05 means a candidate must gain more than 5 points of Recall@10."
            >
              <Input
                id="minimum-gain"
                value={minimumGain}
                onChange={(event) => setMinimumGain(event.target.value)}
                inputMode="decimal"
                placeholder="0.05"
              />
            </Field>}
          </div>
          {durable && <>
            {protocols.isError && <ProblemNotice error={protocols.error} />}
            <Field label="Evaluation protocol" htmlFor="durable-protocol" error={errors.protocol}>
              <Select id="durable-protocol" value={protocolId} onChange={(event) => setProtocolId(event.target.value)}>
                <option value="">Select a frozen protocol</option>
                {protocols.data?.items.map((item) => <option key={item.id} value={item.id}
                  disabled={item.available === false}>{item.name}</option>)}
              </Select>
            </Field>
            {semantic && <p className="text-sm text-muted">This protocol also tests a vector candidate and a hybrid candidate.</p>}
            <Field label="Baseline BM25 b" htmlFor="durable-baseline" error={errors.baseline}>
              <Input id="durable-baseline" inputMode="decimal" value={baselineWeight}
                onChange={(event) => setBaselineWeight(event.target.value)} />
            </Field>
            <Field label="Candidate BM25 b values" htmlFor="durable-candidates" error={errors.weights}
              hint="Separate multiple values with commas.">
              <Input id="durable-candidates" value={candidateWeights} onChange={(event) => setCandidateWeights(event.target.value)} />
            </Field>
          </>}
          <div>
            <Button type="submit" variant="primary" disabled={create.isPending}>
              {create.isPending ? "Creating…" : "Create draft"}
            </Button>
          </div>
        </form>
        {createError ? (
          <div className="mt-3">
            <ProblemNotice error={createError} />
          </div>
        ) : null}
      </section>}
    </div>
  );
}
