import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useSession } from "../api/session";
import { dollarsToMicros, microsToDollarsText } from "../lib/budget";
import { ApiError } from "../lib/problem";
import type { CampaignPatchInput, CampaignView } from "../lib/types";
import { Button } from "./ui/Button";
import { Field, Input, Textarea } from "./ui/Input";
import { ProblemNotice } from "./ui/Notice";

interface DraftEditorProps {
  campaign: CampaignView;
  step: "objective" | "limits";
  onContinue: (view: CampaignView) => void;
  blocked?: boolean;
  pinnedGain?: number;
}

/**
 * Draft editing (PATCH C, If-Match only — no idempotency key on PATCH
 * per api/app.py). Only rendered for drafts: the server rejects edits
 * in any other state with 409, and a frozen draft's sealed inputs are
 * not editable here (objective/hypothesis/budget are plan fields; the
 * frozen corpus lives behind the freeze fingerprint). Only changed
 * fields are sent; the cache takes the server's returned view.
 */
export function DraftEditor({ campaign, step, onContinue, blocked = false, pinnedGain }: DraftEditorProps) {
  const { client } = useSession();
  const queryClient = useQueryClient();
  const scope = {
    workspaceId: campaign.workspace_id,
    projectId: campaign.project_id,
    campaignId: campaign.id,
  };
  const [objective, setObjective] = useState(campaign.objective);
  const [hypothesis, setHypothesis] = useState(campaign.hypothesis);
  const [candidateLimit, setCandidateLimit] = useState(String(campaign.candidate_limit));
  const [budgetDollars, setBudgetDollars] = useState(() =>
    microsToDollarsText(campaign.budget_limit_micros),
  );
  const [minimumGain, setMinimumGain] = useState(String(campaign.minimum_gain));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [problem, setProblem] = useState<unknown>(null);
  const [saving, setSaving] = useState(false);

  if (campaign.status !== "draft") return null;

  const save = async () => {
    const local: Record<string, string> = {};
    const patch: CampaignPatchInput = {};
    if (step === "objective" && objective.trim() !== campaign.objective) {
      if (objective.trim().length < 1 || objective.trim().length > 2000)
        local.objective = "Objective must be 1–2000 characters.";
      else patch.objective = objective.trim();
    }
    if (step === "objective" && hypothesis.trim() !== campaign.hypothesis) {
      if (hypothesis.trim().length < 1 || hypothesis.trim().length > 2000)
        local.hypothesis = "Hypothesis must be 1–2000 characters.";
      else patch.hypothesis = hypothesis.trim();
    }
    if (step === "limits") {
      const limit = Number(candidateLimit);
      if (!/^\d+$/.test(candidateLimit.trim()) || !Number.isInteger(limit) || limit < 1 || limit > 100)
        local.candidate_limit = "Candidate limit must be a whole number 1–100.";
      else if (limit !== campaign.candidate_limit) patch.candidate_limit = limit;
      const micros = dollarsToMicros(budgetDollars);
      if (micros === null) local.budget = "Enter a valid USD amount (up to 6 decimal places).";
      else if (String(micros) !== campaign.budget_limit_micros) patch.budget_limit_micros = micros;
      const gain = Number(minimumGain);
      if (pinnedGain === undefined) {
        if (!minimumGain.trim() || !Number.isFinite(gain) || gain < 0 || gain > 1)
          local.minimum_gain = "Minimum gain must be between 0 and 1.";
        else if (gain !== campaign.minimum_gain) patch.minimum_gain = gain;
      }
    }
    setProblem(null);
    setErrors(local);
    if (Object.keys(local).length > 0) return;
    if (Object.keys(patch).length === 0) {
      onContinue(campaign);
      return;
    }
    setSaving(true);
    try {
      const { view } = await client.patchCampaign(scope, patch, campaign.row_version);
      queryClient.setQueryData<{ view: CampaignView; etag: string | null }>(
        ["campaign", scope.workspaceId, scope.projectId, scope.campaignId],
        (current) => current && BigInt(current.view.row_version) > BigInt(view.row_version) ? current : { view, etag: null },
      );
      void queryClient.invalidateQueries({
        queryKey: ["campaigns", scope.workspaceId, scope.projectId],
      });
      onContinue(view);
    } catch (err) {
      if (err instanceof ApiError && err.status === 412) {
        void queryClient.invalidateQueries({ queryKey: ["campaign", scope.workspaceId, scope.projectId, scope.campaignId] });
      }
      setProblem(err);
    } finally {
      setSaving(false);
    }
  };

  const serverErrors = problem instanceof ApiError ? problem.fieldErrors() : undefined;

  return (
    <section aria-label={step === "objective" ? "Edit objective" : "Set campaign limits"} className="grid gap-3">
      {problem && (!serverErrors || Object.keys(serverErrors).length === 0) ? <ProblemNotice error={problem} /> : null}
      {step === "objective" ? <>
      <Field
        label="Objective"
        htmlFor="draft-objective"
        error={errors.objective ?? serverErrors?.objective}
      >
        <Textarea
          id="draft-objective"
          rows={2}
          maxLength={2000}
          value={objective}
          onChange={(e) => setObjective(e.target.value)}
        />
      </Field>
      <Field
        label="Hypothesis"
        htmlFor="draft-hypothesis"
        error={errors.hypothesis ?? serverErrors?.hypothesis}
      >
        <Textarea
          id="draft-hypothesis"
          rows={2}
          maxLength={2000}
          value={hypothesis}
          onChange={(e) => setHypothesis(e.target.value)}
        />
      </Field>
      </> : <div className="grid gap-3 sm:grid-cols-3">
        <Field
          label="Candidate limit"
          htmlFor="draft-limit"
          error={errors.candidate_limit ?? serverErrors?.candidate_limit}
        >
          <Input
            id="draft-limit"
            inputMode="numeric"
            value={candidateLimit}
            onChange={(e) => setCandidateLimit(e.target.value)}
          />
        </Field>
        <Field label="Budget cap (USD)" htmlFor="draft-budget" error={errors.budget ?? serverErrors?.budget_limit_micros}>
          <Input
            id="draft-budget"
            inputMode="decimal"
            value={budgetDollars}
            onChange={(e) => setBudgetDollars(e.target.value)}
          />
        </Field>
        {pinnedGain !== undefined ? <p className="self-center text-sm text-muted">Minimum gain {pinnedGain} · pinned by protocol</p> : <Field
          label="Minimum gain (0–1)"
          htmlFor="draft-gain"
          error={errors.minimum_gain ?? serverErrors?.minimum_gain}
        >
          <Input
            id="draft-gain"
            inputMode="decimal"
            value={minimumGain}
            onChange={(e) => setMinimumGain(e.target.value)}
          />
        </Field>}
      </div>}
      <div>
        <Button variant="primary" disabled={saving || blocked} onClick={() => void save()}>
          {saving ? "Saving…" : step === "objective" ? "Continue to limits" : "Review inputs"}
        </Button>
      </div>
    </section>
  );
}
