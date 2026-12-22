import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { ApiError } from "../../lib/problem";
import type { ResearchLaneEvent, ResearchPlan, ResearchRun } from "../../lib/research";
import type { Page, ProjectScope } from "../../lib/types";
import { RecordedActivity, ResearchWorkspace } from "./ResearchWorkspace";
import { objectiveOutcome, ObjectiveOverview } from "./ObjectiveRunViews";

const client = vi.hoisted(() => ({ downloadObjectiveReport: vi.fn(), publishReferenceWorkspace: vi.fn(), developmentInputsAvailable: vi.fn().mockResolvedValue(false), getPythonPlanReview: vi.fn().mockResolvedValue(null), requestPythonPlanReview: vi.fn(), revokePythonPlanAuthorization: vi.fn(), getResearchRun: vi.fn(), getResearchSource: vi.fn(), commandResearchRun: vi.fn(), cancelRegisteredExperiment: vi.fn(),
  reviseResearchPlan: vi.fn(), uploadRepository: vi.fn(), approveResearchPlan: vi.fn(), startResearchExecution: vi.fn(),
  importDevelopmentInputs: vi.fn(), getDatasetImport: vi.fn(), importedVersion: vi.fn(), getResearchPlan: vi.fn(),
  researchActivity: vi.fn<(
    scope: ProjectScope, planId: string, before?: string, signal?: AbortSignal
  ) => Promise<Page<ResearchLaneEvent>>>().mockResolvedValue({ items: [], next_cursor: null }) }));
vi.mock("../../api/session", () => ({ useSession: () => ({ client }) }));

it.each([
  [false, /has not confirmed an eligible no-spend model route/],
  [undefined, /Automatic start readiness is not confirmed/],
] as const)("fails closed for a Python plan with automatic model capability %s", async (capability, message) => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "python-guard", revision: 1, domain: "greenfield_engineering", objective: "Compare numerical forecasts",
    scope: [], findings: [], hypothesis: null, next_action: "Review the plan.",
    state: "plan_ready", snapshot_id: null, plan_sha256: "a".repeat(64), generate_workspace: true,
    python_evaluation_draft: true, require_objective_completeness: true,
  };
  client.getResearchRun.mockResolvedValueOnce(null);
  const approvals = client.approveResearchPlan.mock.calls.length;
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove canAuthorizeBudget
      objectiveModelReady localObjectiveModels pythonExperimentAvailable publicReferencesEnabled
      automaticPythonModelAvailable={capability} />
  </QueryClientProvider>);
  expect(await screen.findByRole("button", { name: /^Approve and start$/ })).toBeDisabled();
  expect(screen.getByText(message)).toBeVisible();
  expect(screen.queryByText(/configured Luna route is not verified zero-cost/)).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Prepare evaluation only" })).toBeEnabled();
  expect(screen.queryByRole("checkbox", { name: /Read up to three public/ })).toBeNull();
  expect(client.approveResearchPlan).toHaveBeenCalledTimes(approvals);
});

it("discloses a missing experiment route and prevents investigation-only approval", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "required-experiment", revision: 1, domain: "algorithm_experimentation", objective: "Compare candidates",
    scope: [], findings: [], hypothesis: null, next_action: "Review the plan.",
    state: "plan_ready", snapshot_id: null, plan_sha256: "a".repeat(64), experiment_required: true,
    experimental_execution_scope: { mode: "unsupported", requirement: "required", runtime: "Not selected.",
      evaluation: "No independent evaluation route selected.", blockers: ["Select an independent workflow."] },
  };
  client.getResearchRun.mockResolvedValueOnce(null);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan} canApprove /></QueryClientProvider>);
  const summary = screen.getByRole("region", { name: "Proposed experimental execution scope" });
  expect(within(summary).getByRole("alert")).toHaveTextContent("Select an independent workflow.");
  expect(within(summary).getByRole("status")).toHaveTextContent(/development dataset, reference baseline, and matching evaluation contract/i);
  expect(await screen.findByRole("button", { name: /start offline review/i })).toBeDisabled();
});

it("shows the source of a resource lead and separates unresolved needs", () => {
  const run = { investigation: { status: "succeeded" } } as ResearchRun;
  render(<ObjectiveOverview run={run} study={{
    resource_matches: [{ resource: "Retention", required: true, source_ids: ["chunk"] },
      { resource: "Benchmark", required: false, source_ids: [] }],
    collected_project_sources: [{ id: "chunk", name: "Design notes" }], public_lookup: "not_authorized",
  }} />);
  expect(screen.getByText(/Required · Design notes/)).toBeVisible();
  expect(screen.getByText(/Optional · No matching passage/)).toBeVisible();
  expect(screen.getByText(/Public lookup disabled/)).toBeVisible();
});

it("distinguishes a finished offline check from specialist research", () => {
  const lane = { status: "succeeded", attempt: 1, error: null, evidence: null } as const;
  const run: ResearchRun = {
    plan_id: "review", plan_sha256: "a".repeat(64), control_state: "running", control_revision: 2,
    mode: "objective_review", experiment: lane, investigation: { ...lane, evidence: {
      review_kind: "project_memory", observation: "No matching completed project outcomes were found.",
    } },
  };
  expect(objectiveOutcome({ domain: "exploratory_research" } as ResearchPlan, run)).toBe("Offline review complete");
  render(<ObjectiveOverview run={run} study={null} />);
  expect(screen.getByText(/No specialists ran/)).toBeVisible();
  expect(screen.queryByText(/Research activity will appear/)).toBeNull();
});

it("labels a completed objective criteria review without calling it an executed experiment", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const item = { id: "criteria", lane: "experiment", status: "succeeded", attempt: 1, occurred_at: "2026-01-01T00:00:02Z" } as const;
  client.researchActivity.mockResolvedValueOnce({ items: [item], next_cursor: null });
  render(<QueryClientProvider client={new QueryClient()}>
    <RecordedActivity scope={scope} planId="criteria-only" running={false} changed="" objectiveReview />
  </QueryClientProvider>);
  expect(await screen.findByText(/^Evaluation criteria review . Completed . Attempt 1$/)).toBeVisible();
  expect(screen.queryByText(/^Experiment . Completed/)).toBeNull();
});

it("keeps the last activity page on failed refresh, then replaces it without repeated events", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const event = { id: "2", lane: "experiment", status: "succeeded", attempt: 1, occurred_at: "2026-01-01T00:00:02Z" } as const;
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  cache.setQueryData(["research-activity", "w", "p", "activity-test", null], { items: [event, event], next_cursor: null });
  client.researchActivity.mockRejectedValueOnce(new Error("Connection lost"));
  render(<QueryClientProvider client={cache}>
    <RecordedActivity scope={scope} planId="activity-test" running={false} changed="" />
  </QueryClientProvider>);
  expect(await screen.findByText(/Showing the last recorded activity/)).toBeVisible();
  expect(screen.getAllByText("Experiment · Completed · Attempt 1")).toHaveLength(1);
  client.researchActivity.mockResolvedValueOnce({ items: [{ ...event, id: "3", status: "failed" }], next_cursor: null });
  fireEvent.click(screen.getByRole("button", { name: "Refresh activity" }));
  expect(await screen.findByText("Experiment · Failed · Attempt 1")).toBeVisible();
  expect(screen.queryByText("Experiment · Completed · Attempt 1")).toBeNull();
});

it("clears cached activity if access is denied", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const event = { id: "2", lane: "experiment", status: "succeeded", attempt: 1, occurred_at: "2026-01-01T00:00:02Z" } as const;
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  cache.setQueryData(["research-activity", "w", "p", "denied-activity", null], { items: [event], next_cursor: null });
  client.researchActivity.mockRejectedValueOnce(new ApiError({
    type: "about:blank", title: "Not Found", detail: "Research run not found.", status: 404,
    code: "RESOURCE_NOT_FOUND", request_id: "test",
  }));
  render(<QueryClientProvider client={cache}>
    <RecordedActivity scope={scope} planId="denied-activity" running={false} changed="" />
  </QueryClientProvider>);
  expect(await screen.findByText("Research run not found.")).toBeVisible();
  expect(screen.queryByText("Experiment · Completed · Attempt 1")).toBeNull();
});

it("keeps activity bounded when the server has 50,000 events", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.researchActivity.mockImplementation(async (_scope, _planId, before) => {
    const next = before ? Number(before) - 1 : 50_000;
    const items: ResearchLaneEvent[] = Array.from({ length: Math.min(next, 25) }, (_, index) => ({
      id: String(next - index), lane: "experiment", status: "succeeded", attempt: next - index,
      occurred_at: "2026-01-01T00:00:02Z",
    }));
    return { items, next_cursor: next > items.length ? items.at(-1)!.id : null };
  });
  render(<QueryClientProvider client={cache}>
    <RecordedActivity scope={scope} planId="big-history" running={false} changed="" />
  </QueryClientProvider>);
  expect(await screen.findByText("Experiment · Completed · Attempt 50000")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Load earlier activity" }));
  expect(await screen.findByText("Experiment · Completed · Attempt 49975")).toBeVisible();
  expect(screen.getByRole("heading", { name: "Recorded activity" })).toHaveFocus();
  expect(screen.getByText("Activity page 2 · 25 recorded events")).toBeVisible();
  expect(screen.queryByText("Experiment · Completed · Attempt 50000")).toBeNull();
  expect(screen.getAllByRole("listitem")).toHaveLength(25);
  expect(client.researchActivity).toHaveBeenLastCalledWith(scope, "big-history", "49976", expect.any(AbortSignal));
  fireEvent.click(screen.getByRole("button", { name: "Back to newer activity" }));
  expect(await screen.findByText("Experiment · Completed · Attempt 50000")).toBeVisible();
  client.researchActivity.mockResolvedValue({ items: [], next_cursor: null });
});

it("reviews and approves an objective-only plan without a repository", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "objective-only", revision: 1, domain: "greenfield_engineering", objective: "Design a new scheduling tool",
    title: "Greenfield engineering", snapshot_id: null, scope: [], findings: [], hypothesis: null,
    next_action: "Approve to start review", state: "plan_ready", plan_sha256: "a".repeat(64),
    research_questions: ["Which design satisfies the scheduling constraints?"],
    objective_understanding: { clarification_answers: [], interpretation: {
      intent: "Compare schedulers", problem: "Preserve timing guarantees",
      expected_outcomes: ["A design"], deliverables: ["Recommendation"], declared_constraints: [],
      explicit_constraint_quotes: [], inferred_constraints: [], assumptions: [], unspecified_information: [],
      success_criteria: ["Explain scheduling delays"], clarifying_questions: [],
      needs: [{ resource: "Workload traces", purpose: "Estimate delays under load.", required: false }],
    } },
  };
  const queued = { status: "queued", attempt: 0, evidence: null, error: null } as const;
  client.getResearchRun.mockResolvedValue(null);
  client.approveResearchPlan.mockResolvedValue({
    plan_id: plan.id, plan_sha256: plan.plan_sha256, investigation: queued, experiment: queued,
    control_state: "running", control_revision: 0, mode: "objective_review",
  } satisfies ResearchRun);
  window.history.replaceState(null, "", "/w/w/p/p/research/objective-only");
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove modelReadiness="Offline review" />
  </QueryClientProvider>);
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Greenfield engineering");
  expect(screen.getByText("Workload traces")).toBeVisible();
  expect(screen.getByText("Estimate delays under load.")).toBeVisible();
  expect(screen.getByText(plan.objective)).toBeVisible();
  const question = screen.getByText("Which design satisfies the scheduling constraints?");
  expect(question).not.toBeVisible();
  const planDisclosure = question.closest("details");
  expect(planDisclosure).not.toBeNull();
  planDisclosure!.open = true;
  expect(question).toBeVisible();
  expect(await screen.findByText(/Offline review only checks prior project results/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Start offline review" }));
  expect(await screen.findByText("Evaluation criteria review")).toBeVisible();
  expect(client.approveResearchPlan).toHaveBeenCalledWith(scope, plan);
});

it("does not repeat approval when the response is lost and status is inconclusive", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "uncertain-approval", revision: 2, domain: "exploratory_research", objective: "Compare designs",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: "a".repeat(64),
  };
  client.getResearchRun.mockResolvedValue(null);
  const approvals = client.approveResearchPlan.mock.calls.length;
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  client.approveResearchPlan.mockRejectedValueOnce(new TypeError("response lost"));
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan} canApprove /></QueryClientProvider>);
  const start = await screen.findByRole("button", { name: "Start offline review" });
  fireEvent.click(start);
  fireEvent.click(start);
  const check = await screen.findByRole("button", { name: "Check plan status" });
  const reads = client.getResearchRun.mock.calls.length;
  fireEvent.click(check);
  await waitFor(() => expect(client.getResearchRun.mock.calls.length).toBeGreaterThan(reads));
  expect(screen.getByRole("button", { name: "Start offline review" })).toBeDisabled();
  expect(client.approveResearchPlan).toHaveBeenCalledTimes(approvals + 1);
});

it("recovers the existing run after a conflicting approval without resubmitting", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "conflict", revision: 1, domain: "exploratory_research", objective: "Compare designs",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: "a".repeat(64),
  };
  const queued = { status: "queued", attempt: 0, evidence: null, error: null } as const;
  client.getResearchRun.mockResolvedValueOnce(null).mockResolvedValue({
    plan_id: plan.id, plan_sha256: plan.plan_sha256, investigation: queued, experiment: queued,
    control_state: "running", control_revision: 0, mode: "objective_review",
  } satisfies ResearchRun);
  client.approveResearchPlan.mockRejectedValueOnce(new ApiError({
    type: "about:blank", status: 409, title: "Conflict", code: "MODEL_EXECUTION_CHANGED",
    detail: "The approved execution mode and limits are immutable.", request_id: "req-conflict",
  }));
  const count = client.approveResearchPlan.mock.calls.length;
  window.history.replaceState(null, "", "/w/w/p/p/research/conflict");
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByRole("button", { name: "Start offline review" }));
  expect(await screen.findByText(/Showing the existing run/)).toBeVisible();
  expect(screen.queryByRole("button", { name: "Start offline review" })).toBeNull();
  expect(client.approveResearchPlan.mock.calls.length).toBe(count + 1);
});

it("requires explicit consent to queue a verified-free model run", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "live-objective", revision: 1, domain: "exploratory_research", objective: "Compare documentation approaches",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: "b".repeat(64),
  };
  client.getResearchRun.mockResolvedValue(null);
  client.approveResearchPlan.mockResolvedValue(null);
  window.history.replaceState(null, "", "/w/w/p/p/research/live-objective");
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove objectiveModelReady />
  </QueryClientProvider>);
  const consent = await screen.findByRole("checkbox", { name: /matched project excerpts/ });
  expect(consent).not.toBeChecked();
  expect(screen.queryByRole("button", { name: "Approve and start model research" })).toBeNull();
  fireEvent.click(consent);
  fireEvent.click(screen.getByRole("button", { name: "Approve and start model research" }));
  await waitFor(() => expect(client.approveResearchPlan).toHaveBeenCalledWith(scope, plan, "verified_free"));
});

it("requires a positive explicit dollar cap before starting a paid objective", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "metered-objective", revision: 1, domain: "exploratory_research", objective: "Compare documentation approaches",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: "b".repeat(64),
  };
  client.getResearchRun.mockResolvedValue(null);
  client.approveResearchPlan.mockResolvedValue(null);
  window.history.replaceState(null, "", "/w/w/p/p/research/metered-objective");
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove objectiveModelReady modelRequiresBudget canAuthorizeBudget />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByRole("checkbox", { name: /matched project excerpts/ }));
  const cap = screen.getByRole("textbox", { name: "Authorized spend (USD)" });
  expect(screen.getByRole("spinbutton", { name: "Model call limit" })).toHaveValue(null);
  expect(screen.getByRole("button", { name: "Approve and start model research" })).toBeDisabled();
  fireEvent.change(cap, { target: { value: "0.25" } });
  fireEvent.click(screen.getByRole("button", { name: "Approve up to $0.25 and start" }));
  await waitFor(() => expect(client.approveResearchPlan).toHaveBeenCalledWith(scope, plan, "approved_budget", {
    max_spend_micros: 250_000, max_tokens: 24_000, max_calls: null, max_iterations: 1,
  }));
});

it("uses general research limits and optional public references for local model research", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "local-model-objective", revision: 1, domain: "exploratory_research", objective: "Compare scheduling policies",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: "b".repeat(64),
  };
  client.getResearchRun.mockResolvedValue(null);
  client.approveResearchPlan.mockResolvedValue(null);
  window.history.replaceState(null, "", "/w/w/p/p/research/local-model-objective");
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove objectiveModelReady localObjectiveModels publicReferencesEnabled referenceStorageEnabled />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByRole("checkbox", { name: /matched project excerpts/ }));
  expect(screen.queryByRole("textbox", { name: "Authorized spend (USD)" })).toBeNull();
  expect(screen.getByText(/provider may charge/)).toBeVisible();
  fireEvent.change(screen.getByRole("spinbutton", { name: "Token limit" }), { target: { value: "30000" } });
  fireEvent.change(screen.getByRole("spinbutton", { name: "Follow-up iterations" }), { target: { value: "2" } });
  fireEvent.click(screen.getByRole("checkbox", { name: /Read up to three public HTTPS pages/ }));
  const save = screen.getByRole("checkbox", { name: /Save these excerpts/ });
  expect(save).not.toBeChecked();
  fireEvent.click(save);
  fireEvent.click(screen.getByRole("checkbox", { name: /Read up to three public HTTPS pages/ }));
  expect(screen.queryByRole("checkbox", { name: /Save these excerpts/ })).toBeNull();
  fireEvent.click(screen.getByRole("checkbox", { name: /Read up to three public HTTPS pages/ }));
  expect(screen.getByRole("checkbox", { name: /Save these excerpts/ })).not.toBeChecked();
  fireEvent.click(screen.getByRole("button", { name: "Approve and start model research" }));
  await waitFor(() => expect(client.approveResearchPlan).toHaveBeenCalledWith(scope, plan, "local_development", {
    max_spend_micros: 0, max_tokens: 30_000, max_calls: null, max_iterations: 2,
  }, true));
});

it("shows the pinned prior receipt and the stop reason before report publication", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const digest = "a".repeat(64);
  const plan: ResearchPlan = {
    id: "limited-plan", revision: 1, domain: "controlled_computation", objective: "Deduplicate integers",
    fixture: "controlled_dedup_v1", snapshot_id: null, scope: [], findings: [], hypothesis: null,
    next_action: "Review", state: "scope_proposed", plan_sha256: digest, fixture_sha256: digest,
    work_limits: { max_stages: 2, max_elapsed_seconds: 300 },
    prior_evidence: { plan_id: "prior-plan", plan_sha256: digest, receipt_sha256: digest, objective: "Preserve export order",
      domain: "repository", outcome: "no_qualifying_candidate", evidence: "development" },
  };
  client.getResearchRun.mockResolvedValue({
    plan_id: plan.id, plan_sha256: digest, fixture: plan.fixture,
    investigation: { status: "succeeded", attempt: 1, evidence: {}, error: null },
    experiment: { status: "succeeded", attempt: 1, evidence: { status: "awaiting_followup" }, error: null },
    control_state: "running", control_revision: 0, confirmation_required: true, stop_reason: "stage_limit",
  } satisfies ResearchRun);
  window.history.replaceState(null, "", "/w/w/p/p/research/limited-plan?view=findings");
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove />
  </QueryClientProvider>);
  expect(screen.getByRole("link", { name: /Prior evidence/ })).toHaveAttribute("href", "/w/w/p/p/research/prior-plan");
  expect(screen.getByText("Up to 2 work stages in 5 minutes.")).toBeVisible();
  expect(await screen.findByText(/The work stage limit was reached/)).toBeVisible();
  expect(screen.getByText("The report is awaiting publication.")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Download computation report" })).toBeNull();
});

it.each(["LAB_SCOPE_DENIED", "LAB_ACTION_DISABLED", "REFERENCE_WORKSPACE_INVALID", null])("preserves generated code and handles reference publication result %s", async (denial) => {
  const scope = { workspaceId: "w", projectId: "p" };
  const digest = "f".repeat(64);
  const plan: ResearchPlan = {
    id: "code-study", revision: 1, domain: "greenfield_engineering", objective: "Build a partitioned event merge utility",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: digest, generate_workspace: true,
  };
  client.getResearchRun.mockResolvedValue({
    plan_id: plan.id, plan_sha256: digest, mode: "objective_review", control_state: "running", control_revision: 0,
    investigation: { status: "succeeded", attempt: 1, error: null, evidence: { review_kind: "live_objective_study",
      experimental_workspaces: [{ version_sha256: digest, title: "Bounded merge", specialist_role: "Designer",
        entrypoint: "merge.py", design: { metric: "Exact ordered output" },
        files: [{ path: "merge.py", kind: "source", content: "raise RuntimeError('inert source')", sha256: digest }] }] } },
    experiment: { status: "succeeded", attempt: 1, error: null, evidence: {} },
  } satisfies ResearchRun);
  window.history.replaceState(null, "", "/w/w/p/p/research/code-study?view=code");
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove />
  </QueryClientProvider>);
  expect(await screen.findByRole("heading", { name: "Experimental workspace" })).toBeVisible();
  fireEvent.click(await screen.findByText("Bounded merge · Designer"));
  expect(screen.getByText("Exact ordered output")).toBeVisible();
  fireEvent.click(screen.getByText("merge.py · source"));
  expect(screen.getByLabelText("merge.py")).toHaveTextContent("raise RuntimeError('inert source')");
  if (denial) client.publishReferenceWorkspace.mockRejectedValueOnce(new ApiError({
    type: "about:blank", code: denial, title: "Reference rejected", detail: "Check the reference version.",
    status: denial.startsWith("LAB_") ? 403 : 422, request_id: "ref-test",
  }));
  else client.publishReferenceWorkspace.mockResolvedValueOnce({});
  fireEvent.click(screen.getByRole("button", { name: "Save as reference proposal" }));
  if (denial?.startsWith("LAB_")) {
    expect(await screen.findByText(/Saving reference proposals is not enabled/)).toBeVisible();
    expect(screen.queryByText(/Reference proposal saved/)).not.toBeInTheDocument();
  } else if (denial) {
    expect(await screen.findByText("Check the reference version.")).toBeVisible();
  } else {
    expect(await screen.findByText(/Reference proposal saved/)).toBeVisible();
  }
  expect(client.publishReferenceWorkspace).toHaveBeenLastCalledWith(scope, plan.id, digest, expect.any(String));
  expect(screen.getByLabelText("merge.py")).toHaveTextContent("raise RuntimeError('inert source')");
});

it("opens scoped search from the keyboard and puts focus in the query field", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "search-study", revision: 1, domain: "exploratory_research", objective: "Review project evidence",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: "a".repeat(64),
  };
  client.getResearchRun.mockResolvedValue(null);
  window.history.replaceState(null, "", "/w/w/p/p/research/search-study");
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan} canApprove={false} /></QueryClientProvider>);
  const dialog = document.querySelector<HTMLDialogElement>('dialog[aria-label="Search this research"]')!;
  dialog.showModal = () => { dialog.open = true; };
  dialog.close = () => { dialog.open = false; };
  fireEvent.keyDown(window, { key: "k", ctrlKey: true });
  const query = within(dialog).getByRole("textbox", { name: "Search this research" });
  expect(query).toHaveFocus();
  fireEvent.change(query, { target: { value: "sandboxes" } });
  fireEvent.click(within(dialog).getByRole("link", { name: /Sandboxes/ }));
  expect(screen.getByRole("tab", { name: "Sandboxes" })).toHaveAttribute("aria-selected", "true");
  expect(screen.getByText("No fixture sandbox attempts")).toBeVisible();
});

it("offers guidance or keeps saved findings when a specialist is skipped at a model limit", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "partial-study", revision: 1, domain: "greenfield_engineering", objective: "Compare local UI checks",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: "a".repeat(64), generate_workspace: true,
  };
  client.getResearchRun.mockResolvedValue({
    plan_id: plan.id, plan_sha256: plan.plan_sha256, mode: "objective_review", control_state: "running", control_revision: 0,
    investigation: { status: "succeeded", attempt: 1, error: null, evidence: {
      review_kind: "live_objective_study", research_status: "partial",
      model_limits: [{ role: "Reviewer", reason: "output_truncated" }],
    } },
    experiment: { status: "succeeded", attempt: 1, error: null, evidence: { review_kind: "criteria_review" } },
  } satisfies ResearchRun);
  window.history.replaceState(null, "", "/w/w/p/p/research/partial-study");
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove canControl />
  </QueryClientProvider>);
  expect(await screen.findByText("Partial research; guidance available")).toBeVisible();
  expect(screen.getByText(/Reviewer · The response stopped at its output limit/)).toBeVisible();
  expect(screen.getByRole("link", { name: "Keep current findings" })).toHaveAttribute("href", "/w/w/p/p/research/partial-study?view=findings");
  const dialog = document.querySelector<HTMLDialogElement>('dialog[aria-label="Revise objective"]')!;
  dialog.showModal = () => { dialog.open = true; };
  fireEvent.click(screen.getByRole("button", { name: "Continue research" }));
  expect(within(dialog).getByLabelText("Add a constraint or investigation request")).toHaveValue("Focus on the remaining research questions and ask for concise responses.");
});

it.each([["experiments", "Experiments"], ["agents", "Agents"], ["code", "Outputs"]])("shows pending instead of empty content on %s", async (view, label) => {
  const plan: ResearchPlan = {
    id: "pending-experiment", revision: 1, domain: "greenfield_engineering", objective: "Compare local checks",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: "a".repeat(64),
  };
  client.getResearchRun.mockImplementationOnce(() => new Promise<null>(() => {}));
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id + "?view=" + view);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={{workspaceId: "w", projectId: "p"}}
    plan={plan} canApprove={false} /></QueryClientProvider>);
  expect(screen.getByText("Loading research run status…")).toBeVisible();
  expect(screen.getByRole("tab", {name: label})).toHaveAttribute("aria-selected", "true");
  expect(screen.queryByText("No candidate approaches recorded")).toBeNull();
});

it("keeps prior evidence and hides run continuation after sandbox cancellation", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "cancelled-partial-study", revision: 1, domain: "greenfield_engineering", objective: "Compare local checks",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: "a".repeat(64), python_evaluation_draft: true,
  };
  const investigation = { status: "succeeded", attempt: 1, evidence: { review_kind: "live_objective_study",
    research_status: "partial", model_limits: [{ role: "Reviewer", reason: "output_truncated" }] }, error: null } as const;
  client.getResearchRun.mockResolvedValue({
    plan_id: plan.id, plan_sha256: plan.plan_sha256, mode: "objective_review", control_state: "cancelled",
    control_revision: 3, investigation, experiment: { status: "succeeded", attempt: 1, evidence: null, error: null },
    restricted_execution: { status: "cancelled", reason_code: "owner_cancelled",
      reason: "Restricted experimentation is not ready for this run." },
  } satisfies ResearchRun);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan}
    canApprove canControl /></QueryClientProvider>);
  const execution = await screen.findByRole("region", { name: "Experiment execution" });
  expect(within(execution).getByText("Execution phase cancelled")).toBeVisible();
  expect(within(execution).getByText(/Earlier verified evidence remains available/)).toBeVisible();
  expect(within(execution).queryByText(/not ready/)).not.toBeInTheDocument();
  expect(screen.getByText(/Reviewer .*The response stopped at its output limit/)).toBeVisible();
  expect(screen.getByRole("link", { name: "Keep current findings" })).toBeVisible();
  expect(screen.queryByRole("button", { name: "Continue research" })).not.toBeInTheDocument();
});

it("separates an investigation failure from a completed criteria review and explains rejected output", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "failed-study", revision: 1, domain: "greenfield_engineering", objective: "Compare local UI checks",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: "a".repeat(64), generate_workspace: true,
  };
  client.getResearchRun.mockResolvedValue({
    plan_id: plan.id, plan_sha256: plan.plan_sha256, mode: "objective_review", control_state: "running", control_revision: 0,
    investigation: { status: "failed", attempt: 1, evidence: null, error: "objective_model_route_or_provider_failed" },
    experiment: { status: "succeeded", attempt: 1, error: null, evidence: { review_kind: "criteria_review" } },
    agent_activity: [{ id: "first", role: "Functional reviewer", question: "Design a controlled fixture.", profile: "research",
      iteration: 0, creation_reason: "Planner assignment", status: "rejected", failure_reason: "output_truncated" }],
  } satisfies ResearchRun);
  window.history.replaceState(null, "", "/w/w/p/p/research/failed-study");
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove />
  </QueryClientProvider>);
  expect(await screen.findByText("Investigation failed")).toBeVisible();
  expect(screen.getByText("Criteria reviewed. This stage does not execute or independently score candidates.")).toBeVisible();
  fireEvent.click(screen.getByRole("tab", { name: "Agents" }));
  expect(await screen.findByText("The response stopped at its output limit.")).toBeVisible();
  expect(screen.getByText("Design a controlled fixture.")).toBeVisible();
});

it("reads evidence from the scoped run, opens the specialist, and inspects pinned source", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const digest = "a".repeat(64);
  const plan: ResearchPlan = {
    id: "plan", revision: 1, domain: "repository", objective: "Preserve export order", snapshot_id: null,
    scope: [{ path: "inventory.py", reason: "Export entry point", line: 8 }], findings: [],
    hypothesis: "Batch lookups", next_action: "Review", state: "scope_proposed",
    plan_sha256: digest, fixture_sha256: digest,
  };
  const run: ResearchRun = {
    plan_id: plan.id, plan_sha256: digest,
    control_state: "running", control_revision: 0,
    investigation: { status: "succeeded", attempt: 1, evidence: { observation: "Order matters" }, error: null },
    experiment: { status: "succeeded", attempt: 1, error: null, evidence: {
      baseline_equivalence: "matched", baseline_calls: 7,
      candidate_history: [{ name: "collapse_rows", calls: 3, status: "rejected_changed_output" }],
      specialist: { role: "Output compatibility specialist", trigger: "A row disappeared", recommendation: "Preserve duplicates" },
      confirmation: { accepted: true, baseline_calls: 8, selected_calls: 3 },
      patch: { status: "verified_fixture_patch", cases: 4, diff: "+    return rows" },
    } },
  };
  client.getResearchRun.mockResolvedValue(run);
  client.researchActivity.mockImplementation(async (_scope, _planId, before?: string) => ({
    items: before ? [{ id: "1", lane: "experiment", status: "queued", attempt: 0, occurred_at: "2026-01-01T00:00:00Z" }]
      : [{ id: "2", lane: "experiment", status: "succeeded", attempt: 1, occurred_at: "2026-01-01T00:00:02Z" }],
    next_cursor: before ? null : "2",
  }));
  client.getResearchSource.mockResolvedValue({ path: "inventory.py", sha256: digest, text: "def export(): pass" });
  window.history.replaceState(null, "", "/w/w/p/p/research/plan");
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove />
  </QueryClientProvider>);
  expect(await screen.findByText("Order matters")).toBeVisible();
  expect(await screen.findByText(/Experiment · Completed · Attempt 1/i)).not.toBeVisible();
  fireEvent.click(screen.getByText("Advanced diagnostics"));
  expect(await screen.findByText(/Experiment · Completed · Attempt 1/i)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Load earlier activity" }));
  expect(await screen.findByText("Experiment · Queued")).toBeVisible();
  expect(client.researchActivity).toHaveBeenCalledWith(scope, plan.id, "2", expect.any(AbortSignal));
  client.researchActivity.mockResolvedValue({ items: [], next_cursor: null });
  expect(screen.getByRole("heading", { name: "Issues and research gaps" })).toBeVisible();
  expect(screen.getByText("A row disappeared")).toBeVisible();
  fireEvent.click(screen.getByRole("link", { name: "Inspect development evidence" }));
  expect(await screen.findByText("Rejected · changed rows")).toBeVisible();
  fireEvent.click(screen.getByRole("tab", { name: "Agents" }));
  // jsdom does not open native modal dialogs. The real browser exercises focus.
  const modal = document.querySelector<HTMLDialogElement>('dialog[aria-label="Output compatibility specialist"]')!;
  modal.showModal = () => { modal.open = true; };
  modal.close = () => { modal.open = false; };
  fireEvent.click(screen.getByRole("button", { name: "Inspect specialist evidence" }));
  const inspector = await screen.findByRole("dialog", { name: "Output compatibility specialist" });
  expect(within(inspector).getByText("Preserve duplicates", { exact: true })).toBeVisible();
  fireEvent.click(within(inspector).getByRole("button", { name: "Close dialog" }));
  fireEvent.click(screen.getByRole("tab", { name: "Outputs" }));
  fireEvent.click(screen.getByRole("button", { name: /inventory.py/ }));
  expect(await screen.findByText("def export(): pass")).toBeVisible();
  expect(client.getResearchSource).toHaveBeenCalledWith(scope, "plan", "inventory.py", expect.any(AbortSignal));
  expect(screen.getByLabelText("Unified diff")).toHaveTextContent("return rows");
  const codeTab = screen.getByRole("tab", { name: "Outputs" });
  act(() => codeTab.focus());
  fireEvent.keyDown(codeTab, { key: "ArrowLeft" });
  expect(screen.getByRole("tab", { name: "Findings" })).toHaveFocus();
  expect(codeTab).toHaveAttribute("aria-selected", "true");
  fireEvent.click(screen.getByRole("tab", { name: "Findings" }));
  expect(screen.getByText(/reduced catalog calls from 8 to 3/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Download patch" })).toBeEnabled();
});

it("pauses, resumes and confirms cancellation with the latest scoped run revision", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const digest = "a".repeat(64);
  const plan: ResearchPlan = {
    id: "commands", revision: 1, domain: "repository", objective: "Preserve inventory output", snapshot_id: null,
    scope: [], findings: [], hypothesis: null, next_action: "Review", state: "scope_proposed",
    plan_sha256: digest, fixture_sha256: digest,
  };
  const queued = { status: "queued", attempt: 0, error: null, evidence: null } as const;
  const run: ResearchRun = {
    plan_id: plan.id, plan_sha256: digest, investigation: queued, experiment: queued,
    control_state: "running", control_revision: 0,
  };
  const cancelled = { ...queued, status: "cancelled" } as const;
  client.getResearchRun.mockResolvedValue(run);
  client.commandResearchRun.mockResolvedValueOnce({ ...run, control_state: "paused", control_revision: 1 })
    .mockResolvedValueOnce({ ...run, control_revision: 2 })
    .mockResolvedValueOnce({ ...run, investigation: cancelled, experiment: cancelled, control_state: "cancelled", control_revision: 3 });
  window.history.replaceState(null, "", "/w/w/p/p/research/commands");
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan} canApprove /></QueryClientProvider>);
  fireEvent.click(await screen.findByRole("button", { name: "Pause run" }));
  expect(await screen.findByText(/Already-running work can finish/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Resume run" }));
  await screen.findByRole("button", { name: "Pause run" });
  const modal = document.querySelector<HTMLDialogElement>('dialog[aria-label="Cancel research run?"]')!;
  modal.showModal = () => { modal.open = true; };
  modal.close = () => { modal.open = false; };
  fireEvent.click(screen.getByRole("button", { name: "Cancel run" }));
  expect(client.commandResearchRun).toHaveBeenCalledTimes(2);
  fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Confirm cancellation" }));
  expect(await screen.findByText(/Run canceled/)).toBeVisible();
  expect(screen.getByRole("heading", { name: plan.objective })).toHaveFocus();
  expect(client.commandResearchRun.mock.calls).toEqual([
    [scope, plan.id, "pause", 0], [scope, plan.id, "resume", 1], [scope, plan.id, "cancel", 2],
  ]);
});

it("uses the feature-flag evaluator receipt in the shared comparison and findings", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const digest = "a".repeat(64);
  const plan: ResearchPlan = {
    id: "flags", revision: 1, domain: "repository", objective: "Preserve flag decisions", snapshot_id: null,
    scope: [], findings: [], hypothesis: null, next_action: "Review", state: "scope_proposed",
    plan_sha256: digest, fixture_sha256: digest, fixture: "feature_flags_v1",
  };
  const completed = { status: "succeeded", attempt: 1, error: null } as const;
  const run: ResearchRun = {
    plan_id: plan.id, plan_sha256: digest, fixture: plan.fixture, control_state: "running", control_revision: 0,
    confirmation_required: true,
    investigation: { ...completed, evidence: null },
    experiment: { ...completed, evidence: {
      metric: "rule_parser_calls", baseline_equivalence: "matched", baseline_calls: 6,
      candidate_history: [{ name: "casefold_cache", calls: 3, status: "rejected_changed_output" }],
    } },
    adaptive_followup: { status: "queued", attempt: 0, error: null, evidence: null },
  };
  client.getResearchRun.mockResolvedValue(run);
  window.history.replaceState(null, "", "/w/w/p/p/research/flags?view=experiments");
  const cache = new QueryClient();
  render(<QueryClientProvider client={cache}>
    <ResearchWorkspace scope={scope} plan={plan} fixtureTitle="Bundled feature flags" canApprove />
  </QueryClientProvider>);
  expect(await screen.findByText("Rejected · changed decisions")).toBeVisible();
  expect(screen.queryByText("exact rule cache")).toBeNull();
  const followup = { ...completed, evidence: { candidate_history: [
    { name: "casefold_cache", calls: 3, status: "rejected_changed_output" },
    { name: "exact_rule_cache", calls: 4, status: "eligible" },
  ] } };
  act(() => { cache.setQueryData(["research-run", "w", "p", "flags"], { ...run, adaptive_followup: followup }); });
  expect(await screen.findByText("exact rule cache")).toBeVisible();
  fireEvent.click(screen.getByRole("tab", { name: "Findings" }));
  expect(screen.getByText("No confirmed experiment findings have been published.")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Download patch" })).toBeNull();
  act(() => {
    cache.setQueryData(["research-run", "w", "p", "flags"], {
      ...run, adaptive_followup: followup, confirmation: { ...completed, evidence: {
        confirmation: { accepted: true, baseline_calls: 6, selected_calls: 4 },
        patch: { status: "verified_fixture_patch", cases: 3 },
      } },
    } satisfies ResearchRun);
  });
  expect(await screen.findByText(/reduced rule parser calls from 6 to 4/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Download patch" })).toBeVisible();
});

it("saves a new objective revision and routes to it without changing the previous plan", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "previous", revision: 1, domain: "repository", objective: "Improve exports", snapshot_id: "snapshot",
    scope: [], findings: [], hypothesis: null, next_action: "Review", state: "needs_input", plan_sha256: "a".repeat(64),
  };
  const next = { ...plan, id: "revised", revision: 2, supersedes_plan_id: plan.id, objective: "Preserve export ordering" };
  client.getResearchRun.mockResolvedValue(null);
  client.reviseResearchPlan.mockResolvedValue(next);
  window.history.replaceState(null, "", "/w/w/p/p/research/previous");
  const cache = new QueryClient();
  const workspace = (current: ResearchPlan) => <QueryClientProvider client={cache}>
    <ResearchWorkspace key={current.id} scope={scope} plan={current} canApprove={false} canControl />
  </QueryClientProvider>;
  const view = render(workspace(plan));
  const modal = document.querySelector<HTMLDialogElement>('dialog[aria-label="Revise objective"]')!;
  modal.showModal = () => { modal.open = true; };
  modal.close = () => { modal.open = false; };
  fireEvent.click(await screen.findByRole("button", { name: "Revise objective" }));
  const edit = within(screen.getByRole("dialog", { name: "Revise objective" }));
  expect(edit.getByRole("button", { name: "Save revision" })).toBeDisabled();
  fireEvent.change(edit.getByLabelText("Research objective"), { target: { value: next.objective } });
  fireEvent.click(edit.getByRole("button", { name: "Save revision" }));
  await waitFor(() => expect(window.location.pathname).toBe("/w/w/p/p/research/revised"));
  expect(client.reviseResearchPlan).toHaveBeenCalledWith(scope, plan, next.objective, expect.any(String), undefined, false);
  expect(plan.objective).toBe("Improve exports");
  view.rerender(workspace(next));
  expect(screen.getByRole("link", { name: "Previous revision" })).toHaveAttribute("href", "/w/w/p/p/research/previous");
  view.rerender(workspace({ ...plan, superseded_by_id: next.id }));
  expect(screen.queryByRole("button", { name: "Revise objective" })).toBeNull();
  expect(screen.getByRole("link", { name: "Open revised plan" })).toHaveAttribute("href", "/w/w/p/p/research/revised");
});

it("drafts next-run guidance while active and only enables saving once the run ends", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "active-guidance", revision: 1, domain: "exploratory_research", objective: "Review project records",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: "a".repeat(64),
  };
  const running = { status: "running", attempt: 1, error: null, evidence: null } as const;
  const run: ResearchRun = { plan_id: plan.id, plan_sha256: plan.plan_sha256, control_state: "running",
    control_revision: 0, investigation: running, experiment: running };
  const cache = new QueryClient();
  client.getResearchRun.mockResolvedValue(run);
  window.history.replaceState(null, "", "/w/w/p/p/research/active-guidance");
  render(<QueryClientProvider client={cache}><ResearchWorkspace scope={scope} plan={plan} canApprove canControl /></QueryClientProvider>);
  const dialog = document.querySelector<HTMLDialogElement>('dialog[aria-label="Revise objective"]')!;
  dialog.showModal = () => { dialog.open = true; };
  fireEvent.click(await screen.findByRole("button", { name: "Draft next-run guidance" }));
  const edit = within(dialog);
  fireEvent.change(edit.getByLabelText("Add a constraint or investigation request"), { target: { value: "Rank earlier observations" } });
  expect(edit.getByText(/draft stays in this tab/)).toBeVisible();
  expect(edit.getByRole("button", { name: "Save revision" })).toBeDisabled();
  const completed = { ...running, status: "succeeded" } as const;
  act(() => { cache.setQueryData(["research-run", "w", "p", plan.id], {
    ...run, investigation: completed, experiment: completed,
  }); });
  await waitFor(() => expect(edit.getByRole("button", { name: "Save revision" })).toBeEnabled());
  expect(edit.getByLabelText("Add a constraint or investigation request")).toHaveValue("Rank earlier observations");
});

it("attaches source to a drafted objective and saves the new snapshot in the revision", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "draft", revision: 1, domain: "repository", objective: "Improve exports", snapshot_id: null,
    scope: [], findings: [], hypothesis: null, next_action: "Attach source", state: "needs_input", plan_sha256: "a".repeat(64),
  };
  client.uploadRepository.mockResolvedValue({ id: "new-snapshot", file_count: 3, analyzed_files: 2 });
  client.reviseResearchPlan.mockResolvedValue({ ...plan, id: "new-plan", revision: 2, snapshot_id: "new-snapshot" });
  window.history.replaceState(null, "", "/w/w/p/p/research/draft");
  const view = render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove={false} canControl />
  </QueryClientProvider>);
  const modal = document.querySelector<HTMLDialogElement>('dialog[aria-label="Revise objective"]')!;
  modal.showModal = () => { modal.open = true; };
  modal.close = () => { modal.open = false; };
  fireEvent.click(screen.getByRole("button", { name: "Revise objective" }));
  const edit = within(screen.getByRole("dialog", { name: "Revise objective" }));
  // Open the disclosure explicitly because jsdom does not implement its default click behavior consistently.
  modal.querySelector("details")!.open = true;
  const archive = new File(["archive bytes"], "source.zip", { type: "application/zip" });
  fireEvent.change(edit.getByLabelText("Repository source ZIP"), { target: { files: [archive] } });
  fireEvent.click(edit.getByRole("button", { name: "Attach and inspect source" }));
  expect((await edit.findByText("Files inventoried")).nextElementSibling).toHaveTextContent("3");
  expect(client.uploadRepository).toHaveBeenCalledWith(scope, archive);
  fireEvent.click(edit.getByRole("button", { name: "Save revision" }));
  await waitFor(() => expect(window.location.pathname).toBe("/w/w/p/p/research/new-plan"));
  expect(client.reviseResearchPlan).toHaveBeenCalledWith(scope, plan, plan.objective, expect.any(String), "new-snapshot", false);
  expect(plan.snapshot_id).toBeNull();
  view.unmount();
});

it("starts scoped static repository review and connects findings to dependency and specialist evidence", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "review-static", revision: 1, domain: "repository", objective: "Review export dependencies", snapshot_id: "snapshot",
    scope: [{ path: "exports.py", line: 3, reason: "Objective match" }], findings: [], hypothesis: null,
    next_action: "Review scope", state: "scope_proposed", plan_sha256: "a".repeat(64),
  };
  const done = { status: "succeeded", attempt: 1, error: null } as const;
  const run: ResearchRun = {
    plan_id: plan.id, plan_sha256: plan.plan_sha256, mode: "static_review", control_state: "running", control_revision: 0,
    investigation: { ...done, evidence: { findings: ["No linked Python tests were found."] } },
    experiment: { ...done, evidence: { gaps: { imports: [{ path: "exports.py", unresolved: ["billing"] }] },
      specialists: [{ role: "Dependency reviewer", paths: ["exports.py"], finding: "Review the unresolved import." }],
    } },
    specialist_followup: { status: "queued", attempt: 0, error: null, evidence: null },
  };
  client.getResearchRun.mockResolvedValue(null);
  client.approveResearchPlan.mockResolvedValue(run);
  window.history.replaceState(null, "", "/w/w/p/p/research/review-static");
  const cache = new QueryClient();
  render(<QueryClientProvider client={cache}><ResearchWorkspace scope={scope} plan={plan} canApprove canControl /></QueryClientProvider>);
  fireEvent.click(await screen.findByRole("button", { name: "Start static review" }));
  expect(await screen.findByRole("heading", { name: "Scope investigation" })).toBeVisible();
  expect(screen.queryByRole("button", { name: "Revise objective" })).toBeNull();
  expect(client.approveResearchPlan).toHaveBeenCalledWith(scope, plan);
  fireEvent.click(screen.getByRole("tab", { name: "Findings" }));
  expect(screen.getByText("No linked Python tests were found.")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Download patch" })).toBeNull();
  fireEvent.click(screen.getByRole("link", { name: "Open dependency evidence" }));
  expect(await screen.findByText("Unresolved · billing")).toBeVisible();
  fireEvent.click(screen.getByRole("tab", { name: "Agents" }));
  expect(screen.getByRole("heading", { name: "Dependency reviewer" })).toBeVisible();
  expect(within(screen.getByRole("tabpanel")).getByRole("status")).toHaveTextContent("Queued");
  expect(screen.getByText("Queued work is waiting for a worker to claim it.")).toBeVisible();
  act(() => {
    cache.setQueryData(["research-run", "w", "p", plan.id], {
      ...run, specialist_followup: { ...done, evidence: { specialists: [{ task_id: "dependency-task",
        role: "Dependency reviewer", summary: "Traced the unresolved import to its source file.",
        checks: { unresolved_imports: ["billing"] }, references: [{ path: "exports.py", sha256: "b".repeat(64) }],
      }, { task_id: "coverage-task", kind: "test_coverage", role: "Test coverage reviewer",
        summary: "Located a test through an import helper", checks: { import_traces: [{ path: "test_export.py" }] },
      }] } },
    } satisfies ResearchRun);
  });
  expect(await screen.findByText("Traced the unresolved import to its source file.")).toBeVisible();
  expect(screen.getByRole("button", { name: "Revise objective" })).toBeVisible();
  client.reviseResearchPlan.mockResolvedValue({ ...plan, id: "with-tests", revision: 2 });
  fireEvent.click(screen.getByRole("button", { name: "Use discovered tests in a new revision" }));
  await waitFor(() => expect(window.location.pathname).toBe("/w/w/p/p/research/with-tests"));
  expect(client.reviseResearchPlan).toHaveBeenCalledWith(scope, plan, plan.objective, expect.any(String), undefined, true);
});

it("starts only the eligible pinned execution phase and shows its independently measured evidence", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const workspaceSha = "b".repeat(64);
  const plan: ResearchPlan = {
    id: "resume-execution", revision: 1, domain: "greenfield_engineering", objective: "Evaluate a scheduling tool",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review",
    state: "plan_ready", plan_sha256: "a".repeat(64),
  };
  const finished = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  const prior: ResearchRun = {
    plan_id: plan.id, plan_sha256: plan.plan_sha256, investigation: finished, experiment: finished,
    control_state: "running", control_revision: 1, mode: "objective_review",
    restricted_execution: { status: "eligible", workspace_version_sha256: workspaceSha },
  };
  const completed: ResearchRun = {
    ...prior, restricted_execution: {
      status: "completed", workspace_version_sha256: workspaceSha, comparison_id: "comparison-record",
      result: { cases: 6, baseline_correct: 4, candidate_correct: 6, baseline_receipt_sha256: "d".repeat(64), candidate_receipt_sha256: "c".repeat(64) },
    },
  };
  client.approveResearchPlan.mockClear();
  client.startResearchExecution.mockClear();
  client.getResearchRun.mockResolvedValueOnce(prior).mockResolvedValue(completed);
  client.startResearchExecution.mockResolvedValue({
    ...prior, restricted_execution: { ...prior.restricted_execution, status: "queued" },
  } satisfies ResearchRun);
  window.history.replaceState(null, "", "/w/w/p/p/research/resume-execution");
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByRole("button", { name: "Start experimentation" }));
  await waitFor(() => expect(client.startResearchExecution).toHaveBeenCalledWith(scope, plan.id, workspaceSha));
  expect(await screen.findByText("Independent evaluation: baseline 4/6; candidate 6/6.")).toBeVisible();
  expect(screen.getByText("c".repeat(64))).toBeVisible();
  expect(screen.queryByRole("button", { name: "Start experimentation" })).toBeNull();
  expect(client.approveResearchPlan).not.toHaveBeenCalled();
});

it("shows API experiment history under the objective Experiments tab", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const digest = "a".repeat(64);
  const plan: ResearchPlan = {
    id: "iteration-history", revision: 1, domain: "greenfield_engineering", objective: "Compare two policies",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review",
    state: "plan_ready", plan_sha256: digest, generate_workspace: true,
  };
  const finished = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  client.getResearchRun.mockResolvedValue({
    plan_id: plan.id, plan_sha256: digest, investigation: finished, experiment: finished,
    control_state: "running", control_revision: 1, mode: "objective_review",
    experiment_history: { iterations: [{ iteration: 1, status: "failed", candidate_version_sha256: "b".repeat(64),
      stopping_reason: "Execution failed." }] },
  } satisfies ResearchRun);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id + "?view=experiments");
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan} canApprove /></QueryClientProvider>);
  const history = await screen.findByRole("region", { name: "Experiment history" });
  expect(within(history).getByRole("heading", { name: "Iteration 1" })).toBeVisible();
  expect(within(history).getByText(/Execution failed/)).toBeVisible();
});

it("polls into automatic evaluation without retaining an obsolete score warning", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "auto-admission", revision: 1, domain: "greenfield_engineering", objective: "Compare policies",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", generate_workspace: true,
    state: "plan_ready", plan_sha256: "a".repeat(64),
    restricted_contract: { id: "contract", title: "Contract", metric: "accuracy", feature_names: ["x"] },
  };
  const finished = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  const oldGap = "Awaiting independent binding and sandbox results for the registered development contract.";
  const pending: ResearchRun = {
    plan_id: plan.id, plan_sha256: plan.plan_sha256, experiment: finished,
    investigation: { ...finished, evidence: { review_kind: "live_objective_study", execution_status: "blocked", resource_gaps: [oldGap, "No experimental result was measured for this objective.", "Unrelated gap."] } },
    control_state: "running", control_revision: 1, mode: "objective_review",
    work_deadline: new Date(Date.now() + 60_000).toISOString(),
    restricted_execution: { status: "blocked", reason: "evaluator_binding_missing" },
  };
  const scored: ResearchRun = {
    ...pending, restricted_execution: { status: "completed", result: {
      cases: 16, baseline_correct: 11, candidate_correct: 9,
      baseline_receipt_sha256: "b".repeat(64), candidate_receipt_sha256: "c".repeat(64),
    } },
  };
  client.getResearchRun.mockResolvedValueOnce(pending)
    .mockResolvedValueOnce({ ...scored, registered_experiment_pending: true }).mockResolvedValue(scored);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove />
  </QueryClientProvider>);
  expect(await screen.findByText("Investigation is complete. Automatic experiment admission has not finished.")).toBeVisible();
  expect(await screen.findByText("Independent evaluation: baseline 11/16; candidate 9/16.", {}, { timeout: 4000 })).toBeVisible();
  expect(screen.getByText("Sandbox results independently measured")).toBeVisible();
  expect(screen.queryByText(/No experimental result was measured/)).toBeNull();
  expect(screen.queryByText(oldGap)).toBeNull();
  expect(screen.getByText("Unrelated gap.")).toBeVisible();
  expect(screen.getByText("Independent evaluation recorded; adaptive research continues")).toBeVisible();
  await waitFor(() => expect(screen.queryByText("Independent evaluation recorded; adaptive research continues")).toBeNull(),
    { timeout: 4000 });
}, 10_000);

it("displays the server's execution blocker without a start button or inferred score", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "blocked-execution", revision: 1, domain: "greenfield_engineering", objective: "Evaluate a scheduling tool",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review",
    state: "plan_ready", plan_sha256: "a".repeat(64),
  };
  const finished = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  client.getResearchRun.mockResolvedValue({
    plan_id: plan.id, plan_sha256: plan.plan_sha256, investigation: finished, experiment: finished,
    control_state: "running", control_revision: 1, mode: "objective_review",
    restricted_execution: {
      status: "blocked", reason: "No evaluator is available for this workspace.",
      workspace_version_sha256: "b".repeat(64),
    },
  } satisfies ResearchRun);
  window.history.replaceState(null, "", "/w/w/p/p/research/blocked-execution");
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove />
  </QueryClientProvider>);
  const execution = await screen.findByRole("region", { name: "Experiment execution" });
  expect(within(execution).getByText("No evaluator is available for this workspace.")).toBeVisible();
  expect(within(execution).queryByRole("button", { name: "Start experimentation" })).toBeNull();
  expect(within(execution).queryByText(/Independent evaluation:/)).toBeNull();
});

it.each([false, true])("uses explicit opt-in (%s) only when approving a new workspace-generating objective", async enabled => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "opt-in-execution-" + enabled, revision: 1, domain: "greenfield_engineering",
    objective: "Design the restricted inventory decision", snapshot_id: null, scope: [], findings: [],
    hypothesis: null, next_action: "Review", state: "plan_ready", plan_sha256: "a".repeat(64),
    generate_workspace: true,
  };
  const queued = { status: "queued", attempt: 0, evidence: null, error: null } as const;
  client.getResearchRun.mockResolvedValue(null);
  client.approveResearchPlan.mockClear();
  client.approveResearchPlan.mockResolvedValue({
    plan_id: plan.id, plan_sha256: plan.plan_sha256, investigation: queued, experiment: queued,
    control_state: "running", control_revision: 0, mode: "objective_review",
  } satisfies ResearchRun);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove objectiveModelReady restrictedExperimentAvailable />
  </QueryClientProvider>);
  const name = "Automatically queue restricted experiments";
  expect(screen.queryByRole("checkbox", { name })).toBeNull();
  fireEvent.click(await screen.findByRole("checkbox", { name: /matched project excerpts/ }));
  const checkbox = await screen.findByRole("checkbox", { name });
  expect(checkbox).not.toBeChecked();
  expect(checkbox).toHaveAccessibleDescription(
    "Queue an eligible generated workspace only when an independent evaluation cohort and both workers are ready. Generated code runs only inside the sandbox, using an approved profile and pinned environment.",
  );
  if (enabled) fireEvent.click(checkbox);
  fireEvent.click(screen.getByRole("button", { name: "Approve and start model research" }));
  await waitFor(() => {
    if (enabled) {
      expect(client.approveResearchPlan).toHaveBeenCalledWith(
        scope, plan, "verified_free", expect.any(Object), false, true,
      );
    } else {
      expect(client.approveResearchPlan).toHaveBeenCalledWith(scope, plan, "verified_free");
    }
    expect(screen.queryByRole("checkbox", { name })).toBeNull();
  });
});


it.each(["completed", "scoring"] as const)("renders sanitized numeric evidence only after execution is %s", async status => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "object-backed-comparison-" + status, revision: 1, domain: "greenfield_engineering",
    objective: "Evaluate a retrieval candidate", snapshot_id: null, scope: [], findings: [],
    hypothesis: null, next_action: "Review", state: "plan_ready", plan_sha256: "a".repeat(64),
  };
  const finished = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  const result: ResearchRun = {
    plan_id: plan.id, plan_sha256: plan.plan_sha256, investigation: finished, experiment: finished,
    control_state: "running", control_revision: 1, mode: "objective_review",
    restricted_execution: {
      status, workspace_version_sha256: "b".repeat(64),
      numeric_result: {
        metric: "ndcg_at_k", k: 10, samples: 12, baseline_score: 0.52, candidate_score: 0.37,
        candidate_minus_baseline: -0.15, direction: "maximize",
        baseline_receipt_sha256: "c".repeat(64), candidate_receipt_sha256: "d".repeat(64),
      },
    },
  };
  client.getResearchRun.mockResolvedValue(result);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove />
  </QueryClientProvider>);
  const panel = await screen.findByRole("region", { name: "Experiment execution" });
  expect(within(panel).queryByRole("button", { name: "Start experimentation" })).toBeNull();
  expect(within(panel).queryByRole("link")).toBeNull();
  if (status === "completed") {
    expect(within(panel).getByText("Independent evaluation: NDCG@10 on 12 samples.")).toBeVisible();
    const table = within(panel).getByRole("table", { name: "NDCG@10 score comparison" });
    expect(within(table).getByRole("cell", { name: "0.52" })).toBeVisible();
    expect(within(table).getByRole("cell", { name: "0.37" })).toBeVisible();
    expect(within(panel).getByText("Higher is better")).toBeVisible();
    expect(within(panel).getByText("Candidate minus baseline: -0.15. Candidate performed worse.")).toBeVisible();
    const receipts = within(panel).getByText("Verification receipts");
    expect(receipts.closest("details")).not.toHaveAttribute("open");
    fireEvent.click(receipts);
    expect(within(panel).getByText("c".repeat(64))).toBeVisible();
    expect(within(panel).getByText("d".repeat(64))).toBeVisible();
  } else {
    expect(within(panel).getByText("Independent evaluation in progress")).toBeVisible();
    expect(within(panel).queryByText(/Independent evaluation: NDCG/)).toBeNull();
    expect(within(panel).queryByText("d".repeat(64))).toBeNull();
  }
});

it("allows no fixed local call cap without removing token or iteration limits", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "local-budget", revision: 1, domain: "greenfield_engineering", objective: "Compare schedulers",
    scope: [], findings: [], hypothesis: null, next_action: "Review the plan.",
    state: "plan_ready", snapshot_id: null, plan_sha256: "a".repeat(64),
  };
  client.getResearchRun.mockResolvedValueOnce(null);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove objectiveModelReady localObjectiveModels />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByRole("checkbox", { name: /matched project excerpts/ }));
  const start = screen.getByRole("button", { name: /approve and start model research/i });
  const tokens = screen.getByLabelText("Token limit");
  const calls = screen.getByLabelText("Model call limit");
  expect(tokens).toHaveValue(24_000);
  expect(calls).toHaveValue(null);
  expect(start).toBeEnabled();
  fireEvent.change(tokens, { target: { value: "250001" } });
  expect(start).toBeDisabled();
  fireEvent.change(tokens, { target: { value: "24000" } });
  fireEvent.change(calls, { target: { value: "12" } });
  expect(start).toBeEnabled();
  fireEvent.change(calls, { target: { value: "" } });
  expect(start).toBeEnabled();
  fireEvent.change(screen.getByLabelText("Follow-up iterations"), { target: { value: "4" } });
  expect(start).toBeDisabled();
});

it("keeps ordinary research limits separate from automatic experiment limits", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "switch-budget", revision: 1, domain: "greenfield_engineering", objective: "Compare schedulers",
    scope: [], findings: [], hypothesis: null, next_action: "Review the plan.", generate_workspace: true,
    state: "plan_ready", snapshot_id: null, plan_sha256: "a".repeat(64),
  };
  client.getResearchRun.mockResolvedValue(null);
  client.approveResearchPlan.mockResolvedValue(null);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove objectiveModelReady localObjectiveModels restrictedExperimentAvailable />
  </QueryClientProvider>);
  const models = await screen.findByRole("checkbox", { name: /matched project excerpts/ });
  fireEvent.click(models);
  const toggle = () => fireEvent.click(screen.getByLabelText("Automatically queue restricted experiments"));
  const calls = () => screen.getByLabelText("Model call limit");
  toggle();
  expect(calls()).toHaveValue(6);
  toggle();
  expect(calls()).toHaveValue(null);
  fireEvent.change(calls(), { target: { value: "12" } });
  fireEvent.click(screen.getByRole("button", { name: /Detailed · 96,000 tokens/ }));
  toggle();
  expect(screen.queryByRole("button", { name: /Detailed · 96,000 tokens/ })).toBeNull();
  expect(screen.getByLabelText("Token limit")).toHaveValue(24_000);
  expect(screen.getByLabelText("Follow-up iterations")).toHaveValue(1);
  fireEvent.change(calls(), { target: { value: "4" } });
  fireEvent.click(models);
  fireEvent.click(models);
  expect(calls()).toHaveValue(12);
  toggle();
  expect(calls()).toHaveValue(4);
  toggle();
  fireEvent.click(screen.getByRole("button", { name: /approve and start model research/i }));
  await waitFor(() => expect(client.approveResearchPlan).toHaveBeenCalledWith(scope, plan, "local_development", {
    max_spend_micros: 0, max_tokens: 96_000, max_calls: 12, max_iterations: 3,
  }, false));
});

it("does not advertise automatic execution in a project without evaluator capability", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "not-commissioned", revision: 1, domain: "greenfield_engineering",
    objective: "Implement a local numerical prototype", scope: [], findings: [], hypothesis: null,
    next_action: "Review the plan", state: "plan_ready", snapshot_id: null, plan_sha256: "a".repeat(64),
    generate_workspace: true,
  };
  client.getResearchRun.mockResolvedValueOnce(null);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove objectiveModelReady localObjectiveModels />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByRole("checkbox", {name:/matched project excerpts/}));
  expect(screen.getByText(/not configured for this project/)).toBeVisible();
  expect(screen.queryByRole("checkbox", {name:"Automatically queue restricted experiments"})).toBeNull();
  expect(screen.getByRole("button", {name:"Approve and start model research"})).toBeEnabled();
});
it("persists a dormant exact-plan review request without starting model research", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "dormant-python", revision: 2, domain: "greenfield_engineering", objective: "Compare forecasts",
    scope: [], findings: [], hypothesis: null, next_action: "Review the plan.", state: "plan_ready",
    snapshot_id: null, plan_sha256: "b".repeat(64), generate_workspace: true, python_evaluation_draft: true,
  };
  client.getResearchRun.mockResolvedValueOnce(null);
  client.requestPythonPlanReview.mockResolvedValueOnce({
    status: "pending", reason: null, requested_at: "2026-12-07T12:00:00Z", decided_at: null,
    evaluation_package_status: "package_requested", suggested_evaluation_metric: "ndcg_at_k",
    suggested_evaluation_k: 10,
  });
  const approvals = client.approveResearchPlan.mock.calls.length;
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove canAuthorizeBudget />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByRole("button", { name: "Prepare evaluation only" }));
  await screen.findByText(/Independent review requested for this exact plan/);
  expect(screen.getByText(/Suggested scoring rule: NDCG@10/)).toBeVisible();
  expect(screen.getByText(/waiting for the independent evaluator/)).toBeVisible();
  expect(screen.queryByRole("heading", { name: "Next step" })).not.toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Before execution" })).toBeVisible();
  expect(client.requestPythonPlanReview).toHaveBeenCalledWith(scope, plan);
  expect(client.approveResearchPlan).toHaveBeenCalledTimes(approvals);
  expect(screen.getByRole("button", { name: /^Approve and start$/ })).toBeDisabled();
});

it.each([false, true])("authorizes bounded automatic start once (metered: %s), and can cancel while waiting", async metered => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "authorize-once", revision: 2, domain: "greenfield_engineering", objective: "Compare forecasts",
    scope: [], findings: [], hypothesis: null, next_action: "Review the plan.", state: "plan_ready",
    snapshot_id: null, plan_sha256: "c".repeat(64), generate_workspace: true, python_evaluation_draft: true,
    python_plan_review_required: true,
  };
  client.getResearchRun.mockResolvedValue(null);
  const pending = { status: "pending", reason: null, requested_at: "2026-12-07T12:00:00Z", decided_at: null,
    automatic_start: "authorized", project_has_review_profile: false };
  client.requestPythonPlanReview.mockResolvedValueOnce(pending);
  client.revokePythonPlanAuthorization.mockResolvedValueOnce({ ...pending, automatic_start: "revoked" });
  const prior = client.approveResearchPlan.mock.calls.length;
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchWorkspace scope={scope} plan={plan} canApprove canAuthorizeBudget localObjectiveModels
      automaticPythonModelAvailable={!metered} automaticPythonMeteredModelAvailable={metered} />
  </QueryClientProvider>);
  const start = await screen.findByRole("button", {
    name: metered ? "Approve and start with paid model usage" : /^Approve and start$/,
  });
  expect(start).toBeEnabled();
  if (metered) {
    expect(screen.getByText(/Your model provider may charge for this run. No dollar cap applies/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Prepare evaluation only" })).toBeEnabled();
  }
  fireEvent.click(start);
  expect(await screen.findByText(/This project has no active independently approved Python evaluation profile/)).toBeVisible();
  const limits = expect.objectContaining({ max_calls: 6, max_tokens: 24000, max_iterations: 1, max_spend_micros: 0 });
  if (metered) expect(client.requestPythonPlanReview).toHaveBeenLastCalledWith(scope, plan, limits, true);
  else expect(client.requestPythonPlanReview).toHaveBeenLastCalledWith(scope, plan, limits);
  fireEvent.click(screen.getByRole("button", { name: "Cancel automatic start" }));
  expect(await screen.findByText(/Automatic start was canceled/)).toBeVisible();
  expect(client.revokePythonPlanAuthorization).toHaveBeenCalledWith(scope, plan);
  expect(client.approveResearchPlan).toHaveBeenCalledTimes(prior);
});

it("keeps a verified earlier result visible in findings when the latest revision fails", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "findings-after-failed-revision", revision: 1, domain: "greenfield_engineering",
    objective: "Compare methods", snapshot_id: null, scope: [], findings: [], hypothesis: null,
    next_action: "Review", state: "plan_ready", plan_sha256: "a".repeat(64),
  };
  const finished = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  client.getResearchRun.mockResolvedValueOnce({
    plan_id: plan.id, plan_sha256: plan.plan_sha256, control_state: "running", control_revision: 2,
    investigation: { ...finished, evidence: { review_kind: "live_objective_study" } }, experiment: finished,
    restricted_execution: { status: "failed", workspace_version_sha256: "e".repeat(64) },
    experiment_history: { iterations: [
      { iteration: 1, status: "completed", candidate_version_sha256: "b".repeat(64), result: {
        cases: 6, baseline_correct: 5, candidate_correct: 4,
        baseline_receipt_sha256: "c".repeat(64), candidate_receipt_sha256: "d".repeat(64),
      } },
      { iteration: 2, status: "failed", candidate_version_sha256: "e".repeat(64) },
    ] },
  } satisfies ResearchRun);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id + "?view=findings");
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan} canApprove /></QueryClientProvider>);
  expect(await screen.findByRole("heading", { name: "Independent result recorded" })).toBeVisible();
  expect(within(screen.getByRole("region", { name: "Experiment execution" })).getByText("Execution phase failed")).toBeVisible();
  expect(screen.getByText(/do not establish separate confirmation/i)).toBeVisible();
  expect(screen.getByRole("link", { name: "View measured comparison" })).toHaveAttribute("href", expect.stringContaining("?view=experiments"));
});

it.each([
  ["select_development_dataset", /Choose a prepared development dataset/],
  ["confirm_independent_scoring_rule", /Clarify how the evaluator should score the result/],
  ["approved_runtime_required", /No approved runtime is available yet/],
  ["approved_baseline_required", /No reference baseline is approved for these inputs/],
] as const)("explains the precise setup blocker %s without repeating generic blockers", async (automatic_setup_blocker, copy) => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "setup-blocker-" + automatic_setup_blocker, revision: 1, domain: "greenfield_engineering",
    objective: "Compare methods", snapshot_id: null, scope: [], findings: [], hypothesis: null,
    next_action: "Review", state: "plan_ready", plan_sha256: "a".repeat(64), python_evaluation_draft: true,
  };
  client.getResearchRun.mockResolvedValueOnce(null);
  client.getPythonPlanReview.mockResolvedValueOnce({
    status: "pending", reason: null, requested_at: "", decided_at: null,
    project_has_review_profile: false, evaluation_package_status: "missing_assets", automatic_setup_blocker,
  });
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan}
    canApprove canAuthorizeBudget automaticPythonModelAvailable={false} /></QueryClientProvider>);
  expect((await screen.findAllByText(copy))[0]).toBeVisible();
  expect(screen.getByRole("button", { name: /^Approve and start$/ })).toBeDisabled();
  expect(screen.getAllByText(copy).every(element => element.textContent === screen.getAllByText(copy)[0]?.textContent)).toBe(true);
  expect(screen.queryByText(/A scoring rule could not be inferred confidently/)).not.toBeInTheDocument();
  expect(screen.queryByText(/no active independently approved Python evaluation profile/)).not.toBeInTheDocument();
  expect(screen.queryByText("Needs an approved dataset and baseline")).not.toBeInTheDocument();
});

it.each([
  ["Forecast monthly NOAA Mauna Loa carbon dioxide", true],
  ["Search for a dataset of unavailable private records", false],
] as const)("uses server capability rather than objective keywords: %s", async (objective, supported) => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "source-capability", revision: 1, domain: "greenfield_engineering", objective,
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review",
    state: "plan_ready", plan_sha256: "a".repeat(64), python_evaluation_draft: true,
  };
  client.getResearchRun.mockResolvedValueOnce(null);
  client.getPythonPlanReview.mockResolvedValueOnce({
    status: "pending", reason: null, requested_at: "", decided_at: null,
    automatic_setup_blocker: "select_development_dataset",
  });
  client.developmentInputsAvailable.mockImplementation(async (_scope, planId) => planId ? supported : true);
  client.importDevelopmentInputs.mockImplementationOnce(() => new Promise(() => {}));
  const imports = client.importDevelopmentInputs.mock.calls.length;
  const starts = client.approveResearchPlan.mock.calls.length;
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan}
    canApprove canAuthorizeBudget automaticPythonModelAvailable={false} /></QueryClientProvider>);
  await waitFor(() => expect(client.developmentInputsAvailable).toHaveBeenCalledWith(scope, plan.id));
  if (supported) await waitFor(() => expect(client.importDevelopmentInputs).toHaveBeenCalledTimes(imports + 1));
  expect(client.importDevelopmentInputs).toHaveBeenCalledTimes(imports + Number(supported));
  expect(client.approveResearchPlan).toHaveBeenCalledTimes(starts);
  client.importDevelopmentInputs.mockReset();
  client.developmentInputsAvailable.mockReset().mockResolvedValue(false);
});

it("delegates attachment to the server only for the selected plan and shows the new revision", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "managed", revision: 1, domain: "greenfield_engineering", objective: "Estimate demand",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review",
    state: "plan_ready", plan_sha256: "a".repeat(64), python_evaluation_draft: true,
  };
  const prior = client.importDevelopmentInputs.mock.calls.length;
  const revisions = client.reviseResearchPlan.mock.calls.length;
  client.getResearchRun.mockResolvedValueOnce(null);
  client.getPythonPlanReview.mockResolvedValueOnce({
    status: "pending", automatic_setup_blocker: "select_development_dataset",
    setup_checks: [
      { key: "dataset_source", state: "ready", detail: "Matching observations" },
      { key: "dataset", state: "blocked", detail: "Select a development dataset." },
      { key: "runtime", state: "blocked", detail: "An operator must provision an approved runtime." },
    ],
  });
  client.developmentInputsAvailable.mockResolvedValue(true);
  client.importDevelopmentInputs.mockResolvedValueOnce({ id: "import", status: "queued", dataset_id: "dataset" });
  client.getResearchPlan.mockResolvedValueOnce({ ...plan, superseded_by_id: "prepared" });
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan}
    canApprove canAuthorizeBudget automaticPythonModelAvailable={false} /></QueryClientProvider>);
  const button = await screen.findByRole("button", { name: "Prepare dataset and request review" });
  const readiness = within(screen.getByRole("region", { name: "Experiment readiness" }));
  expect(readiness.getByText("Select a development dataset.")).toBeVisible();
  expect(readiness.getByText("An operator must provision an approved runtime.")).toBeVisible();
  expect(client.importDevelopmentInputs).toHaveBeenCalledTimes(prior);
  fireEvent.click(button);
  expect(await screen.findByRole("link", { name: /Open the revised plan and check/ })).toHaveAttribute("href", "/w/w/p/p/research/prepared");
  const form = client.importDevelopmentInputs.mock.calls.at(-1)![1];
  expect(form.get("review_plan_sha256")).toBe(plan.plan_sha256);
  expect(form.get("plan_id")).toBe(plan.id);
  expect(client.reviseResearchPlan).toHaveBeenCalledTimes(revisions);
});

it.each([
  [true, true, true],
  [false, true, false],
  [true, false, false],
] as const)("managed source access with approval unavailable: controls=%s owner=%s", async (canControl, owner, visible) => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "managed-owner-prep", revision: 1, domain: "greenfield_engineering", objective: "Estimate demand",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review",
    state: "plan_ready", plan_sha256: "a".repeat(64), python_evaluation_draft: true,
  };
  const prior = client.importDevelopmentInputs.mock.calls.length;
  const priorChecks = client.developmentInputsAvailable.mock.calls.length;
  client.getResearchRun.mockResolvedValueOnce(null);
  client.getPythonPlanReview.mockResolvedValueOnce({
    status: "pending", automatic_setup_blocker: "select_development_dataset",
    setup_checks: [{ key: "dataset_source", state: "ready", detail: "An exact prepared dataset is available" }],
  });
  client.developmentInputsAvailable.mockResolvedValue(true);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan}
    canApprove={false} canControl={canControl} canAuthorizeBudget={owner} /></QueryClientProvider>);
  expect(await screen.findByText("An exact prepared dataset is available")).toBeVisible();
  if (visible) {
    expect(await screen.findByRole("button", { name: "Prepare dataset and request review" })).toBeVisible();
  } else {
    await waitFor(() => expect(client.developmentInputsAvailable).toHaveBeenCalledWith(scope));
    expect(screen.queryByRole("button", { name: "Prepare dataset and request review" })).not.toBeInTheDocument();
  }
  expect(client.developmentInputsAvailable.mock.calls.slice(priorChecks)
    .some(([, exactPlanId]) => exactPlanId === plan.id)).toBe(visible);
  expect(client.importDevelopmentInputs).toHaveBeenCalledTimes(prior);
});

it.each(["queued", "ready"])("reviews a %s dataset revision without copying start authorization", async status => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "dataset-review-original", revision: 1, domain: "greenfield_engineering",
    objective: "Compare supported approaches", snapshot_id: null, scope: [], findings: [], hypothesis: null,
    next_action: "Review", state: "plan_ready", plan_sha256: "a".repeat(64), python_evaluation_draft: true,
  };
  const revised = { ...plan, id: "dataset-review-revised", revision: 2, plan_sha256: "b".repeat(64) };
  const beforeApprovals = client.approveResearchPlan.mock.calls.length;
  const beforeExecution = client.startResearchExecution.mock.calls.length;
  client.getResearchRun.mockResolvedValueOnce(null);
  client.getPythonPlanReview.mockResolvedValueOnce({
    status: "pending", reason: null, requested_at: "", decided_at: null,
    automatic_setup_blocker: "select_development_dataset", automatic_start: "authorized",
  });
  client.developmentInputsAvailable.mockResolvedValue(true);
  const polls = client.getDatasetImport.mock.calls.length;
  client.importDevelopmentInputs.mockResolvedValueOnce({ id: "import", status, dataset_id: "dataset" });
  if (status === "queued") client.getDatasetImport.mockResolvedValueOnce({ status: "ready", dataset_id: "dataset" });
  client.importedVersion.mockResolvedValueOnce({ id: "exact-version" });
  client.reviseResearchPlan.mockResolvedValueOnce(revised);
  client.requestPythonPlanReview.mockRejectedValueOnce(new Error("Review temporarily unavailable"));
  client.requestPythonPlanReview.mockResolvedValueOnce({ status: "pending" });
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan}
    canApprove canAuthorizeBudget automaticPythonModelAvailable={false} /></QueryClientProvider>);
  expect(await screen.findByText(/Automatic start is authorized for this exact revision for 24 hours/)).toBeVisible();
  fireEvent.click(await screen.findByRole("button", { name: "Retry independent review" }));
  expect(client.getDatasetImport.mock.calls.length).toBe(polls + Number(status === "queued"));
  await waitFor(() => expect(window.location.pathname).toContain(revised.id));
  expect(client.reviseResearchPlan).toHaveBeenLastCalledWith(scope, plan, plan.objective,
    "attach-" + plan.id + "-exact-version", undefined, false, { dataset_version_id: "exact-version" });
  expect(client.requestPythonPlanReview).toHaveBeenLastCalledWith(scope, revised);
  expect(client.approveResearchPlan).toHaveBeenCalledTimes(beforeApprovals);
  expect(client.startResearchExecution).toHaveBeenCalledTimes(beforeExecution);
  client.developmentInputsAvailable.mockResolvedValue(false);
});

it("polls a pending Python review from runtime approval to baseline verification without starting research", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "setup-runtime-then-baseline", revision: 1, domain: "greenfield_engineering",
    objective: "Compare methods", snapshot_id: null, scope: [], findings: [], hypothesis: null,
    next_action: "Review", state: "plan_ready", plan_sha256: "a".repeat(64), python_evaluation_draft: true,
  };
  const pending = {
    status: "pending", reason: null, requested_at: "", decided_at: null,
    project_has_review_profile: false, evaluation_package_status: "missing_assets",
  } as const;
  client.getResearchRun.mockResolvedValueOnce(null);
  client.getPythonPlanReview
    .mockResolvedValueOnce({ ...pending, automatic_setup_blocker: "approved_runtime_required" })
    .mockResolvedValueOnce({ ...pending, automatic_setup_blocker: "approved_baseline_required" });
  const prior = client.getPythonPlanReview.mock.calls.length;
  const requests = client.requestPythonPlanReview.mock.calls.length;
  const approvals = client.approveResearchPlan.mock.calls.length;
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan}
    canApprove canAuthorizeBudget automaticPythonModelAvailable={false} /></QueryClientProvider>);
  const review = await screen.findByRole("region", { name: "Independent plan review" });
  expect(within(review).getByText(/No approved runtime is available yet/)).toBeVisible();
  expect(await within(review).findByText(/No reference baseline is approved for these inputs/, {}, { timeout: 7500 })).toBeVisible();
  expect(within(review).queryByText(/No approved runtime is available yet/)).not.toBeInTheDocument();
  expect(within(review).getByRole("button", { name: /^Approve and start$/ })).toBeDisabled();
  expect(client.getPythonPlanReview.mock.calls.slice(prior)).toEqual([
    [scope, plan.id, expect.any(AbortSignal)], [scope, plan.id, expect.any(AbortSignal)],
  ]);
  expect(client.requestPythonPlanReview).toHaveBeenCalledTimes(requests);
  expect(client.approveResearchPlan).toHaveBeenCalledTimes(approvals);
}, 10000);

it("shows pinned reference and proposed ceilings without claiming approval or measured execution", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const digest = "3a".repeat(32);
  const plan: ResearchPlan = {
    id: "proposed-python-envelope", revision: 1, domain: "greenfield_engineering", objective: "Compare methods",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    python_evaluation_draft: true, plan_sha256: "a".repeat(64),
    python_reference_baseline: { artifact_id: "artifact", object_version: "private-object-version",
      artifact_sha256: digest, size_bytes: 684, media_type: "application/json" },
    python_execution_resources: {
      vcpus: 1, memory_bytes: 268435456, overlay_bytes: 134217728, wall_seconds: 120, command_seconds: 60,
      cpu_seconds: 30, address_space_bytes: 134217728, open_files: 16, processes: 8,
      max_file_bytes: 1024, max_dataset_bytes: 2560, max_prediction_bytes: 1024, max_artifact_bytes: 0, max_artifacts: 0,
      artifact_retention_seconds: 0, max_log_bytes: 2048, max_evaluation_samples: 32, max_candidates_per_sample: 1,
      max_evaluation_bytes: 4096,
    },
  };
  client.getResearchRun.mockResolvedValueOnce(null);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan}
    canApprove canAuthorizeBudget automaticPythonModelAvailable={false} /></QueryClientProvider>);
  const summary = screen.getByRole("region", { name: "Proposed Python setup" });
  expect(within(summary).getByText(digest.slice(0, 12))).toHaveTextContent(digest.slice(0, 12));
  expect(within(summary).getByText(/not an evaluation approval/)).toBeVisible();
  expect(within(summary).getByText(/requested ceilings, not measured usage/)).toBeVisible();
  for (const [label, value] of [["Virtual CPUs", "1"], ["Guest memory", "256 MiB"], ["Writable storage", "128 MiB"],
    ["Guest time limit", "120 s"], ["Dataset input", "2,560 bytes"], ["Prediction output", "1 KiB"]] as const) {
    expect(within(summary).getByText(label).nextElementSibling).toHaveTextContent(value);
  }
  expect(within(summary).getByText("More sandbox and evaluation limits").closest("details")).not.toHaveAttribute("open");
  expect(summary).not.toHaveTextContent("private-object-version");
  expect(await screen.findByRole("button", { name: /^Approve and start$/ })).toBeDisabled();
});


it("shows approved evaluation setup separately from a blocked start and absent score", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "approved-setup-blocked-start", revision: 1, domain: "greenfield_engineering",
    objective: "Compare methods", snapshot_id: null, scope: [], findings: [], hypothesis: null,
    next_action: "Review", state: "plan_ready", plan_sha256: "a".repeat(64), python_evaluation_draft: true,
  };
  client.getResearchRun.mockResolvedValueOnce(null);
  client.getPythonPlanReview.mockResolvedValueOnce({
    status: "approved", reason: null, requested_at: "", decided_at: "", project_has_review_profile: true,
  });
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan}
    canApprove canAuthorizeBudget automaticPythonModelAvailable={false} /></QueryClientProvider>);
  expect(await screen.findByText("Evaluator approved this plan")).toBeVisible();
  expect(screen.getByRole("heading", { name: "Execution blocked" })).toBeVisible();
  expect(screen.getByText("No sandbox run recorded")).toBeVisible();
  expect(screen.getByText("No verified score yet")).toBeVisible();
  expect(screen.getByRole("button", { name: /^Approve and start$/ })).toBeDisabled();
});

it.each([
  ["constant-training-median-v1", "mae", "Training-set median"],
  ["constant-training-mean-v1", "rmse", "Training-set mean"],
] as const)("shows planned scalar reference %s without claiming execution", async (method, metric, title) => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "proposed-scalar-reference", revision: 1, domain: "greenfield_engineering", objective: "Compare methods",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    python_evaluation_draft: true, plan_sha256: "a".repeat(64),
    python_scalar_reference: { format: "supervised-scalar-development-v1", method, metric,
      feature_sha256: "b".repeat(64), training_sha256: "c".repeat(64), training_count: 12, development_count: 6,
      workspace_version_sha256: "d".repeat(64), manifest_sha256: "f".repeat(64) },
  };
  client.getResearchRun.mockResolvedValueOnce(null);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan}
    canApprove canAuthorizeBudget automaticPythonModelAvailable={false} /></QueryClientProvider>);
  const summary = screen.getByRole("region", { name: "Proposed Python setup" });
  expect(summary).toHaveTextContent("Proposed reference: " + title + " (" + metric.toUpperCase() + ")");
  expect(summary).toHaveTextContent("Verified inputs: 12 training rows, 6 development cases.");
  expect(within(summary).getByText("f".repeat(12))).toBeVisible();
  expect(summary).toHaveTextContent("This proposal is not a score or execution approval.");
  expect(summary).not.toHaveTextContent("c".repeat(12));
  expect(await screen.findByRole("button", { name: /^Approve and start$/ })).toBeDisabled();
});

it("presents investigation-only findings without asking for a candidate or unrelated quotations", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "argument", revision: 1, domain: "exploratory_research", objective: "Develop a logical argument",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review",
    state: "plan_ready", plan_sha256: "a".repeat(64),
  };
  const finished = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  client.getResearchRun.mockResolvedValueOnce({
    plan_id: plan.id, plan_sha256: plan.plan_sha256, control_state: "running", control_revision: 2,
    investigation: { ...finished, evidence: { review_kind: "live_objective_study",
      hypotheses: [{ title: "Argument", proposed_test: "Check both directions.", measurable: false }],
      citation_audit: [{ approach: "Argument", claims: [] }],
    } },
    experiment: { ...finished, evidence: { observation: "Review complete." } },
  } satisfies ResearchRun);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id + "?view=findings");
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan} canApprove /></QueryClientProvider>);
  expect(await screen.findByText("Proposed arguments and checks")).toBeVisible();
  expect(screen.queryByText(/Candidate needed|No candidate specified|matched quotations|proposed experiments/)).toBeNull();
  expect(screen.getByText("Review complete.")).not.toBeVisible();
  fireEvent.click(screen.getByText("Criteria review record"));
  expect(screen.getByText("Review complete.")).toBeVisible();
});

it("leads with findings limits and never offers a measured link for an unverified recommendation", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "findings-no-verified-decision", revision: 1, domain: "greenfield_engineering",
    objective: "Compare methods", snapshot_id: null, scope: [], findings: [], hypothesis: null,
    next_action: "Review", state: "plan_ready", plan_sha256: "a".repeat(64),
  };
  const finished = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  client.getResearchRun.mockResolvedValueOnce({
    plan_id: plan.id, plan_sha256: plan.plan_sha256, control_state: "running", control_revision: 2,
    investigation: { ...finished, evidence: { review_kind: "live_objective_study",
      experiment_selection: { status: "no_qualifying_candidate" },
      limitations: ["No separate confirmation was run."],
      citation_audit: [{ approach: "Rejected method", experiment: { status: "no_development_gain" } }],
      hypotheses: [{ title: "New approach", proposed_test: "Compare on development inputs." }],
    } },
    experiment: finished,
  } satisfies ResearchRun);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id + "?view=findings");
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan} canApprove /></QueryClientProvider>);
  expect(await screen.findByRole("heading", { name: "No independent result recorded" })).toBeVisible();
  expect(screen.getByText("Research recommendation: retain the baseline. No independent comparison was verified.")).toBeVisible();
  expect(screen.queryByRole("link", { name: "View measured comparison" })).not.toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Inspect evaluation record" })).toHaveAttribute("href", expect.stringContaining("?view=experiments"));
  const uncertainty = within(screen.getByRole("region", { name: "Remaining uncertainties" })).getByText("No separate confirmation was run.");
  const proposals = screen.getByRole("heading", { name: "Unverified hypotheses and proposed experiments" });
  expect(uncertainty.compareDocumentPosition(proposals) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByText(/Unsuccessful approach.*Rejected method/)).toBeVisible();
  expect(screen.getByText(/Quotation count not recorded/)).toBeVisible();
});
it("renders the exact receipt-backed numeric result once when it also appears in iteration history", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "numeric-receipt-once", revision: 1, domain: "greenfield_engineering",
    objective: "Compare metrics", snapshot_id: null, scope: [], findings: [], hypothesis: null,
    next_action: "Review", state: "plan_ready", plan_sha256: "a".repeat(64),
  };
  const finished = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  const candidate = "b".repeat(64);
  const numeric = {
    metric: "mae", k: null, samples: 8, baseline_score: 6.45, candidate_score: 3.18,
    candidate_minus_baseline: -3.27, direction: "minimize",
    baseline_receipt_sha256: "c".repeat(64), candidate_receipt_sha256: "d".repeat(64),
  } as const;
  client.getResearchRun.mockResolvedValueOnce({
    plan_id: plan.id, plan_sha256: plan.plan_sha256, control_state: "running", control_revision: 2,
    investigation: { ...finished, evidence: { review_kind: "live_objective_study" } }, experiment: finished,
    restricted_execution: { status: "completed", workspace_version_sha256: candidate, numeric_result: numeric },
    experiment_history: { iterations: [{ iteration: 1, status: "completed",
      candidate_version_sha256: candidate, numeric_result: numeric }] },
  } satisfies ResearchRun);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id + "?view=experiments");
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan} canApprove /></QueryClientProvider>);
  expect(await screen.findByRole("table", { name: "MAE score comparison" })).toBeVisible();
  expect(screen.getAllByRole("table", { name: "MAE score comparison" })).toHaveLength(1);
  expect(within(screen.getByRole("region", { name: "Experiment history" }))
    .getByRole("table", { name: "MAE score comparison" })).toBeVisible();
});

const accessStatuses = [401, 403, 404, 503] as const;
function scopedReadFailure(status: number) {
  return new ApiError({ type: "about:blank", status, title: "Scoped read rejected",
    detail: "Scoped read returned " + status, code: "SCOPED_READ_ERROR", request_id: "scope-regression" });
}
function cachedWorkspaceCase(status: number) {
  const scope = { workspaceId: "w", projectId: "p" };
  const digest = "a".repeat(64);
  const plan: ResearchPlan = { id: "scoped-cached-visibility-" + status, revision: 1, domain: "repository",
    objective: "Inspect scoped evidence", snapshot_id: "snapshot", scope: [{ path: "source.py", reason: "Pinned file", line: null }],
    findings: [], hypothesis: null, next_action: "Review", state: "scope_proposed", plan_sha256: digest };
  const lane = { status: "succeeded", attempt: 1, error: null, evidence: null } as const;
  const run: ResearchRun = { plan_id: plan.id, plan_sha256: digest, mode: "static_review",
    control_state: "running", control_revision: 0,
    investigation: { ...lane, evidence: { observation: "Cached research observation" } }, experiment: lane };
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return { scope, plan, run, cache };
}

it.each(accessStatuses)("only preserves cached run evidence for a transient refresh failure (%s)", async status => {
  const { scope, plan, run, cache } = cachedWorkspaceCase(status);
  const key = ["research-run", scope.workspaceId, scope.projectId, plan.id];
  client.getResearchRun.mockResolvedValue(run);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={cache}><ResearchWorkspace scope={scope} plan={plan} canApprove /></QueryClientProvider>);
  expect(await screen.findByText("Cached research observation")).toBeVisible();
  client.getResearchRun.mockRejectedValue(scopedReadFailure(status));
  await act(async () => { await cache.invalidateQueries({ queryKey: key, exact: true }); });
  expect(await screen.findByText("Scoped read returned " + status)).toBeVisible();
  if (status === 503) expect(screen.getByText("Cached research observation")).toBeVisible();
  else expect(screen.queryByText("Cached research observation")).not.toBeInTheDocument();
});

it.each([401, 403])("removes cached research controls when scoped access is denied (%s)", async status => {
  const { scope, plan, run, cache } = cachedWorkspaceCase(status);
  const key = ["research-run", scope.workspaceId, scope.projectId, plan.id];
  const active = { ...run, investigation: { ...run.investigation, evidence: { review_kind: "live_objective_study" } },
    experiment: { ...run.experiment, status: "running" as const }, mode: "objective_review" as const };
  const approvalCount = client.approveResearchPlan.mock.calls.length;
  const executionCount = client.startResearchExecution.mock.calls.length;
  const commandCount = client.commandResearchRun.mock.calls.length;
  client.getResearchRun.mockResolvedValue(active);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={cache}><ResearchWorkspace scope={scope} plan={plan} canApprove canControl /></QueryClientProvider>);
  expect(await screen.findByRole("button", { name: "Download research report" })).toBeVisible();
  expect(screen.getByRole("button", { name: "Cancel run" })).toBeVisible();
  client.getResearchRun.mockRejectedValue(scopedReadFailure(status));
  await act(async () => { await cache.invalidateQueries({ queryKey: key, exact: true }); });
  expect(await screen.findByRole("heading", { name: "Research run unavailable" })).toBeVisible();
  expect(screen.queryByRole("button", { name: /Approve|Cancel|Download|Start experimentation/i })).not.toBeInTheDocument();
  expect(client.approveResearchPlan.mock.calls).toHaveLength(approvalCount);
  expect(client.startResearchExecution.mock.calls).toHaveLength(executionCount);
  expect(client.commandResearchRun.mock.calls).toHaveLength(commandCount);
});

it.each(accessStatuses)("only preserves cached source bytes for a transient refresh failure (%s)", async status => {
  const { scope, plan, run, cache } = cachedWorkspaceCase(status);
  const key = ["research-source", scope.workspaceId, scope.projectId, plan.id, "source.py"];
  client.getResearchRun.mockResolvedValue(run);
  client.getResearchSource.mockResolvedValue({ text: "# Cached pinned source", sha256: "c".repeat(64), path: "source.py" });
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id + "?view=code");
  render(<QueryClientProvider client={cache}><ResearchWorkspace scope={scope} plan={plan} canApprove /></QueryClientProvider>);
  fireEvent.click(screen.getByRole("button", { name: /source.py/ }));
  expect(await screen.findByText("# Cached pinned source")).toBeVisible();
  client.getResearchSource.mockRejectedValue(scopedReadFailure(status));
  await act(async () => { await cache.invalidateQueries({ queryKey: key, exact: true }); });
  expect(await screen.findByText("Scoped read returned " + status)).toBeVisible();
  if (status === 503) expect(screen.getByText("# Cached pinned source")).toBeVisible();
  else {
    expect(screen.queryByText("# Cached pinned source")).not.toBeInTheDocument();
    expect(screen.queryByText("c".repeat(64))).not.toBeInTheDocument();
  }
});

it.each([
  ["queued", null, "Dataset preparation in progress"],
  ["ready", null, "Dataset preparation in progress"],
  ["ready", "successor", "Revised plan available"],
  ["failed", null, "Work stopped during dataset preparation"],
] as const)("restores saved import %s (%s) without repeating acquisition or approval", async (status, successor, title) => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "persisted", revision: 1, domain: "greenfield_engineering", objective: "Compare numerical models",
    scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    snapshot_id: null, plan_sha256: "a".repeat(64), python_evaluation_draft: true,
    source_version_ids: ["source-immutable"], repo_context_id: "repository-immutable",
  };
  const submissions = client.importDevelopmentInputs.mock.calls.length;
  client.getResearchRun.mockResolvedValueOnce(null);
  client.getPythonPlanReview.mockResolvedValueOnce({
    status: "pending", automatic_setup_blocker: "select_development_dataset", project_has_review_profile: false,
    dataset_setup: { import_id: "durable-import", status, successor_plan_id: successor },
  });
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan}
    canApprove canAuthorizeBudget automaticPythonModelAvailable /></QueryClientProvider>);
  expect(await screen.findByText("durable-import")).toBeVisible();
  expect(screen.getByRole("heading", { name: title })).toBeVisible();
  expect(screen.queryByRole("button", { name: /Prepare dataset|Approve and start/ })).toBeNull();
  if (successor) expect(screen.getByRole("link", { name: /Open the revised plan/ })).toHaveAttribute("href", "/w/w/p/p/research/successor");
  expect(client.importDevelopmentInputs).toHaveBeenCalledTimes(submissions);
  fireEvent.click(screen.getByText("Saved inputs for revision 1"));
  expect(screen.getByText("source-immutable")).toBeVisible();
  expect(screen.getByText("repository-immutable")).toBeVisible();
});

it.each([undefined, false, true])("guards public lookup on durable server capability %s", async capability => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "durable-consent", revision: 1, domain: "greenfield_engineering", objective: "Compare estimators.",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    python_evaluation_draft: true, plan_sha256: "a".repeat(64),
  };
  client.getResearchRun.mockResolvedValueOnce(null);
  client.getPythonPlanReview.mockResolvedValueOnce({ status: "pending" });
  client.requestPythonPlanReview.mockResolvedValueOnce({ status: "pending", automatic_start: "authorized" });
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan}
    canApprove canAuthorizeBudget automaticPythonModelAvailable publicReferencesEnabled pythonPublicReferenceConsentAvailable={capability} /></QueryClientProvider>);
  const start = await screen.findByRole("button", { name: "Approve and start" });
  const opt = screen.queryByRole("checkbox", { name: /Allow bounded public/ });
  expect(screen.getByText(capability === true ? /External reads are off by default/ : capability === false
    ? /Live public reference lookup is unavailable/ : /Public reference availability is not confirmed/)).toBeVisible();
  if (capability) {
    expect(opt).not.toBeNull();
    expect(opt).not.toBeChecked();
    fireEvent.click(opt!);
  } else expect(opt).toBeNull();
  fireEvent.click(start);
  await waitFor(() => {
    if (capability) expect(client.requestPythonPlanReview).toHaveBeenLastCalledWith(scope, plan, expect.anything(), undefined, true);
    else expect(client.requestPythonPlanReview).toHaveBeenLastCalledWith(scope, plan, expect.anything());
  });
});

it.each([false, true])("allows unchanged experiment setup refresh only when granted (%s)", async allowed => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "setup-refresh", revision: 1, domain: "greenfield_engineering", objective: "Measure estimators.",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: "a".repeat(64), can_refresh_experiment_setup: allowed,
  };
  client.getResearchRun.mockResolvedValueOnce(null);
  client.reviseResearchPlan.mockResolvedValueOnce({ ...plan, id: "setup-successor", revision: 2 });
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan}
    canApprove canControl /></QueryClientProvider>);
  const modal = document.querySelector<HTMLDialogElement>('dialog[aria-label="Revise objective"]')!;
  modal.close = () => { modal.open = false; };
  modal.showModal = () => { modal.open = true; };
  fireEvent.click(await screen.findByRole("button", { name: "Revise objective" }));
  const edit = within(modal);
  const save = edit.getByRole("button", { name: "Save revision" });
  if (allowed) {
    await waitFor(() => expect(save).toBeEnabled());
    expect(edit.getByText(/using its saved interpretation/)).toBeVisible();
  } else {
    expect(save).toBeDisabled();
    fireEvent.change(edit.getByLabelText("Research objective"), { target: { value: "Measure robust estimators." } });
    expect(save).toBeEnabled();
    expect(edit.queryByText(/using its saved interpretation/)).toBeNull();
  }
  fireEvent.click(save);
  await waitFor(() => expect(client.reviseResearchPlan).toHaveBeenLastCalledWith(
    scope, plan, allowed ? plan.objective : "Measure robust estimators.", expect.any(String), undefined, false,
  ));
});

it("does not blame implementation requirements when a missing candidate coincides with a recorded model budget limit", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "budget-no-candidate", revision: 1, domain: "greenfield_engineering", objective: "Compare estimators.",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: "a".repeat(64), python_evaluation_draft: true,
  };
  const lane = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  client.getResearchRun.mockResolvedValueOnce({
    plan_id: plan.id, plan_sha256: plan.plan_sha256, control_state: "running", control_revision: 1,
    investigation: { ...lane, evidence: { review_kind: "live_objective_study", model_limits: [{reason: "model_budget_reached"}] } },
    experiment: lane, restricted_execution: { status: "blocked", reason_code: "object_candidate_missing",
      reason: "Revise the implementation requirements before requesting experiment approval." },
  });
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan}
    canApprove canControl /></QueryClientProvider>);
  expect(await screen.findByText(/recorded an approved model limit before sandbox execution/)).toBeVisible();
  expect(screen.queryByText(/Revise the implementation requirements/)).toBeNull();
  expect(screen.getByText(/Starting a new run can use more model calls and may incur charges/)).toBeVisible();
});

it.each([false, true])("sends the optional local aggregate cap policy only when advertised (%s)", async capable => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "local-token-approval", revision: 1, domain: "greenfield_engineering", objective: "Compare estimators.",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: "a".repeat(64), python_evaluation_draft: true,
  };
  client.getResearchRun.mockResolvedValueOnce(null);
  client.getPythonPlanReview.mockResolvedValueOnce(null);
  client.requestPythonPlanReview.mockResolvedValueOnce({ status: "pending", automatic_start: "authorized" });
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan}
    canApprove canAuthorizeBudget automaticPythonMeteredModelAvailable localPythonAggregateTokenCapOptional={capable} localPythonAggregateCallCapOptional={capable} /></QueryClientProvider>);
  const start = await screen.findByRole("button", { name: "Approve and start with paid model usage" });
  expect(screen.getByText(capable ? /no aggregate token cap/ : /24,000 tokens/)).toBeVisible();
  fireEvent.click(start);
  await waitFor(() => expect(client.requestPythonPlanReview).toHaveBeenLastCalledWith(scope, plan, {
    max_calls: 6, max_tokens: 24000, max_iterations: 1, max_spend_micros: 0,
    ...(capable ? { disable_aggregate_token_cap: true, disable_aggregate_call_cap: true } : {}),
  }, true));
});

it.each([false, true])("clarifies starter methodology only for a validated inferred experiment (%s)", async inferred => {
  const scope = { workspaceId: "w", projectId: "p" };
  const legacy = "No method has been selected. The starter review does not determine which resources or execution permissions the objective needs.";
  const plan: ResearchPlan = {
    id: "inferred-copy", revision: 1, domain: "greenfield_engineering", objective: "Compare estimators.",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: "a".repeat(64), inferred_python_draft: inferred, python_evaluation_draft: inferred,
    methodology_rationale: legacy,
    objective_understanding: { clarification_answers: [], interpretation: {
      intent: "Compare methods", problem: "Estimate a target", expected_outcomes: [], deliverables: [],
      declared_constraints: [], explicit_constraint_quotes: [], inferred_constraints: [], assumptions: [],
      unspecified_information: [], success_criteria: [], clarifying_questions: [],
    } },
  };
  client.getResearchRun.mockResolvedValueOnce(null);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan} canApprove /></QueryClientProvider>);
  const replacement = /The saved interpretation proposes an independently evaluated Python experiment/;
  if (inferred) {
    expect(await screen.findAllByText(replacement)).not.toHaveLength(0);
    expect(screen.queryAllByText(legacy)).toHaveLength(0);
  } else {
    expect(await screen.findAllByText(legacy)).not.toHaveLength(0);
    expect(screen.queryAllByText(replacement)).toHaveLength(0);
  }
});

it("pins explicit opt-out consent only on the ordinary local investigation approval", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "ordinary-local", revision: 1, domain: "greenfield_engineering", objective: "Explain a result.",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: "a".repeat(64), experimental_execution_scope: {
      mode: "investigation_only", requirement: "not_requested", runtime: "Not needed", evaluation: "Review", blockers: [],
    },
  };
  client.getResearchRun.mockResolvedValueOnce(null);
  const lane = { status: "queued", attempt: 0, evidence: null, error: null } as const;
  client.approveResearchPlan.mockResolvedValueOnce({ investigation: lane, experiment: lane, control_state: "running" });
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan}
    canApprove canAuthorizeBudget objectiveModelReady localObjectiveModels localInvestigationAggregateCapsOptional /></QueryClientProvider>);
  fireEvent.click(await screen.findByRole("checkbox", { name: /Use research agents for a new analysis/ }));
  const consent = screen.getByRole("checkbox", { name: /Allow paid model use for this local investigation/ });
  expect(consent).not.toBeChecked();
  fireEvent.click(consent);
  fireEvent.click(screen.getByRole("button", { name: /Approve and start model research/ }));
  await waitFor(() => expect(client.approveResearchPlan).toHaveBeenLastCalledWith(scope, plan, "local_development",
    expect.objectContaining({ max_calls: 6, max_tokens: 24000, disable_aggregate_call_cap: true, disable_aggregate_token_cap: true }),
    false, false, false, true));
});

it.each([undefined, true])("offers exact registered cancellation only on positive server capability (%s)", async capability => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = {
    id: "registered-cancel", domain: "greenfield_engineering", revision: 1, objective: "Compare models",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: "a".repeat(64), python_evaluation_draft: true,
  };
  const lane = { status: "succeeded", attempt: 1, evidence: null, error: null } as const;
  const run: ResearchRun = {
    plan_id: plan.id, plan_sha256: plan.plan_sha256, control_state: "running", control_revision: 2,
    investigation: lane, experiment: lane, can_cancel_registered_experiment: capability,
    restricted_execution: { status: "running", comparison_id: "f078327d-c33e-4906-b1e9-0caeb20f9399" },
  };
  const request = client.cancelRegisteredExperiment.mock.calls.length;
  client.getResearchRun.mockResolvedValueOnce(run);
  if (capability) {
    const cancelled = { ...run, control_state: "cancelled", control_revision: 3, can_cancel_registered_experiment: false,
      registered_experiment_cleanup_pending: true,
      restricted_execution: { ...run.restricted_execution, status: "blocked" } };
    client.cancelRegisteredExperiment.mockResolvedValueOnce(cancelled);
    client.getResearchRun.mockResolvedValueOnce(cancelled);
  }
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan} canApprove /></QueryClientProvider>);
  await screen.findByRole("region", { name: "Experiment execution" });
  if (!capability) {
    expect(screen.queryByRole("button", { name: "Cancel sandbox experiment" })).toBeNull();
    expect(client.cancelRegisteredExperiment).toHaveBeenCalledTimes(request);
    return;
  }
  const modal = document.querySelector<HTMLDialogElement>('dialog[aria-label="Cancel sandbox experiment?"]')!;
  modal.showModal = () => { modal.open = true; };
  modal.close = () => { modal.open = false; };
  fireEvent.click(screen.getByRole("button", { name: "Cancel sandbox experiment" }));
  expect(client.cancelRegisteredExperiment).toHaveBeenCalledTimes(request);
  fireEvent.click(within(modal).getByRole("button", { name: "Confirm sandbox cancellation" }));
  await waitFor(() => expect(client.cancelRegisteredExperiment).toHaveBeenLastCalledWith(scope, plan.id, {
    comparison_id: run.restricted_execution!.comparison_id, plan_sha256: plan.plan_sha256, control_revision: 2,
  }));
  expect(await screen.findByText("Cancellation accepted. Sandbox cleanup is pending. Earlier verified evidence remains available.")).toBeVisible();
});

it.each(["not_requested", "required"] as const)("respects the explicit experiment requirement %s for source outputs", async requirement => {
  const scope = { workspaceId: "w", projectId: "p" };
  const digest = "a".repeat(64);
  const plan: ResearchPlan = {
    id: "source-scope", revision: 1, domain: "greenfield_engineering", objective: "Draft a reference function",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: digest, generate_workspace: true,
    experimental_execution_scope: { mode: requirement === "required" ? "reviewed_python" : "investigation_only",
      requirement, runtime: "", evaluation: "", blockers: [] },
  };
  client.getResearchRun.mockResolvedValue({
    plan_id: plan.id, plan_sha256: digest, mode: "objective_review", control_state: "running", control_revision: 0,
    investigation: { status: "succeeded", attempt: 1, error: null, evidence: { review_kind: "live_objective_study" } },
    experiment: { status: "succeeded", attempt: 1, error: null, evidence: {} },
    restricted_execution: { status: "blocked", reason_code: "evaluator_binding_missing",
      reason: "No independent evaluator has approved this plan." },
  } satisfies ResearchRun);
  window.history.replaceState(null, "", "/w/w/p/p/research/source-scope?view=code");
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan} canApprove /></QueryClientProvider>);
  if (requirement === "required") {
    expect(await screen.findByText("No independent evaluator has approved this plan.")).toBeVisible();
    expect(screen.queryByRole("heading", { name: "Code review only" })).not.toBeInTheDocument();
  } else {
    expect(await screen.findByRole("heading", { name: "Code review only" })).toBeVisible();
    expect(screen.queryByText("No independent evaluator has approved this plan.")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Inspect experiment" })).not.toBeInTheDocument();
  }
});

it("shows active and completed generated sandbox rounds with recorded receipts and usage but no score table", async () => {
  const scope = { workspaceId: "w", projectId: "p" };
  const digest = "a".repeat(64);
  const baselineReceipt = "b".repeat(64);
  const candidateReceipt = "c".repeat(64);
  const plan: ResearchPlan = {
    id: "sandbox-rounds", revision: 1, domain: "greenfield_engineering", objective: "Compare two algorithms",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
    plan_sha256: digest, generate_workspace: true,
  };
  client.getResearchRun.mockResolvedValue({
    plan_id: plan.id, plan_sha256: digest, mode: "objective_review", control_state: "running", control_revision: 0,
    investigation: { status: "succeeded", attempt: 1, error: null, evidence: { review_kind: "live_objective_study" } },
    experiment: { status: "succeeded", attempt: 1, error: null, evidence: {} },
    restricted_execution: { status: "running" },
    experiment_history: { iterations: [
      { iteration: 1, candidate_version_sha256: digest, status: "completed", resource_usage: { elapsed_seconds: 3 },
        result: { cases: 6, baseline_correct: 4, candidate_correct: 5,
          baseline_receipt_sha256: baselineReceipt, candidate_receipt_sha256: candidateReceipt } },
      { iteration: 2, candidate_version_sha256: "d".repeat(64), status: "running" },
    ] },
  } satisfies ResearchRun);
  window.history.replaceState(null, "", "/w/w/p/p/research/sandbox-rounds?view=sandboxes");
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan} canApprove /></QueryClientProvider>);
  const runs = within(await screen.findByRole("region", { name: "Generated-code sandbox runs" }));
  expect(runs.getByRole("list", { name: "Recorded sandbox rounds" })).toBeVisible();
  expect(runs.getByText(/Running isolated experiments/)).toBeVisible();
  expect(runs.getByText(/Independent evaluation recorded/)).toBeVisible();
  expect(runs.getByText(baselineReceipt)).toBeInTheDocument();
  expect(runs.getByText(candidateReceipt)).toBeInTheDocument();
  expect(runs.getByText("Elapsed time: 3 s")).toBeVisible();
  expect(runs.queryByRole("table")).not.toBeInTheDocument();
});

it("lets a read-only viewer retry an unavailable report but refuses an unverified download", async () => {
  const scope = { workspaceId: "viewer-workspace", projectId: "viewer-project" };
  const digest = "a".repeat(64);
  const plan: ResearchPlan = {
    id: "viewer-report", revision: 1, domain: "exploratory_research", objective: "Compare saved research evidence",
    snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready", plan_sha256: digest,
  };
  const lane = { status: "succeeded", attempt: 1, error: null, evidence: null } as const;
  client.getResearchRun.mockResolvedValue({
    plan_id: plan.id, plan_sha256: digest, mode: "objective_review", control_state: "running", control_revision: 0,
    investigation: { ...lane, evidence: { review_kind: "live_objective_study", research_status: "completed" } }, experiment: lane,
  } satisfies ResearchRun);
  client.downloadObjectiveReport.mockRejectedValueOnce(new ApiError({
    type: "about:blank", status: 404, title: "Report unavailable",
    detail: "This saved report is not available yet.", code: "NOT_FOUND", request_id: "report-404",
  })).mockResolvedValueOnce({
    blob: new Blob(["synthetic report"]), sha256: null, filename: "research-viewer-report.json",
  });
  const approvalCount = client.approveResearchPlan.mock.calls.length;
  const executionCount = client.startResearchExecution.mock.calls.length;
  window.history.replaceState(null, "", "/w/viewer-workspace/p/viewer-project/research/viewer-report?view=code");
  render(<QueryClientProvider client={new QueryClient()}><ResearchWorkspace scope={scope} plan={plan} canApprove={false} canControl={false} /></QueryClientProvider>);
  expect(screen.queryByRole("button", { name: /Approve|Start experimentation|Cancel run/i })).not.toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: /^Research report$/ }));
  expect(await screen.findByText("This saved report is not available yet.")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: /^Research report$/ }));
  expect(await screen.findByText(/could not be verified against the server's SHA-256/)).toBeVisible();
  expect(client.downloadObjectiveReport).toHaveBeenLastCalledWith(scope, plan.id);
  expect(client.approveResearchPlan.mock.calls).toHaveLength(approvalCount);
  expect(client.startResearchExecution.mock.calls).toHaveLength(executionCount);
});

it.each([503, 403])("handles an armed plan review read returning %i without resubmitting approval", async status => {
  const scope = { workspaceId: "w", projectId: "p" };
  const plan: ResearchPlan = { id: "armed-status-" + status, revision: 1, domain: "greenfield_engineering",
    objective: "Compare approaches", snapshot_id: null, scope: [], findings: [], hypothesis: null,
    next_action: "Review", state: "plan_ready", plan_sha256: "a".repeat(64), python_evaluation_draft: true };
  const key = ["python-plan-review", scope.workspaceId, scope.projectId, plan.id];
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const armed = { status: "pending", automatic_start: "authorized" };
  cache.setQueryData(key, armed);
  client.getResearchRun.mockResolvedValueOnce(null);
  client.getPythonPlanReview.mockRejectedValueOnce(scopedReadFailure(status));
  const writes = [client.requestPythonPlanReview, client.approveResearchPlan, client.startResearchExecution];
  const counts = writes.map(fn => fn.mock.calls.length);
  window.history.replaceState(null, "", "/w/w/p/p/research/" + plan.id);
  render(<QueryClientProvider client={cache}><ResearchWorkspace scope={scope} plan={plan}
    canApprove canAuthorizeBudget automaticPythonModelAvailable={false} /></QueryClientProvider>);
  if (status === 503) {
    const retry = await screen.findByRole("button", { name: "Retry review status" });
    expect(screen.getByText(/Automatic start is authorized for this exact revision/)).toBeVisible();
    expect(screen.getByText("Last recorded status")).toBeVisible();
    client.getPythonPlanReview.mockResolvedValueOnce({ ...armed, automatic_start: "expired" });
    fireEvent.click(retry);
    expect(await screen.findByText(/Automatic start authorization expired/)).toBeVisible();
  } else {
    expect(await screen.findByRole("region", { name: "Research run unavailable" })).toBeVisible();
    expect(screen.queryByText(/Automatic start is authorized for this exact revision/)).not.toBeInTheDocument();
  }
  expect(writes.map(fn => fn.mock.calls.length)).toEqual(counts);
});
