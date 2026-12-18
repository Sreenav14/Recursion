import { createElement } from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { ResearchPlan, ResearchRun } from "../../lib/research";
import { awaitingAutomaticExperiment, hasIndependentExperimentResult, ObjectiveEvidence, ObjectiveOverview, objectiveOutcome, pythonEvaluationProposal } from "./ObjectiveRunViews";

const plan: ResearchPlan = {
  id: "plan", revision: 1, domain: "greenfield_engineering", objective: "Compare baselines",
  snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review",
  state: "plan_ready", plan_sha256: "a".repeat(64), generate_workspace: true,
};
const finished = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;

it("recognizes a model self-check without inventing citations or independent verification", () => {
  const theory = { ...plan, generate_workspace: false };
  const answered = { ...run, investigation: { ...finished, evidence: {
    review_kind: "live_objective_study", synthesis: { assessment: "model_self_check", answer: "A short argument." },
  } } };
  expect(objectiveOutcome(theory, answered)).toBe("Research answer · Model self-check");
  expect(objectiveOutcome(theory, { ...answered, control_state: "cancelled" })).toBe("Canceled");
  expect(objectiveOutcome(theory, { ...answered, investigation: { ...finished, evidence: {
    ...answered.investigation.evidence, synthesis: { assessment: "model_self_check", answer: " " },
  } } })).toBe("Hypotheses only · no verified quotations");
});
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
it("distinguishes sources on one host without publishing credentials or query strings in labels", () => {
  const path = "/w/w/p/p/research/plan";
  const study = { collected_public_sources: [
    { id: "one", name: "example.org", url: "https://example.org/results/first?format=text" },
    { id: "two", name: "example.org", url: "https://example.org/results/second" },
    { id: "other", name: "Untrusted", url: "https://user@example.org/other" },
  ], citation_audit: [{ claims: [{ evidence_id: "two", quote_matched: true }] }] };
  render(createElement(ObjectiveEvidence, { study, path }));
  expect(screen.getByRole("heading", { name: "example.org/results/first" })).toBeVisible();
  expect(screen.getByRole("link", { name: "Inspect source: example.org/results/second" }))
    .toHaveAttribute("href", path + "?view=resources&record=two");
  expect(screen.queryByText(/format=text/)).toBeNull();
  expect(screen.getAllByRole("link", { name: /Open source/ })).toHaveLength(2);
});
it("rejects reversed and erased deltas even inside the rounding tolerance", () => {
  const baseline = 1e12;
  const candidate = baseline - 2 ** -13;
  for (const delta of [0, baseline - candidate, candidate - baseline]) {
    const numeric = { metric: "mae", k: null, samples: 1, baseline_score: baseline, candidate_score: candidate,
      candidate_minus_baseline: delta, direction: "minimize", baseline_receipt_sha256: "a".repeat(64),
      candidate_receipt_sha256: "b".repeat(64) } as const;
    expect(hasIndependentExperimentResult({ status: "completed", numeric_result: numeric })).toBe(delta < 0);
  }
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

it("distinguishes public search outcomes without overstating legacy receipts", () => {
  render(createElement(ObjectiveOverview, { run, study: {
    public_reference_issues: [
      { reason: "search_blocked_before_dispatch", url: "[public search]" },
      { reason: "search_no_approved_hits", url: "[web search]" },
      { reason: "search_no_matches", url: "[web search]" },
      { reason: "reference_http_status", http_status: 403, url: "https://docs.example/restricted", discovery_provider: "brave" },
      { reason: "reference_pdf_extractor_unavailable", url: "https://docs.example/paper.pdf" },
      { reason: "search_policy_denied", url: "[web search]" },
      { reason: "no_readable_passage", url: "https://docs.example/page", discovery_provider: "brave" },
    ] } }));
  expect(screen.getByText(/blocked before sending/)).toBeVisible();
  expect(screen.getByText(/no results on approved hosts/)).toBeVisible();
  expect(screen.getByText(/no usable results/)).toBeVisible();
  expect(screen.getByText(/Source returned HTTP 403 \(found via Brave\)/)).toBeVisible();
  expect(screen.getByText(/PDF text extraction is unavailable/)).toBeVisible();
  expect(screen.getByText(/dispatch was not verified/)).toBeVisible();
  expect(screen.getByText(/No readable passage \(found via Brave\)/)).toBeVisible();
});

it.each([
  ["invalid_structure", "Research stopped: invalid model response"],
  ["invalid_json", "Research stopped: invalid model response"],
  ["model_budget_reached", "Research stopped at a model limit"],
  [null, "Research stopped; guidance available"],
])("labels the recorded planning outcome %s without inventing a budget failure", (reason, label) => {
  expect(objectiveOutcome(plan, { ...run, investigation: { ...finished, evidence: {
    review_kind: "live_objective_study", research_status: "awaiting_guidance",
    model_limits: reason ? [{ stage: "planning", reason }] : [],
  } } })).toBe(label);
});

it("does not call an active fallback run stopped because the original planner response was invalid", () => {
  const active: ResearchRun = { ...run, investigation: { ...finished, evidence: {
    review_kind: "live_objective_study", proposal_origin: "approved_package_builder_fallback",
    research_status: "awaiting_guidance", model_limits: [{ stage: "planning", reason: "invalid_structure" }],
  } }, experiment: { ...finished, status: "running" } };
  expect(objectiveOutcome(plan, active)).not.toMatch(/stopped/i);
});

it.each([undefined, true])("only projects cleanup when the exact read-side bit is present (%s)", pending => {
  const cancelled: ResearchRun = { ...run, control_state: "cancelled", registered_experiment_cleanup_pending: pending,
    restricted_execution: { status: pending ? "blocked" : "running" } };
  expect(objectiveOutcome(plan, cancelled)).toBe(pending ? "Cancellation accepted; sandbox cleanup pending" : "Canceled");
});

it("counts public URLs separately from retained passages without dropping PDF or project receipts", () => {
  const path = "/w/w/p/p/research/plan";
  const study = { collected_public_sources: [
    { id: "first", name: "Paper", url: "https://example.org/paper.pdf#page=2", excerpt: "First passage", source_kind: "pdf_extracted_passage", page_number: 2 },
    { id: "second", name: "Paper", url: "https://example.org/paper.pdf#page=2", excerpt: "Second passage", source_kind: "pdf_extracted_passage", page_number: 2 },
    { id: "third", name: "Paper", url: "https://example.org/paper.pdf", excerpt: "Third passage", source_kind: "pdf_extracted_passage", page_number: 3 },
  ], specialists: [{ evidence: [{ id: "memo", name: "Project memo" }] }],
  citation_audit: [{ claims: [{ evidence_id: "second", claim: "Second passage claim", quote_matched: true }] }] };
  render(createElement(ObjectiveEvidence, { path, study }));
  const coverage = within(screen.getByLabelText("Evidence coverage"));
  expect(coverage.getByText("Distinct public URLs").nextElementSibling).toHaveTextContent("1");
  expect(coverage.getByText("Retained public excerpts").nextElementSibling).toHaveTextContent("3");
  expect(coverage.getByText("Project source receipts").nextElementSibling).toHaveTextContent("1");
  const sources = within(screen.getByRole("region", { name: "Recorded sources" }));
  expect(sources.getByText("4 of 4 source receipts match")).toBeVisible();
  expect(sources.getAllByRole("article")).toHaveLength(4);
  expect(within(screen.getByRole("region", { name: "Citation checks" })).getByRole("link", { name: /Inspect source/ })).toHaveAttribute("href", path + "?view=resources&record=second");
  fireEvent.change(sources.getByRole("textbox", { name: "Find sources" }), { target: { value: "Second passage" } });
  expect(sources.getByText("1 of 4 source receipts match")).toBeVisible();
});

it("separates an exactly retrieved public source from a verified supporting passage", () => {
  const url = "https://arxiv.org/html/1234v1";
  const other = "https://arxiv.org/html/5432v1";
  const undated = "https://arxiv.org/html/9999v1";
  const unhashed = "https://arxiv.org/html/8888v1";
  const receipt = { url, excerpt: "A retained passage", excerpt_sha256: "a".repeat(64), retrieved_at: "2026-12-17T18:00:00Z" };
  const resources = [url, other, undated, unhashed, url + " and " + other];
  render(createElement(ObjectiveOverview, { run, study: {
    collected_public_sources: [
      { ...receipt, id: "exact" }, { ...receipt, id: "undated", url: undated, retrieved_at: null },
      { ...receipt, id: "unhashed", url: unhashed, excerpt_sha256: "invalid" },
    ],
    resource_matches: resources.map(resource => ({ resource, status: "no_match", source_ids: [] })),
  } }));
  expect(screen.getByText("Requested source retrieved; supporting passage not verified.", { exact: false })).toBeVisible();
  expect(screen.getAllByText("No matching passage", { exact: false })).toHaveLength(4);
});
