import { createElement } from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { ResearchPlan, ResearchRun } from "../../lib/research";
import { awaitingAutomaticExperiment, hasIndependentExperimentResult, ObjectiveEvidence, objectiveOutcome, pythonEvaluationProposal } from "./ObjectiveRunViews";

const plan: ResearchPlan = {
  id: "plan", revision: 1, domain: "greenfield_engineering", objective: "Compare baselines",
  snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review",
  state: "plan_ready", plan_sha256: "a".repeat(64), generate_workspace: true,
};
const finished = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
const run: ResearchRun = {
  plan_id: plan.id, plan_sha256: plan.plan_sha256, mode: "objective_review",
  control_state: "running", control_revision: 1,
  investigation: {
    ...finished,
    evidence: { execution_status: "blocked", experimental_workspaces: [{ title: "Candidate" }] },
  },
  experiment: { ...finished, evidence: { review_kind: "criteria_review" } },
};

it("does not equate a generated candidate or completed criteria review with evaluated work", () => {
  expect(objectiveOutcome(plan, run)).toBe("Investigation complete; execution blocked");
  expect(objectiveOutcome(plan, { ...run, experiment: { ...finished, status: "running" } }))
    .toBe("Investigation complete; reviewing criteria");
});

it("renders the current execution and scoring phases instead of stale investigation status", () => {
  expect(objectiveOutcome(plan, { ...run, restricted_execution: { status: "queued" } }))
    .toBe("Queued for isolated execution");
  expect(objectiveOutcome(plan, { ...run, restricted_execution: { status: "scoring" } }))
    .toBe("Independent evaluation in progress");
  expect(objectiveOutcome(plan, { ...run, restricted_execution: { status: "completed" } }))
    .toBe("Execution ended without a verified score");
});

it("recognizes completed independent results, including a negative result, only with valid receipts", () => {
  const result = {
    cases: 5, baseline_correct: 4, candidate_correct: 2,
    baseline_receipt_sha256: "a".repeat(64), candidate_receipt_sha256: "b".repeat(64),
  };
  expect(objectiveOutcome(plan, { ...run, restricted_execution: { status: "completed", result } }))
    .toBe("Independent evaluation recorded");
  expect(hasIndependentExperimentResult({ status: "scoring", result })).toBe(false);
  expect(hasIndependentExperimentResult({ status: "completed", result: { ...result, cases: 0 } })).toBe(false);
  expect(hasIndependentExperimentResult({ status: "completed", result: { ...result, candidate_receipt_sha256: "a".repeat(64) } })).toBe(false);
});

it("shows independent Python review only for a typed proposal within its authorized window", () => {
  const python = { ...plan, python_evaluation_draft: true };
  const proposed = { dataset: "development", reference_baseline: "mean", resource_profile: "cpu-bounded",
    metric: "mae", k: null, minimum_improvement: 0.1, workload: "Forecast held-back values." };
  const review: ResearchRun = {
    ...run, work_deadline: new Date(Date.now() + 60_000).toISOString(),
    restricted_execution: { status: "blocked", reason: "object_evaluation_review_required" },
    investigation: { ...run.investigation, evidence: { proposal: { python_evaluation_proposal: proposed } } },
  };
  expect(pythonEvaluationProposal(review)).toMatchObject({ metric: "MAE", dataset: "development" });
  expect(objectiveOutcome(python, review)).toBe("Investigation complete; awaiting independent evaluation review");
  expect(awaitingAutomaticExperiment(python, { ...review, investigation: run.investigation })).toBe(false);
  expect(awaitingAutomaticExperiment(python, { ...review, stop_reason: "stage_limit" })).toBe(false);
  expect(awaitingAutomaticExperiment(python, { ...review, restricted_execution: {
    status: "blocked", reason_code: "object_review_candidate_unapproved",
  }})).toBe(true);
  expect(awaitingAutomaticExperiment(python, { ...review, restricted_execution: {
    status: "blocked", reason_code: "object_review_policy_missing",
  }})).toBe(false);
});

it("keeps registered automatic admission pending only within the work deadline and for transient states", () => {
  const registered = { ...plan, restricted_contract: { id: "contract", title: "Contract", metric: "accuracy", feature_names: ["x"] } };
  const pending: ResearchRun = { ...run, work_deadline: new Date(20_000).toISOString(),
    restricted_execution: { status: "blocked", reason: "evaluator_binding_missing" } };
  expect(awaitingAutomaticExperiment(registered, pending, 10_000)).toBe(true);
  expect(awaitingAutomaticExperiment(plan, pending, 10_000)).toBe(false);
  expect(awaitingAutomaticExperiment(registered, pending, 20_000)).toBe(false);
  expect(awaitingAutomaticExperiment(registered, { ...pending, restricted_execution: { status: "blocked", reason: "objective_workspace_incomplete" } }, 10_000)).toBe(false);
  expect(awaitingAutomaticExperiment(registered, { ...pending, restricted_execution: { status: "completed" } }, 10_000)).toBe(false);
});

it("separates distinct evidence receipts and citation checks, including unverified quotes", () => {
  const path = "/w/w/p/p/research/plan";
  const published = { id: "source/one", name: "Manual", url: "https://example.com/manual", excerpt: "Recorded source." };
  const study = {
    collected_public_sources: [published],
    specialists: [{ evidence: [published, { id: "private", name: "Project memo" }] }],
    citation_audit: [{ claims: [
      { evidence_id: "source/one", claim: "Matched statement.", quote: "Recorded source.", quote_matched: true },
      { evidence_id: "private", claim: "Unverified statement.", quote: "Missing wording.", quote_matched: false },
      { evidence_id: "unavailable", claim: "Source not retained." },
    ] }],
  };
  const { rerender } = render(createElement(ObjectiveEvidence, { path, study }));
  const sources = within(screen.getByRole("region", { name: "Recorded sources" }));
  const checks = within(screen.getByRole("region", { name: "Citation checks" }));
  expect(sources.getAllByRole("article")).toHaveLength(2);
  expect(checks.getByText("Quote matched")).toBeVisible();
  expect(checks.getAllByText("Quote unverified")).toHaveLength(2);
  expect(checks.getByRole("link", { name: "Inspect source: Manual" })).toHaveAttribute("href", path + "?view=resources&record=source%2Fone");
  expect(checks.getAllByRole("link")).toHaveLength(2);
  fireEvent.change(sources.getByRole("textbox", { name: "Find sources" }), { target: { value: "nothing" } });
  expect(sources.getByText("No source receipt matches.")).toBeVisible();
  expect(checks.getByText("Unverified statement.")).toBeVisible();
  rerender(createElement(ObjectiveEvidence, { path, study, recordId: "source/one" }));
  expect(sources.getByRole("heading", { name: "Manual" })).toBeVisible();
  expect(sources.queryByRole("heading", { name: "Project memo" })).not.toBeInTheDocument();
  expect(checks.queryByText("Unverified statement.")).not.toBeInTheDocument();
  expect(screen.getByRole("link", { name: "All evidence" })).toHaveAttribute("href", path + "?view=resources");
});
it.each([[200, true], [201, true], [1000, true], [1001, false]] as const)(
  "validates %s numeric samples against the supported receipt display contract",
  (samples, valid) => {
    const numeric = { metric: "mae", k: null, samples, baseline_score: 2, candidate_score: 1,
      candidate_minus_baseline: -1, direction: "minimize", baseline_receipt_sha256: "a".repeat(64),
      candidate_receipt_sha256: "b".repeat(64) } as const;
    expect(hasIndependentExperimentResult({ status: "completed", numeric_result: numeric })).toBe(valid);
    expect(hasIndependentExperimentResult({ status: "completed", numeric_result: {
      ...numeric, candidate_receipt_sha256: numeric.baseline_receipt_sha256,
    } })).toBe(false);
  },
);
