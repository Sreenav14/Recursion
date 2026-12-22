import { render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { ResearchRun } from "../../lib/research";
import { RunJourney } from "./RunJourney";

it("shows the specific setup action before investigation starts", () => {
  const setupDetail = "Choose a prepared development dataset.";
  render(<RunJourney run={null} path="/research/test" experimentRequested setupDetail={setupDetail}
    review={{ status: "pending", reason: null, requested_at: "", decided_at: null,
      project_has_review_profile: false, automatic_setup_blocker: "select_development_dataset" }} />);
  expect(screen.getAllByText(setupDetail)).toHaveLength(2);
  expect(screen.getByText(/waiting for independent review/)).toBeVisible();
  expect(screen.queryByText(/Check the recorded stages/)).not.toBeInTheDocument();
});

it("explains a pending setup without inventing execution or a score", () => {
  render(<RunJourney run={null} path="/research/test" experimentRequested modelBlocked
    review={{ status: "pending", reason: null, requested_at: "", decided_at: null, project_has_review_profile: false }} />);
  expect(screen.getByRole("heading", { name: "Evaluation setup blocked" })).toBeVisible();
  const stages = screen.getByRole("list", { name: "Research stages" });
  expect(within(stages).getByText("Needs an approved dataset and baseline")).toBeVisible();
  expect(within(stages).getByText("No sandbox run recorded")).toBeVisible();
  expect(within(stages).getByText("No verified score yet")).toBeVisible();
  expect(screen.queryByLabelText("Recorded run metrics")).not.toBeInTheDocument();
});

it.each([
  ["invalid_structure", undefined, true],
  ["invalid_json", undefined, true],
  ["invalid_structure", "approved_package_builder_fallback", false],
  ["model_budget_reached", undefined, false],
] as const)("distinguishes a recorded planner failure (%s, %s) from a completed investigation", (reason, proposal_origin, blocked) => {
  const run: ResearchRun = {
    plan_id: "test", plan_sha256: "a".repeat(64), control_state: "running", control_revision: 1,
    investigation: { status: "succeeded", attempt: 1, error: null, evidence: {
      research_status: "awaiting_guidance", proposal_origin, model_limits: [{ stage: "planning", reason }],
    } },
    experiment: { status: "succeeded", attempt: 1, evidence: null, error: null },
  };
  render(<RunJourney run={run} path="/research/test" experimentRequested={false} />);
  const stages = screen.getByRole("list", { name: "Research stages" });
  const row = within(stages).getByText("Investigation").closest("li")!;
  expect(row).toHaveTextContent(blocked ? "Blocked" : "Complete");
  if (blocked) {
    expect(screen.getByRole("heading", { name: "Investigation stopped: invalid model response" })).toBeVisible();
    expect(row).not.toHaveTextContent("Results saved");
  }
});

it("counts only independently verified iterations and never calls scoring complete early", () => {
  const lane = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  const run: ResearchRun = {
    plan_id: "test", plan_sha256: "a".repeat(64), control_state: "running", control_revision: 1,
    investigation: lane, experiment: lane,
    experiment_history: { iterations: [
      { iteration: 1, candidate_version_sha256: "b".repeat(64), status: "completed",
        result: { cases: 16, baseline_correct: 11, candidate_correct: 9,
          baseline_receipt_sha256: "c".repeat(64), candidate_receipt_sha256: "d".repeat(64) } },
      { iteration: 2, candidate_version_sha256: "e".repeat(64), status: "scoring" },
    ] },
  };
  render(<RunJourney run={run} path="/research/test" experimentRequested />);
  expect(screen.getByRole("heading", { name: "Independent score in progress" })).toBeVisible();
  expect(screen.getByRole("link", { name: "Follow independent score" })).toHaveAttribute("href", "/research/test?view=experiments");
  expect(screen.getByRole("heading", { name: "Stage journal" })).toBeVisible();
  const stages = screen.getByRole("list", { name: "Research stages" });
  const currentStage = stages.querySelector('[aria-current="step"]');
  expect(currentStage).toHaveTextContent("Independent score");
  expect(within(stages).getAllByRole("listitem")).toHaveLength(5);
  expect(screen.getByText("Experiment admission recorded")).toBeVisible();
  expect(screen.getByText("1 / 2")).toBeVisible();
  expect(screen.getByRole("heading", { name: "Latest verified comparison · Iteration 1" })).toBeVisible();
  const comparisonHeading = screen.getByRole("heading", { name: "Latest verified comparison · Iteration 1" });
  const stageHeading = screen.getByRole("heading", { name: "Stage journal" });
  expect(comparisonHeading.compareDocumentPosition(stageHeading) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  const scores = within(screen.getByLabelText("Latest verified scores"));
  expect(scores.getByText("11 / 16")).toBeVisible();
  expect(scores.getByText("9 / 16")).toBeVisible();
  expect(screen.getByRole("link", { name: "View experiment evidence" })).toHaveAttribute("href", "/research/test?view=experiments");
});

it.each([
  ["paused", "Run paused", "Paused"],
  ["cancelled", "Run canceled", "Stopped"],
] as const)("does not show active work in a %s run", (control_state, heading, stageLabel) => {
  const lane = { status: "running", attempt: 1, evidence: null, error: null } as const;
  const run: ResearchRun = {
    plan_id: "test", plan_sha256: "a".repeat(64), control_state, control_revision: 2,
    investigation: lane, experiment: { ...lane, status: "succeeded" },
    experiment_history: { iterations: [
      { iteration: 1, candidate_version_sha256: "b".repeat(64), status: "scoring" },
    ] },
  };
  render(<RunJourney run={run} path="/research/test" experimentRequested />);
  expect(screen.getByRole("heading", { name: heading })).toBeVisible();
  const stages = screen.getByRole("list", { name: "Research stages" });
  expect(within(stages).queryByText("In progress")).not.toBeInTheDocument();
  expect(stages.querySelector('[aria-current="step"]')).toBeNull();
  expect(screen.queryByRole("link", { name: /^(Follow|Inspect) / })).not.toBeInTheDocument();
  expect(within(stages).getAllByText(stageLabel)).toHaveLength(2);
  expect(within(stages).getByText("Last recorded: Worker is active")).toBeVisible();
  expect(within(stages).getByText("Last recorded: Evaluator is processing results")).toBeVisible();
  expect(within(stages).getByText("Execution recorded")).toBeVisible();
});

it("only displays numeric outcomes when independently verified, retaining the newest valid iteration", () => {
  const lane = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  const result = { metric: "mae", k: null, samples: 8, baseline_score: 4.25, candidate_score: 2.5,
    direction: "minimize", candidate_minus_baseline: -1.75, baseline_receipt_sha256: "c".repeat(64),
    candidate_receipt_sha256: "d".repeat(64) } as const;
  const run: ResearchRun = { plan_id: "test", plan_sha256: "a".repeat(64), control_state: "running",
    control_revision: 1, investigation: lane, experiment: lane, experiment_history: { iterations: [
      { iteration: 3, candidate_version_sha256: "e".repeat(64), status: "completed",
        numeric_result: { ...result, candidate_receipt_sha256: result.baseline_receipt_sha256 } },
      { iteration: 1, candidate_version_sha256: "b".repeat(64), status: "completed", numeric_result: result },
    ] } };
  const { rerender } = render(<RunJourney run={run} path="/research/test" experimentRequested />);
  const scores = within(screen.getByLabelText("Latest verified scores"));
  expect(screen.getByRole("heading", { name: "Latest verified comparison · Iteration 1" })).toBeVisible();
  const comparisonHeading = screen.getByRole("heading", { name: "Latest verified comparison · Iteration 1" });
  const stageHeading = screen.getByRole("heading", { name: "Stage journal" });
  expect(comparisonHeading.compareDocumentPosition(stageHeading) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByText("MAE · 8 samples · Lower is better")).toBeVisible();
  expect(scores.getByText("4.25")).toBeVisible();
  expect(scores.getByText("2.5")).toBeVisible();
  rerender(<RunJourney run={{ ...run, experiment_history: { iterations: run.experiment_history!.iterations.slice(0, 1) } }}
    path="/research/test" experimentRequested />);
  expect(screen.queryByLabelText("Latest verified scores")).not.toBeInTheDocument();
});
it.each([
  ["objective_workspace_incomplete", "No executable candidate admitted", "No generated candidate passed the pre-sandbox checks."],
  ["object_candidate_missing", "No executable candidate admitted", "The investigation did not produce executable code."],
  ["object_evaluation_proposal_missing", "Evaluation proposal missing", "The investigation did not produce a valid evaluation proposal. No sandbox experiment was queued."],
  ["object_evaluation_review_required", "Independent approval required", "The exact comparison is not approved for execution. No sandbox experiment was queued."],
  ["object_review_candidate_unapproved", "Waiting for independent approval", "The sandbox has not started. Independent approval is required before execution."],
] as const)("distinguishes a successful investigation from a pre-sandbox blocker (%s)", (reason_code, heading, detail) => {
  const lane = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  const run: ResearchRun = { plan_id: "test", plan_sha256: "a".repeat(64), control_state: "running",
    control_revision: 1, investigation: lane, experiment: lane, restricted_execution: { status: "blocked", reason_code } };
  render(<RunJourney run={run} path="/research/test" experimentRequested
    review={{ status: "approved", reason: null, requested_at: "", decided_at: null }} />);
  expect(screen.getByRole("heading", { name: heading })).toBeVisible();
  expect(screen.getByText("Evaluator approved this plan")).toBeVisible();
  expect(screen.getByText(detail)).toBeVisible();
  expect(screen.getByRole("link", { name: "Inspect sandbox requirements" })).toHaveAttribute("href", "/research/test?view=sandboxes");
  expect(screen.getByText("No verified score yet")).toBeVisible();
  expect(screen.queryByText(/recorded an approved model limit/)).not.toBeInTheDocument();
});

it("reports a model limit only when recorded, without claiming it caused candidate rejection", () => {
  const lane = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  const run: ResearchRun = { plan_id: "test", plan_sha256: "a".repeat(64), control_state: "running",
    control_revision: 1, investigation: { ...lane, evidence: { model_limits: [{ reason: "model_budget_reached" }] } },
    experiment: lane, restricted_execution: { status: "blocked", reason_code: "objective_workspace_incomplete" } };
  render(<RunJourney run={run} path="/research/test" experimentRequested />);
  expect(screen.getByText("No generated candidate passed the pre-sandbox checks. The investigation also recorded an approved model limit.")).toBeVisible();
});
it("shows the verified terminal experiment instead of a later wall limit, but not for an active successor", () => {
  const lane = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  const result = { metric: "mae", k: null, samples: 8, baseline_score: 4.25, candidate_score: 2.5,
    direction: "minimize", candidate_minus_baseline: -1.75, baseline_receipt_sha256: "c".repeat(64),
    candidate_receipt_sha256: "d".repeat(64) } as const;
  const first = { iteration: 1, candidate_version_sha256: "b".repeat(64), status: "completed", numeric_result: result,
    stopping_reason: "development_improvement_threshold_met" } as const;
  const run: ResearchRun = { plan_id: "test", plan_sha256: "a".repeat(64), control_state: "running",
    control_revision: 1, investigation: lane, experiment: lane, stop_reason: "wall_time_limit",
    registered_experiment_pending: false, experiment_history: { iterations: [first] } };
  const { rerender } = render(<RunJourney run={run} path="/research/test" experimentRequested />);
  expect(screen.getByRole("heading", { name: "Experiment complete" })).toBeVisible();
  expect(screen.getByText(/verified score and a recorded decision to stop/)).toBeVisible();
  rerender(<RunJourney run={{ ...run, registered_experiment_pending: true,
    experiment_history: { iterations: [first, { iteration: 2, candidate_version_sha256: "e".repeat(64), status: "scoring" }] } }}
    path="/research/test" experimentRequested />);
  expect(screen.getByRole("heading", { name: "Independent score in progress" })).toBeVisible();
  expect(screen.queryByRole("heading", { name: "Experiment complete" })).toBeNull();
});

it("keeps the outcome heading mounted as a polite announcement through a run transition", () => {
  const path = "/research/test";
  const { rerender } = render(<RunJourney run={null} path={path} experimentRequested={false} />);
  const outcome = screen.getByRole("heading", { name: "Not started" });
  expect(outcome).toHaveAttribute("aria-live", "polite");
  expect(outcome).toHaveAttribute("aria-atomic", "true");
  const lane = { status: "running", attempt: 1, evidence: null, error: null } as const;
  const run: ResearchRun = { plan_id: "test", plan_sha256: "a".repeat(64), control_state: "cancelled",
    control_revision: 2, investigation: lane, experiment: lane };
  rerender(<RunJourney run={run} path={path} experimentRequested={false} />);
  expect(screen.getByRole("heading", { name: "Run canceled" })).toBe(outcome);
});

it.each([
  ["objective_model_route_or_provider_failed", "The worker could not complete a usable model response. Inspect the investigation before retrying."],
  ["objective_model_outcome_uncertain", "The model call's outcome and usage could not be confirmed. Check its receipt before retrying."],
  ["objective_model_provider_configuration_rejected", "The model route could not run with the current provider configuration. Check the configured provider and account before retrying."],
  ["objective_model_provider_request_or_response_rejected", "The model request failed or the reply was unusable. Inspect the investigation before retrying."],
  ["objective_project_evidence_unavailable", "A project source this investigation relied on could no longer be verified. Check the project's sources before retrying."],
  ["objective_model_runtime_unavailable", "The research worker has no approved model runtime available. Check the worker setup before retrying."],
  ["internal private provider text", "Worker reported a failure"],
])("shows a safe investigation failure description for %s", (error, detail) => {
  const run: ResearchRun = {
    plan_id: "test", plan_sha256: "a".repeat(64), control_state: "running", control_revision: 1,
    investigation: { status: "failed", attempt: 1, evidence: null, error },
    experiment: { status: "succeeded", attempt: 1, evidence: null, error: null },
  };
  render(<RunJourney run={run} path="/research/test" experimentRequested={false} />);
  expect(screen.getByRole("heading", { name: "Work stopped during investigation" })).toBeVisible();
  expect(within(screen.getByRole("list", { name: "Research stages" })).getByText(detail)).toBeVisible();
  expect(screen.getByRole("link", { name: "Inspect investigation" })).toHaveAttribute("href", "/research/test?view=agents");
  expect(screen.queryByText(error)).not.toBeInTheDocument();
  if (error.startsWith("objective_")) {
    expect(screen.getAllByText(detail)).toHaveLength(2);
    expect(screen.queryByText(/Reviewing criteria is not/)).not.toBeInTheDocument();
  }
});

it.each([
  ["revision_request_not_completed", "The revision did not complete."],
  ["revision_diagnostics_arrived_after_queue", "A workspace diagnostic changed after the revision was queued."],
  ["revision_authorization_unavailable", "Revision authorization was unavailable when the worker picked it up."],
  ["revision_request_changed", "The planned revision no longer matched the queued request."],
])("keeps the last verified comparison without presenting %s as success", (reason, explanation) => {
  const lane = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  const run: ResearchRun = {
    plan_id: "test", plan_sha256: "a".repeat(64), control_state: "running", control_revision: 1,
    investigation: lane, experiment: lane,
    experiment_history: { stopping_reason: reason, iterations: [{
      iteration: 1, candidate_version_sha256: "b".repeat(64), status: "completed",
      result: { cases: 16, baseline_correct: 11, candidate_correct: 9,
        baseline_receipt_sha256: "c".repeat(64), candidate_receipt_sha256: "d".repeat(64) },
      stopping_reason: reason, revision_decision: { action: "stop", reason },
    }] },
  };
  render(<RunJourney run={run} path="/research/test" experimentRequested />);
  expect(screen.getByRole("heading", { name: "Revision did not complete" })).toBeVisible();
  expect(screen.getByText(/No revised candidate was scored/)).toBeVisible();
  expect(screen.getByText((_, node) => node?.textContent?.startsWith("The previous comparison has a verified score. " + explanation) === true && node?.tagName === "P")).toBeVisible();
  expect(screen.getByText(/Last scored comparison.*stages complete/)).toBeVisible();
  const review = screen.getByRole("link", { name: "Review last scored comparison" });
  expect(review).toHaveAttribute("href", "/research/test?view=experiments");
  expect(review.closest(".research-next-step")).not.toBeNull();
  review.focus();
  expect(review).toHaveFocus();
  expect(screen.queryByRole("button", { name: /Retry|Start/i })).not.toBeInTheDocument();
  expect(screen.queryByText(/^Progress.*stages complete/)).not.toBeInTheDocument();
  expect(within(screen.getByLabelText("Latest verified scores")).getByText("11 / 16")).toBeVisible();
  expect(screen.queryByRole("heading", { name: "Experiment complete" })).not.toBeInTheDocument();
});

it("announces pending, queued, and reconciling sandbox work without calling it running", () => {
  const lane = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  const run: ResearchRun = {
    plan_id: "test", plan_sha256: "a".repeat(64), control_state: "running", control_revision: 1,
    investigation: lane, experiment: lane, registered_experiment_pending: true,
  };
  const { rerender } = render(<RunJourney run={run} path="/research/test" experimentRequested />);
  const heading = screen.getByRole("heading", { name: "Experiment work pending" });
  expect(heading).toHaveAttribute("aria-live", "polite");
  for (const [status, title] of [
    ["queued", "Sandbox run queued"],
    ["reconciling", "Checking sandbox run after an interruption"],
    ["running", "Sandbox run in progress"],
  ] as const) {
    rerender(<RunJourney run={{ ...run, experiment_history: { iterations: [
      { iteration: 1, candidate_version_sha256: "b".repeat(64), status },
    ] } }} path="/research/test" experimentRequested />);
    expect(screen.getByRole("heading", { name: title })).toBe(heading);
    expect(screen.getByRole("list", { name: "Research stages" }).querySelector('[aria-current="step"]')).toHaveTextContent("Sandbox run");
  }
});

it.each(["partial", "completed"] as const)("keeps the lane complete while reporting a %s research result", (research_status) => {
  const lane = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  const run: ResearchRun = {
    plan_id: "test", plan_sha256: "a".repeat(64), control_state: "running", control_revision: 1,
    investigation: { ...lane, evidence: { review_kind: "live_objective_study", research_status, hypotheses: [{ id: "one" }] } },
    experiment: lane,
  };
  render(<RunJourney run={run} path="/research/test" experimentRequested={false} />);
  const partial = research_status === "partial";
  expect(screen.getByRole("heading", { name: partial ? "Partial research results" : "Investigation recorded" })).toBeVisible();
  expect(screen.getByText(partial ? /The investigation saved partial results/ : /Your team proposed 1 idea/)).toBeVisible();
  expect(screen.getByText(partial ? /what remains unresolved/ : /which ideas have supporting evidence/)).toBeVisible();
  expect(screen.getByRole("link", { name: "Open findings" })).toHaveAttribute("href", "/research/test?view=findings");
  expect(screen.getByText(/Progress.*3 of 3 stages complete/)).toBeInTheDocument();
});

it("labels cached stage and verified scores as last recorded when the run refresh fails", () => {
  const lane = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  const run: ResearchRun = {
    plan_id: "test", plan_sha256: "a".repeat(64), control_state: "running", control_revision: 1,
    investigation: lane, experiment: lane,
    experiment_history: { iterations: [{
      iteration: 1, candidate_version_sha256: "b".repeat(64), status: "completed",
      result: { cases: 16, baseline_correct: 11, candidate_correct: 9,
        baseline_receipt_sha256: "c".repeat(64), candidate_receipt_sha256: "d".repeat(64) },
    }, { iteration: 2, candidate_version_sha256: "e".repeat(64), status: "running" }] },
  };
  const { rerender } = render(<RunJourney run={run} path="/research/test" experimentRequested stale />);
  expect(screen.getByText("Last recorded status")).toBeVisible();
  expect(screen.getByText("Check the connection before acting on this last recorded status.")).toBeVisible();
  expect(screen.getByRole("link", { name: "Inspect last recorded sandbox run" })).toHaveAttribute("href", "/research/test?view=sandboxes");
  expect(screen.queryByText("Follow the stage that's active now.")).not.toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent(/last successful check/);
  expect(screen.getByRole("heading", { name: "Sandbox run in progress" })).toBeVisible();
  expect(within(screen.getByLabelText("Latest verified scores")).getByText("11 / 16")).toBeVisible();
  rerender(<RunJourney run={run} path="/research/test" experimentRequested />);
  expect(screen.queryByText("Last recorded status")).not.toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Follow sandbox run" })).toBeVisible();
  expect(screen.queryByText(/Could not refresh this run/)).not.toBeInTheDocument();
});

it("shows only verified comparisons while an independent successor queues, recovers, and scores", () => {
  const path = "/research/test";
  const done = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  const base: ResearchRun = {
    plan_id: "test", plan_sha256: "a".repeat(64), control_state: "running", control_revision: 1,
    investigation: done, experiment: done, registered_experiment_pending: true,
  };
  const first = {
    iteration: 1, candidate_version_sha256: "b".repeat(64), status: "completed",
    result: { cases: 16, baseline_correct: 11, candidate_correct: 9,
      baseline_receipt_sha256: "c".repeat(64), candidate_receipt_sha256: "d".repeat(64) },
    revision_decision: { action: "revise", candidate_version_sha256: "e".repeat(64) },
  } as const;
  const revised = { iteration: 2, candidate_version_sha256: "e".repeat(64) };
  const { rerender } = render(<RunJourney run={base} path={path} experimentRequested />);
  const liveHeading = screen.getByRole("heading", { name: "Experiment work pending" });
  expect(liveHeading).toHaveAttribute("aria-live", "polite");
  expect(screen.queryByLabelText("Latest verified scores")).not.toBeInTheDocument();

  for (const [status, label] of [
    ["queued", "Sandbox run queued"],
    ["reconciling", "Checking sandbox run after an interruption"],
    ["scoring", "Independent score in progress"],
  ] as const) {
    rerender(<RunJourney run={{ ...base, experiment_history: { iterations: [first, { ...revised, status }] } }}
      path={path} experimentRequested />);
    expect(screen.getByRole("heading", { name: label })).toBe(liveHeading);
    expect(screen.getByRole("heading", { name: /Latest verified comparison.*Iteration 1/ })).toBeVisible();
    const scores = within(screen.getByLabelText("Latest verified scores"));
    expect(scores.getByText("9 / 16")).toBeVisible();
    expect(scores.queryByText("12 / 16")).not.toBeInTheDocument();
  }

  rerender(<RunJourney run={{ ...base, registered_experiment_pending: false, experiment_history: { iterations: [
    first, { ...revised, status: "completed", stopping_reason: "development_improvement_threshold_met",
      result: { ...first.result, candidate_correct: 12, baseline_receipt_sha256: "1".repeat(64), candidate_receipt_sha256: "2".repeat(64) } },
  ] } }} path={path} experimentRequested />);
  expect(screen.getByRole("heading", { name: "Experiment complete" })).toBe(liveHeading);
  expect(screen.getByRole("heading", { name: /Latest verified comparison.*Iteration 2/ })).toBeVisible();
  expect(within(screen.getByLabelText("Latest verified scores")).getByText("12 / 16")).toBeVisible();
  expect(screen.getByRole("link", { name: "View experiment evidence" })).toHaveAttribute("href", path + "?view=experiments");
});
