import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ApiError, networkProblem } from "../../lib/problem";
import { ResearchScreen } from "./ResearchScreen";

const currentRole = vi.hoisted(() => ({ value: "developer" }));
const client = vi.hoisted(() => ({ researchCapabilities: vi.fn(), createResearchPlan: vi.fn(), reviseResearchPlan: vi.fn(), interpretObjective: vi.fn(), getResearchPlan: vi.fn(), listDatasets: vi.fn().mockResolvedValue({ items: [] }), listArtifacts: vi.fn().mockResolvedValue({ items: [] }) }));
vi.mock("../../api/session", () => ({ useSession: () => ({ client }) }));
vi.mock("../../api/queries", async (importOriginal) => ({
  ...await importOriginal<typeof import("../../api/queries")>(),
  useMe: () => ({ data: { workspace_roles: { workspace: currentRole.value } } }),
  useProject: () => ({ data: { durable: true, status: "active" } }),
}));
vi.mock("../../lib/router", () => ({ navigate: vi.fn() }));
vi.mock("./ResearchWorkspace", () => ({ ResearchWorkspace: () => null }));
vi.mock("./ResearchHistory", () => ({ ResearchPlanList: () => null, researchHistoryKey: () => ["research-history"] }));
vi.mock("./RepositoryAttachment", () => ({
  RepositoryAttachment: () => null, useRepositoryAttachment: () => ({ pending: false }),
}));

afterEach(() => { cleanup(); vi.clearAllMocks(); currentRole.value = "developer"; });

it("keeps an over-limit objective intact and counts Unicode characters like the API", async () => {
  const scope = { workspaceId: "workspace", projectId: "project" };
  client.researchCapabilities.mockResolvedValue({ objective_review: true });
  client.createResearchPlan.mockResolvedValue({ id: "plan" });
  render(<QueryClientProvider client={new QueryClient()}><ResearchScreen scope={scope} /></QueryClientProvider>);
  const field = await screen.findByLabelText("Research objective");
  const save = await screen.findByRole("button", { name: "Save objective as pending" });
  const allowed = "🔍".repeat(1000);
  fireEvent.change(field, { target: { value: allowed + "!" } });
  expect(field).toHaveValue(allowed + "!");
  expect(screen.getByText(/Your full text is still here/)).toBeInTheDocument();
  expect(save).toBeDisabled();
  fireEvent.change(field, { target: { value: allowed } });
  fireEvent.click(save);
  await waitFor(() => expect(client.createResearchPlan).toHaveBeenCalledWith(scope, expect.objectContaining({
    objective: allowed,
  }), expect.any(String)));
});

it("keeps the source list bounded and preserves the supplied order without duplicates", async () => {
  const scope = { workspaceId: "workspace", projectId: "project" };
  client.researchCapabilities.mockResolvedValue({ objective_review: true });
  client.createResearchPlan.mockResolvedValue({ id: "plan" });
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchScreen scope={scope} initialObjective="Compare the published durability guarantees." />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByText("References, constraints and work limits"));
  const field = screen.getByLabelText("Reference or URL");
  const save = await screen.findByRole("button", { name: "Save objective as pending" });
  fireEvent.change(field, { target: { value: "a\nb\nc\nd" } });
  expect(save).toBeDisabled();
  fireEvent.change(field, { target: { value: "https://a.example/\nhttps://b.example/\nhttps://a.example/" } });
  fireEvent.click(save);
  await waitFor(() => expect(client.createResearchPlan).toHaveBeenCalledWith(scope, expect.objectContaining({
    external_references: ["https://a.example/", "https://b.example/"],
  }), expect.any(String)));
});

it.each([false, true])("keeps code drafting explicit in an automatically suggested method (%s)", async draftCode => {
  const scope = { workspaceId: "workspace", projectId: "project" };
  client.researchCapabilities.mockResolvedValue({ objective_review: true });
  client.createResearchPlan.mockResolvedValue({ id: "plan" });
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchScreen scope={scope} initialObjective="Build an argument about prime numbers." />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByText(/Method and experiment settings/));
  const draft = await screen.findByRole("checkbox", { name: "Generate an experimental workspace for code review." });
  expect(draft).not.toBeChecked();
  if (draftCode) fireEvent.click(draft);
  fireEvent.click(await screen.findByRole("button", { name: "Save objective as pending" }));
  await waitFor(() => expect(client.createResearchPlan).toHaveBeenCalledWith(scope, expect.objectContaining({
    domain: "auto", objective: "Build an argument about prime numbers.",
    generate_workspace: draftCode ? true : undefined, experiment_required: undefined,
  }), expect.any(String)));
});

it("opts in explicitly without sending labeled cases or attaching a repository", async () => {
  const scope = { workspaceId: "workspace", projectId: "project" };
  const id = "synthetic-queue-priority-v1";
  client.researchCapabilities.mockResolvedValue({ python_experiment_available: true, registered_restricted_contracts: [{
    id, title: "Synthetic queue priority", feature_names: ["wait_time"], metric: "example metric",
  }] });
  client.createResearchPlan.mockResolvedValue({ id: "plan" });
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchScreen scope={scope} initialObjective="Compare queue prioritization strategies." />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByText(/Method and experiment settings/));
  const field = await screen.findByRole("combobox", { name: "Independent development evaluation" });
  const method = screen.getByRole("combobox", { name: "Research method" });
  expect(screen.queryByLabelText("Request an independently evaluated Python experiment")).toBeNull();
  expect(field).toHaveValue("");
  fireEvent.change(method, { target: { value: "exploratory_research" } });
  fireEvent.change(screen.getByLabelText("Optional decision benchmark (JSON)"), { target: { value: "not JSON" } });
  fireEvent.change(field, { target: { value: id } });
  fireEvent.change(field, { target: { value: "" } });
  expect(method).toHaveValue("exploratory_research");
  fireEvent.change(field, { target: { value: id } });
  expect(method).toBeDisabled();
  expect(screen.queryByLabelText("Optional decision benchmark (JSON)")).toBeNull();
  expect(screen.getByText(/Approved inputs: wait_time/)).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Save objective as pending" }));
  await waitFor(() => expect(client.createResearchPlan).toHaveBeenCalledWith(scope, expect.objectContaining({
    domain: "greenfield_engineering", generate_workspace: true, restricted_contract_id: id,
    decision_benchmark: undefined, snapshot_id: null,
  }), expect.any(String)));
});

it("creates an owner-opted complete Python draft with references and without benchmark labels", async () => {
  currentRole.value = "owner";
  const scope = { workspaceId: "workspace", projectId: "project" };
  client.researchCapabilities.mockResolvedValue({ python_experiment_available: true });
  client.createResearchPlan.mockResolvedValue({ id: "python-plan" });
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchScreen scope={scope} initialObjective="Predict a bounded numerical outcome." />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByText(/Method and experiment settings/));
  const optIn = await screen.findByLabelText("Request an independently evaluated Python experiment");
  expect(optIn).not.toBeChecked();
  fireEvent.change(screen.getByLabelText("Reference or URL"), { target: { value: "https://example.com" } });
  fireEvent.change(screen.getByLabelText("Optional decision benchmark (JSON)"), { target: { value: "not JSON" } });
  fireEvent.change(screen.getByLabelText("Research time limit"), { target: { value: "3600" } });
  fireEvent.change(screen.getByLabelText("Maximum work stages"), { target: { value: "2" } });
  fireEvent.click(optIn);
  expect(screen.getByLabelText("Reference or URL")).toHaveValue("https://example.com");
  expect(screen.queryByLabelText("Optional decision benchmark (JSON)")).toBeNull();
  fireEvent.click(await screen.findByRole("button", { name: "Save objective as pending" }));
  await waitFor(() => expect(client.createResearchPlan).toHaveBeenCalledWith(scope, expect.objectContaining({
    domain: "auto", generate_workspace: true, require_objective_completeness: true,
    python_evaluation_draft: true, decision_benchmark: undefined, external_references: ["https://example.com"], snapshot_id: null,
    work_limits: { max_stages: 4, max_elapsed_seconds: 900 },
  }), expect.any(String)));
});


it("pins a prepared dataset from the current project without requiring a forecasting method", async () => {
  currentRole.value = "owner";
  const scope = { workspaceId: "workspace", projectId: "project" };
  client.researchCapabilities.mockResolvedValue({ python_experiment_available: true });
  client.listDatasets.mockResolvedValueOnce({ items: [
    { id: "search", name: "Search corpus", latest: { id: "search-v1", corpus_version_id: "corpus" } },
  ], next_cursor: "next" }).mockResolvedValueOnce({ items: [
    { id: "ranking", name: "Ranking cases", latest: { id: "rank-v1", corpus_version_id: null } },
  ], next_cursor: null });
  client.createResearchPlan.mockResolvedValue({ id: "ranking-plan" });
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchScreen scope={scope} initialObjective="Compare two ranking algorithms." />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByText(/Method and experiment settings/));
  fireEvent.click(await screen.findByLabelText("Request an independently evaluated Python experiment"));
  const select = await screen.findByLabelText("Prepared development dataset (optional)");
  expect(screen.queryByRole("option", { name: "Search corpus" })).not.toBeInTheDocument();
  expect(client.listDatasets).toHaveBeenLastCalledWith(scope, "next");
  fireEvent.change(select, { target: { value: "rank-v1" } });
  fireEvent.click(await screen.findByRole("button", { name: "Save objective as pending" }));
  await waitFor(() => expect(client.createResearchPlan).toHaveBeenCalledWith(scope, expect.objectContaining({
    domain: "auto", dataset_version_id: "rank-v1", python_evaluation_draft: true,
  }), expect.any(String)));
});

it("offers a retry instead of hiding a failed prepared-dataset lookup", async () => {
  currentRole.value = "owner";
  const scope = { workspaceId: "workspace", projectId: "project" };
  client.researchCapabilities.mockResolvedValue({ python_experiment_available: true });
  client.listDatasets.mockRejectedValueOnce(new Error("Dataset list unavailable")).mockResolvedValueOnce({
    items: [{ id: "ranking", name: "Recovered dataset", latest: { id: "rank-v1", corpus_version_id: null } }],
    next_cursor: null,
  });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={queryClient}>
    <ResearchScreen scope={scope} initialObjective="Compare two ranking algorithms." />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByText(/Method and experiment settings/));
  fireEvent.click(await screen.findByLabelText("Request an independently evaluated Python experiment"));
  expect(await screen.findByText("Dataset list unavailable")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Retry dataset list" }));
  expect(await screen.findByRole("option", { name: "Recovered dataset" })).toBeVisible();
  expect(screen.queryByText("Dataset list unavailable")).not.toBeInTheDocument();
});

it("offers only project-scoped reference sources positively marked eligible by the artifact registry", async () => {
  currentRole.value = "owner";
  const scope = { workspaceId: "workspace", projectId: "project" };
  const tagged = { workspace_id: "workspace", project_id: "project", media_type: "application/json",
    content_sha256: "a".repeat(64), size_bytes: 110, reference_baseline_source_eligible: true };
  client.researchCapabilities.mockResolvedValue({ python_experiment_available: false });
  client.listDatasets.mockResolvedValueOnce({ items: [
    { name: "Prepared values", latest: { id: "prepared-version", corpus_version_id: null } },
  ], next_cursor: null });
  client.listArtifacts
    .mockResolvedValueOnce({ items: [
      { ...tagged, id: "foreign", project_id: "different-project", name: "Foreign reference" },
      { ...tagged, id: "unverified", reference_baseline_source_eligible: undefined, name: "Ordinary JSON" },
    ], next_cursor: "next-source-page" })
    .mockResolvedValueOnce({ items: [
      { ...tagged, id: "eligible", name: "Versioned comparator" },
      { ...tagged, id: "expired", reference_baseline_source_eligible: false, name: "Unavailable record" },
    ], next_cursor: null });
  client.createResearchPlan.mockResolvedValue({ id: "comparison-plan" });
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchScreen scope={scope} initialObjective="Compare predictions on fixed inputs." />
  </QueryClientProvider>);
  expect(client.listArtifacts).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByText(/Method and experiment settings/));
  fireEvent.click(await screen.findByLabelText("Request an independently evaluated Python experiment"));
  const dataset = await screen.findByRole("combobox", { name: "Prepared development dataset (optional)" });
  expect(client.listArtifacts).not.toHaveBeenCalled();
  fireEvent.change(dataset, { target: { value: "prepared-version" } });
  const reference = await screen.findByRole("combobox", { name: "Use an existing reference workspace (optional)" });
  expect(reference).toHaveValue("");
  expect(screen.getByText(/A selected source still needs independent validation/)).toBeVisible();
  expect(screen.queryByRole("option", { name: /Foreign reference|Ordinary JSON|Unavailable record/ })).toBeNull();
  expect(client.listArtifacts).toHaveBeenLastCalledWith(scope, "next-source-page");
  fireEvent.change(reference, { target: { value: "eligible" } });
  fireEvent.click(await screen.findByRole("button", { name: "Save objective as pending" }));
  await waitFor(() => expect(client.createResearchPlan).toHaveBeenCalledWith(scope, expect.objectContaining({
    dataset_version_id: "prepared-version", reference_baseline_artifact_id: "eligible", python_evaluation_draft: true,
  }), expect.any(String)));
});

it("refreshes the interpretation when only the selected reference changes or is cleared", async () => {
  currentRole.value = "owner";
  const scope = { workspaceId: "workspace", projectId: "project" };
  client.researchCapabilities.mockResolvedValue({ python_experiment_available: true, objective_preview_available: true });
  client.listDatasets.mockResolvedValueOnce({ items: [
    { name: "Prepared values", latest: { id: "prepared-version", corpus_version_id: null } },
  ], next_cursor: null });
  client.listArtifacts.mockResolvedValueOnce({ items: [{
    id: "eligible", name: "Versioned comparator", workspace_id: "workspace", project_id: "project",
    media_type: "application/json", content_sha256: "a".repeat(64), size_bytes: 110,
    reference_baseline_source_eligible: true,
  }], next_cursor: null });
  client.interpretObjective.mockResolvedValue({
    intent: "Compare predictions", problem: "Predict a scalar", expected_outcomes: [], deliverables: [],
    explicit_constraint_quotes: [], inferred_constraints: [], assumptions: [], success_criteria: [],
    declared_constraints: [], unspecified_information: [], clarifying_questions: [], receipt: "receipt",
  });
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchScreen scope={scope} initialObjective="Compare predictions on fixed inputs." />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByText(/Method and experiment settings/));
  fireEvent.click(await screen.findByLabelText("Request an independently evaluated Python experiment"));
  fireEvent.change(await screen.findByLabelText("Prepared development dataset (optional)"),
    { target: { value: "prepared-version" } });
  const lookup = await screen.findByLabelText("Use an existing reference workspace (optional)");
  const interpret = () => screen.findByRole("button", { name: "Interpret objective" });
  fireEvent.click(await interpret());
  expect(await screen.findByRole("heading", { name: "Objective interpretation" })).toBeVisible();
  expect(client.interpretObjective.mock.lastCall?.[1]).not.toHaveProperty("reference_baseline_artifact_id");
  fireEvent.change(lookup, { target: { value: "eligible" } });
  expect(screen.queryByRole("heading", { name: "Objective interpretation" })).toBeNull();
  fireEvent.click(await interpret());
  expect(await screen.findByRole("heading", { name: "Objective interpretation" })).toBeVisible();
  expect(client.interpretObjective.mock.lastCall?.[1]).toMatchObject({
    dataset_version_id: "prepared-version", reference_baseline_artifact_id: "eligible",
  });
  fireEvent.change(lookup, { target: { value: "" } });
  expect(screen.queryByRole("heading", { name: "Objective interpretation" })).toBeNull();
  expect(client.createResearchPlan).not.toHaveBeenCalled();
});

it("does not carry a previous reference selection after changing the prepared dataset", async () => {
  currentRole.value = "owner";
  const scope = { workspaceId: "workspace", projectId: "project" };
  client.researchCapabilities.mockResolvedValue({ python_experiment_available: false });
  client.listDatasets.mockResolvedValueOnce({ items: [
    { name: "Prepared values", latest: { id: "prepared-version", corpus_version_id: null } },
    { name: "Other values", latest: { id: "other-version", corpus_version_id: null } },
  ], next_cursor: null });
  client.listArtifacts.mockResolvedValueOnce({ items: [
    { id: "eligible", workspace_id: "workspace", project_id: "project", name: "Versioned comparator",
      content_sha256: "b".repeat(64), reference_baseline_source_eligible: true },
  ], next_cursor: null });
  client.createResearchPlan.mockResolvedValue({ id: "no-baseline-plan" });
  const queryClient = new QueryClient();
  render(<QueryClientProvider client={queryClient}>
    <ResearchScreen scope={scope} initialObjective="Compare predictions on fixed inputs." />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByText(/Method and experiment settings/));
  fireEvent.click(await screen.findByLabelText("Request an independently evaluated Python experiment"));
  const dataset = await screen.findByRole("combobox", { name: "Prepared development dataset (optional)" });
  fireEvent.change(dataset, { target: { value: "prepared-version" } });
  const reference = await screen.findByRole("combobox", { name: "Use an existing reference workspace (optional)" });
  fireEvent.change(reference, { target: { value: "eligible" } });
  act(() => queryClient.setQueryData(["artifacts", scope.workspaceId, scope.projectId], { items: [], next_cursor: null }));
  expect(await screen.findByText(/This reference workspace is no longer available/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Save objective as pending" })).toBeDisabled();
  expect(client.createResearchPlan).not.toHaveBeenCalled();
  fireEvent.change(dataset, { target: { value: "other-version" } });
  expect(screen.queryByRole("combobox", { name: "Use an existing reference workspace (optional)" })).toBeNull();
  fireEvent.click(await screen.findByRole("button", { name: "Save objective as pending" }));
  await waitFor(() => expect(client.createResearchPlan).toHaveBeenCalledWith(scope,
    expect.not.objectContaining({ reference_baseline_artifact_id: expect.anything() }), expect.any(String)));
  expect(client.createResearchPlan.mock.lastCall?.[1]).toMatchObject({ dataset_version_id: "other-version" });
});

it("shows a separate model interpretation without saving or changing the draft, and hides it when edited", async () => {
  const scope = { workspaceId: "workspace", projectId: "project" };
  client.researchCapabilities.mockResolvedValue({ objective_review: true, objective_preview_available: true });
  client.interpretObjective.mockResolvedValue({
    intent: "Prove infinitude of primes", problem: "A mathematical proof, not a coding task",
    expected_outcomes: ["An explanation of infinitude"], deliverables: ["An elementary proof"],
    explicit_constraint_quotes: ["Do not write code."], inferred_constraints: [],
    assumptions: ["Classical arithmetic"], success_criteria: ["Cover every finite list"],
    declared_constraints: [], unspecified_information: [], clarifying_questions: [],
  });
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchScreen scope={scope} initialObjective="Build an argument that primes are infinite. Do not write code." />
  </QueryClientProvider>);
  const button = await screen.findByRole("button", { name: "Interpret objective" });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  expect(await screen.findByRole("heading", { name: "Objective interpretation" })).toBeVisible();
  expect(screen.getByText("Prove infinitude of primes")).toBeVisible();
  expect(client.interpretObjective).toHaveBeenCalledWith(scope, expect.objectContaining({
    objective: "Build an argument that primes are infinite. Do not write code.",
    requested_method: "auto", draft_code: false, require_experiment: false,
  }), expect.any(String));
  expect(client.createResearchPlan).not.toHaveBeenCalled();
  expect(screen.getByLabelText("Research method")).not.toBeVisible();
  fireEvent.click(screen.getByText(/Method and experiment settings/));
  expect(screen.getByRole("combobox", { name: "Research method" })).toHaveValue("auto");
  fireEvent.change(screen.getByLabelText("Research objective"), { target: { value: "Promote a new research objective." } });
  expect(screen.queryByRole("heading", { name: "Objective interpretation" })).not.toBeInTheDocument();
});

it("saves a Python-scoped pending objective without contacting an available metered planner", async () => {
  currentRole.value = "owner";
  const scope = { workspaceId: "workspace", projectId: "project" };
  const objective = "Compare two deterministic sorting routines on generated benchmark cases.";
  const pendingPlan = { id: "pending-python", objective, domain: "auto", state: "needs_input",
    objective_review_pending: true, python_evaluation_draft: true };
  const cache = new QueryClient();
  client.researchCapabilities.mockResolvedValue({
    objective_preview_available: true, local_objective_models: true, python_experiment_available: true,
  });
  client.createResearchPlan.mockResolvedValue(pendingPlan);
  render(<QueryClientProvider client={cache}>
    <ResearchScreen scope={scope} initialObjective={objective} />
  </QueryClientProvider>);

  fireEvent.click(await screen.findByText(/Method and experiment settings/));
  fireEvent.click(screen.getByLabelText("Request an independently evaluated Python experiment"));
  const save = await screen.findByRole("button", { name: "Save objective as pending" });
  expect(save).toBeEnabled();
  expect(screen.getByRole("button", { name: "Interpret objective" })).toBeEnabled();
  fireEvent.click(save);
  await waitFor(() => expect(cache.getQueryData(["research-plan", scope.workspaceId, scope.projectId, pendingPlan.id])).toEqual(pendingPlan));
  expect(client.createResearchPlan).toHaveBeenCalledExactlyOnceWith(scope, expect.objectContaining({
    objective, domain: "auto", python_evaluation_draft: true, experiment_required: true,
    generate_workspace: true, require_objective_completeness: true, snapshot_id: null,
    work_limits: { max_stages: 4, max_elapsed_seconds: 900 },
  }), expect.any(String));
  const request = client.createResearchPlan.mock.calls[0]?.[1];
  expect(request).toBeDefined();
  expect(request).not.toHaveProperty("interpretation_receipt");
  expect(request).not.toHaveProperty("objective_understanding");
  expect(request).not.toHaveProperty("budget_authorization");
  expect(client.interpretObjective).not.toHaveBeenCalled();
});

it.each([undefined, "pending-plan"])("authorizes one metered preview from the new or pending objective (%s)", async planId => {
  currentRole.value = "owner";
  const scope = { workspaceId: "workspace", projectId: "project" };
  const objective = "Explain why prime numbers are infinite without writing code.";
  client.researchCapabilities.mockResolvedValue({ objective_preview_available: true, local_objective_models: true });
  client.getResearchPlan.mockResolvedValue({
    id: planId, objective, domain: "auto", state: "needs_input", objective_review_pending: true,
  });
  client.interpretObjective.mockResolvedValue({
    intent: "Explain the infinitude of prime numbers.", problem: "Present an elementary explanation.",
    expected_outcomes: ["An explanation of infinitude"], deliverables: ["A short proof"],
    explicit_constraint_quotes: ["without writing code"], inferred_constraints: [], assumptions: [],
    success_criteria: ["Explain why every finite list is incomplete"], declared_constraints: [],
    unspecified_information: [], clarifying_questions: [], receipt: "a".repeat(64),
  });
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchScreen scope={scope} planId={planId} initialObjective={objective} />
  </QueryClientProvider>);

  const button = await screen.findByRole("button", { name: "Interpret objective" });
  await waitFor(() => expect(button).toBeEnabled());
  const dialog = document.querySelector<HTMLDialogElement>('dialog[aria-label="Authorize one metered interpretation"]')!;
  button.focus();
  dialog.showModal = vi.fn(() => { dialog.open = true; });
  dialog.close = vi.fn(() => {
    dialog.open = false;
    button.focus();
  });
  fireEvent.click(button);
  expect(screen.getByText(/No preview output token cap is set\./)).toBeInTheDocument();
  expect(client.interpretObjective).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Cancel"));
  expect(dialog.close).toHaveBeenCalledOnce();
  expect(button).toHaveFocus();
  expect(client.interpretObjective).not.toHaveBeenCalled();
  fireEvent.click(button);
  fireEvent.click(screen.getByText("Authorize and interpret"));
  expect(await screen.findByRole("heading", { name: "Objective interpretation" })).toBeVisible();
  expect(client.interpretObjective).toHaveBeenCalledExactlyOnceWith(
    scope, expect.objectContaining({ objective }), expect.any(String), true,
  );
  if (!planId) {
    expect(screen.queryByRole("button", { name: "Save objective as pending" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Review research plan" })).toBeEnabled();
  }
  expect(client.createResearchPlan).not.toHaveBeenCalled();
});

it("does not call the planner when no verified no-cost preview is configured", async () => {
  const scope = { workspaceId: "workspace", projectId: "project" };
  client.researchCapabilities.mockResolvedValue({ objective_review: true, objective_preview_available: false });
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchScreen scope={scope} initialObjective="Improve it." />
  </QueryClientProvider>);
  expect(await screen.findByText(/verified no-cost planner is not available/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Interpret objective" }));
  expect(client.interpretObjective).not.toHaveBeenCalled();
  expect(screen.getByRole("button", { name: "Save objective as pending" })).toBeEnabled();
});


it("saves a verified memory-architecture interpretation with no experiment defaults", async () => {
  currentRole.value = "owner";
  const scope = { workspaceId: "workspace", projectId: "project" };
  const objective = "Research how persistent agents can share memory efficiently without excess cost.";
  client.researchCapabilities.mockResolvedValue({ objective_preview_available: true });
  const interpretation = {
    intent: "Compare persistent shared-memory designs", problem: "Share useful state without compounding cost",
    expected_outcomes: ["Explain practical trade-offs"], deliverables: ["An architecture recommendation"],
    explicit_constraint_quotes: ["without excess cost"], inferred_constraints: [],
    assumptions: [], success_criteria: ["Compare cost and reliability"],
    needs: [
      { resource: "Architecture documentation", purpose: "Compare durability guarantees.", required: true },
      { resource: "Sample traffic", purpose: "Improve the cost estimate.", required: false },
    ],
    declared_constraints: [], unspecified_information: [], clarifying_questions: [],
  };
  let finish!: () => void;
  client.interpretObjective.mockImplementationOnce(() => new Promise(resolve => {
    finish = () => resolve({ ...interpretation, receipt: "a".repeat(64) });
  }));
  client.createResearchPlan.mockResolvedValue({ id: "memory-plan" });
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchScreen scope={scope} initialObjective={objective} />
  </QueryClientProvider>);
  const interpret = screen.getByRole("button", { name: "Interpret objective" });
  const save = screen.getByRole("button", { name: "Review research plan" });
  await waitFor(() => expect(interpret).toBeEnabled());
  expect(save).toBeDisabled();
  fireEvent.click(interpret);
  expect(await screen.findByText("Waiting for the planner")).toBeVisible();
  expect(window.dispatchEvent(new Event("beforeunload", { cancelable: true }))).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "View preview progress" }));
  expect(document.getElementById("objective-preview")).toHaveFocus();
  expect(screen.getByLabelText("Research objective")).toBeDisabled();
  expect(save).toBeDisabled();
  finish();
  expect(await screen.findByText(interpretation.intent)).toBeVisible();
  expect(screen.getByText("Compare durability guarantees.")).toBeVisible();
  expect(window.dispatchEvent(new Event("beforeunload", { cancelable: true }))).toBe(false);
  expect(screen.getByText("Improve the cost estimate.")).toBeVisible();
  expect(screen.getByText("Required for a supported answer")).toBeVisible();
  expect(client.interpretObjective).toHaveBeenCalledTimes(1);
  fireEvent.click(save);
  await waitFor(() => expect(client.createResearchPlan).toHaveBeenCalledWith(scope, expect.objectContaining({
    objective, domain: "auto", objective_understanding: { interpretation, clarification_answers: [] },
    interpretation_receipt: "a".repeat(64), python_evaluation_draft: undefined,
    experiment_required: undefined, generate_workspace: undefined,
  }), expect.any(String)));
  expect(client.createResearchPlan.mock.lastCall?.[1]).not.toHaveProperty("dataset_version_id");
  cleanup();
  expect(window.dispatchEvent(new Event("beforeunload", { cancelable: true }))).toBe(true);
});

it.each([600, 12000])("preserves pasted answers and respects the server limit of %i", async limit => {
  const scope = { workspaceId: "workspace", projectId: "project" };
  const question = "Which model should we evaluate?";
  client.researchCapabilities.mockResolvedValue({ objective_review: true, objective_preview_available: true, ...(limit === 600 ? {} : { clarification_answer_max_chars: limit }) });
  const first = {
    intent: "Improve an unspecified model", problem: "The model is unknown",
    expected_outcomes: ["A measurable improvement"], deliverables: ["A comparison"],
    explicit_constraint_quotes: [], inferred_constraints: [], assumptions: ["Report format is flexible"],
    declared_constraints: [], unspecified_information: ["Model identity"], success_criteria: ["Compare with a baseline"],
    clarifying_questions: [{ question, missing_information: "Model identity", why_required: "The target may change the comparison." }],
  };
  client.interpretObjective.mockResolvedValueOnce(first).mockResolvedValueOnce({
    ...first, intent: "Improve the linear baseline", unspecified_information: [], clarifying_questions: [], receipt: "b".repeat(64),
  });
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchScreen scope={scope} initialObjective="Improve my model." />
  </QueryClientProvider>);
  const interpret = await screen.findByRole("button", { name: "Interpret objective" });
  await waitFor(() => expect(interpret).toBeEnabled());
  fireEvent.click(interpret);
  const answer = await screen.findByLabelText(question);
  const update = screen.getByRole("button", { name: "Update interpretation" });
  expect(update).toBeDisabled();
  const longAnswer = "a".repeat(limit - 1) + "🌱";
  fireEvent.change(answer, { target: { value: longAnswer + "!" } });
  expect(answer).toHaveValue(longAnswer + "!");
  expect(answer).not.toHaveAttribute("maxlength");
  expect(screen.getByRole("alert")).toHaveTextContent("Your full text is still here");
  expect(update).toBeDisabled();
  fireEvent.change(answer, { target: { value: longAnswer } });
  expect(client.interpretObjective).toHaveBeenCalledTimes(1);
  fireEvent.click(update);
  expect(await screen.findByText("Improve the linear baseline")).toBeVisible();
  expect(screen.getByText(longAnswer)).toBeVisible();
  expect(screen.queryByLabelText(question)).not.toBeInTheDocument();
  expect(client.interpretObjective).toHaveBeenLastCalledWith(scope, expect.objectContaining({
    objective: "Improve my model.", clarification_answers: [{ question, answer: longAnswer }],
  }), expect.any(String));
  expect(screen.getByLabelText("Research objective")).toHaveValue("Improve my model.");
  expect(client.createResearchPlan).not.toHaveBeenCalled();
  client.createResearchPlan.mockResolvedValue({ id: "clarified-plan" });
  fireEvent.click(screen.getByRole("button", { name: "Review research plan" }));
  await waitFor(() => expect(client.createResearchPlan).toHaveBeenCalledWith(scope, expect.objectContaining({
    objective: "Improve my model.", interpretation_receipt: "b".repeat(64),
    objective_understanding: expect.objectContaining({ clarification_answers: [{ question, answer: longAnswer }] }),
  }), expect.any(String)));
});

it("rotates the idempotency key after a server preview error while preserving it on network timeout", async () => {
  const scope = { workspaceId: "workspace", projectId: "project" };
  client.researchCapabilities.mockResolvedValue({ objective_review: true, objective_preview_available: true });
  client.interpretObjective
    .mockRejectedValueOnce(networkProblem("The request timed out."))
    .mockRejectedValueOnce(new ApiError({
      type: "about:blank", title: "Preview unavailable", status: 503,
      detail: "The planner gateway could not complete the preview.", code: "OBJECTIVE_PREVIEW_UNAVAILABLE", request_id: "req-1",
    }))
    .mockResolvedValueOnce({
      intent: "Prove infinitude of primes", problem: "Elementary proof",
      expected_outcomes: ["Proof"], deliverables: ["Proof"],
      explicit_constraint_quotes: [], inferred_constraints: [],
      assumptions: [], success_criteria: ["Valid proof"],
      declared_constraints: [], unspecified_information: [], clarifying_questions: [],
    });
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchScreen scope={scope} initialObjective="Prove primes are infinite." />
  </QueryClientProvider>);

  const button = await screen.findByRole("button", { name: "Interpret objective" });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  await screen.findByText(/The request timed out\./);
  fireEvent.click(button);
  await screen.findByText(/OBJECTIVE_PREVIEW_UNAVAILABLE/);
  fireEvent.click(button);
  await screen.findByRole("heading", { name: "Objective interpretation" });

  const keys = client.interpretObjective.mock.calls.map(call => call[2]);
  expect(keys).toHaveLength(3);
  expect(keys[1]).toBe(keys[0]);
  expect(keys[2]).not.toBe(keys[1]);
});

it("does not suggest a charged preview when the admission check refused dispatch", async () => {
  currentRole.value = "owner";
  const scope = { workspaceId: "workspace", projectId: "project" };
  client.researchCapabilities.mockResolvedValue({ objective_preview_available: true, local_objective_models: true });
  client.interpretObjective.mockRejectedValueOnce(new ApiError({
    type: "about:blank", title: "Busy", status: 503, code: "OBJECTIVE_PREVIEW_PROJECT_BUSY",
    detail: "No model call was made by this request.", request_id: "blocked",
  }));
  render(<QueryClientProvider client={new QueryClient()}><ResearchScreen scope={scope} initialObjective="Compare insulation materials." /></QueryClientProvider>);
  const start = await screen.findByRole("button", { name: "Interpret objective" });
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  fireEvent.click(await screen.findByText("Authorize and interpret"));
  await screen.findByText(/No model call was made by this request/);
  expect(screen.queryByRole("button", { name: "Check previous result" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Interpret objective" }));
  await screen.findByText("Authorize and interpret");
  expect(client.interpretObjective).toHaveBeenCalledTimes(1);
});

it("checks an uncertain paid preview with its original key and only makes a fresh call after new consent", async () => {
  currentRole.value = "owner";
  const scope = { workspaceId: "workspace", projectId: "project" };
  client.researchCapabilities.mockResolvedValue({ objective_preview_available: true, local_objective_models: true });
  const error = new ApiError({ type: "about:blank", title: "Preview timed out", status: 0, detail: "No reply.", code: "OBJECTIVE_PREVIEW_TIMEOUT", request_id: "first" });
  client.interpretObjective.mockRejectedValueOnce(error).mockRejectedValueOnce(error).mockRejectedValueOnce(error);
  render(<QueryClientProvider client={new QueryClient()}><ResearchScreen scope={scope} initialObjective="Compare insulation materials." /></QueryClientProvider>);
  const start = await screen.findByRole("button", { name: "Interpret objective" });
  await waitFor(() => expect(start).toBeEnabled());
  fireEvent.click(start);
  fireEvent.click(await screen.findByText("Authorize and interpret"));
  fireEvent.click(await screen.findByRole("button", { name: "Check previous result" }));
  await waitFor(() => expect(client.interpretObjective).toHaveBeenCalledTimes(2));
  const [first, check] = client.interpretObjective.mock.calls;
  if (!first || !check) throw new Error("Expected one dispatch and one replay");
  expect(check).toEqual([...first, undefined, true]);
  fireEvent.click(await screen.findByRole("button", { name: "Request a new paid interpretation" }));
  expect(client.interpretObjective).toHaveBeenCalledTimes(2);
  fireEvent.click(await screen.findByText("Authorize and interpret"));
  await waitFor(() => expect(client.interpretObjective).toHaveBeenCalledTimes(3));
  expect(client.interpretObjective.mock.calls[2]?.[2]).toEqual(expect.any(String));
  expect(client.interpretObjective.mock.calls[2]?.[2]).not.toBe(first[2]);
});

it("keeps a truncated draft, offers pending save and asks again before another metered preview", async () => {
  currentRole.value = "owner";
  const scope = { workspaceId: "workspace", projectId: "project" };
  client.researchCapabilities.mockResolvedValue({
    objective_preview_available: true, local_objective_models: true, objective_preview_max_output_tokens: 3500,
    objective_preview_accepts_token_cap: true,
  });
  client.interpretObjective.mockRejectedValueOnce(new ApiError({
    type: "about:blank", title: "Preview unavailable", status: 503, detail: "Response cut short.",
    code: "OBJECTIVE_PREVIEW_OUTPUT_TRUNCATED", request_id: "req-preview",
  }));
  const objective = "Forecast monthly demand.";
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchScreen scope={scope} initialObjective={objective} />
  </QueryClientProvider>);
  const interpret = await screen.findByRole("button", { name: "Interpret objective" });
  await waitFor(() => expect(interpret).toBeEnabled());
  fireEvent.click(interpret);
  fireEvent.click(await screen.findByText("Authorize and interpret"));
  await screen.findByText(/before dataset preparation.*3,500-token/);
  expect(screen.getByDisplayValue(objective)).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: /Go to “Save objective/ }));
  expect(screen.getByRole("button", { name: "Save objective as pending" })).toHaveFocus();
  expect(client.createResearchPlan).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Retry interpretation" }));
  await screen.findByText("Authorize and interpret");
  const tokens = await screen.findByLabelText(/Preview output tokens/);
  fireEvent.change(tokens, { target: { value: "3501" } });
  expect(screen.getByText("Authorize and interpret")).toBeDisabled();
  fireEvent.change(tokens, { target: { value: "3000" } });
  expect(client.interpretObjective).toHaveBeenCalledExactlyOnceWith(
    scope, expect.objectContaining({ objective }), expect.any(String), true, 3500,
  );
  fireEvent.click(screen.getByText("Authorize and interpret"));
  await waitFor(() => expect(client.interpretObjective).toHaveBeenLastCalledWith(scope, expect.anything(), expect.any(String), true, 3000));
});

it("displays the configured effective interpretation token allowance in the consent dialog", async () => {
  currentRole.value = "owner";
  const scope = { workspaceId: "workspace", projectId: "project" };
  client.researchCapabilities.mockResolvedValue({
    objective_preview_available: true, local_objective_models: true, objective_preview_max_output_tokens: 3072,
  });
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchScreen scope={scope} initialObjective="Prove primes are infinite." />
  </QueryClientProvider>);

  const button = await screen.findByRole("button", { name: "Interpret objective" });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  expect(screen.getByText(/capped at 3,072 output tokens/)).toBeInTheDocument();
});

it("shows a superseded pending record as history, not an actionable objective", async () => {
  const scope = { workspaceId: "workspace", projectId: "project" };
  client.getResearchPlan.mockResolvedValueOnce({
    id: "prior", revision: 1, objective: "Compare approaches.", domain: "auto",
    objective_review_pending: true, superseded_by_id: "revised",
  });
  client.researchCapabilities.mockResolvedValue({ objective_preview_available: true });
  render(<QueryClientProvider client={new QueryClient()}><ResearchScreen scope={scope} planId="prior" /></QueryClientProvider>);

  expect(await screen.findByRole("heading", { name: "Superseded objective draft" })).toBeVisible();
  expect(screen.getByText("Compare approaches.")).toBeVisible();
  expect(screen.getByRole("link", { name: "Open revised plan" })).toHaveAttribute("href", "/w/workspace/p/project/research/revised");
  expect(screen.queryByRole("list", { name: "Research setup" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Interpret objective" })).not.toBeInTheDocument();
  expect(client.interpretObjective).not.toHaveBeenCalled();
});

it("reopens exact saved versions and previews the revision without granting execution", async () => {
  const scope = { workspaceId: "workspace", projectId: "project" };
  const plan = {
    id: "pending", revision: 3, objective: "Compare approaches.", domain: "auto", objective_review_pending: true,
    source_version_ids: ["doc-a", "doc-b"], repo_context_id: "repo-version", python_evaluation_draft: true,
    development_dataset: { name: "Observations", version_id: "dataset-v2", verified_source: "Published collection", manifest_sha256: "d".repeat(64) },
  };
  client.getResearchPlan.mockResolvedValueOnce(plan);
  client.researchCapabilities.mockResolvedValue({ objective_preview_available: true });
  client.interpretObjective.mockResolvedValueOnce({
    intent: "Compare approaches.", problem: "Compare alternatives.", expected_outcomes: [], deliverables: [],
    explicit_constraint_quotes: [], inferred_constraints: [], assumptions: [], success_criteria: [],
    declared_constraints: [], unspecified_information: [], clarifying_questions: [], receipt: "a".repeat(64),
  });
  client.reviseResearchPlan.mockResolvedValueOnce({ id: "next" });
  render(<QueryClientProvider client={new QueryClient()}>
    <ResearchScreen scope={scope} planId={plan.id} />
  </QueryClientProvider>);
  expect(await screen.findByText("Verified source: Published collection")).toBeVisible();
  fireEvent.click(screen.getByText("Saved inputs for revision 3"));
  for (const id of ["doc-a", "doc-b", "repo-version", "dataset-v2", "d".repeat(64)]) expect(screen.getByText(id)).toBeVisible();
  const button = screen.getByRole("button", { name: "Interpret objective" });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  fireEvent.click(await screen.findByRole("button", { name: "Save interpretation" }));
  expect(client.interpretObjective.mock.lastCall?.[1]).toMatchObject({
    source_version_ids: plan.source_version_ids, repo_context_id: plan.repo_context_id, dataset_version_id: "dataset-v2",
  });
  await waitFor(() => expect(client.reviseResearchPlan).toHaveBeenCalledExactlyOnceWith(
    scope, plan, plan.objective, expect.any(String), undefined, false, expect.objectContaining({ interpretation_receipt: "a".repeat(64) }),
  ));
  expect(client.createResearchPlan).not.toHaveBeenCalled();
});

it.each(["owner", "developer", "viewer", "superseded"] as const)("allows only an active owner to explicitly remove pending Python scope (%s)", async state => {
  currentRole.value = state === "superseded" ? "owner" : state;
  const scope = { workspaceId: "workspace", projectId: "project" };
  const objective = "Compare candidate forecasts in Python.";
  const original = {
    id: "pending-python", objective, domain: "greenfield_engineering", objective_review_pending: true,
    python_evaluation_draft: true, experiment_required: true, generate_workspace: true,
    constraints: ["Retain citations."], source_version_ids: ["source-one"],
    ...(state === "superseded" ? { superseded_by_id: "revised" } : {}),
  };
  client.getResearchPlan.mockResolvedValue(original);
  client.researchCapabilities.mockResolvedValue({ objective_preview_available: true, local_objective_models: true });
  client.reviseResearchPlan.mockResolvedValue({ ...original, id: "revised", python_evaluation_draft: false });
  render(<QueryClientProvider client={new QueryClient()}><ResearchScreen scope={scope} planId={original.id} /></QueryClientProvider>);
  await screen.findByRole("heading", { name: state === "superseded" ? "Superseded objective draft" : "Objective interpretation pending" });
  const remove = screen.queryByRole("button", { name: "Remove Python experiment scope" });
  if (state === "owner") {
    expect(remove).toBeVisible();
    fireEvent.change(screen.getByLabelText("Research objective"), { target: { value: "Review the forecast designs without running experiments." } });
    const dialog = document.querySelector<HTMLDialogElement>('dialog[aria-label="Remove Python experiment scope?"]')!;
    dialog.showModal = () => { dialog.open = true; };
    dialog.close = () => { dialog.open = false; };
    fireEvent.click(remove!);
    expect(client.reviseResearchPlan).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(client.reviseResearchPlan).not.toHaveBeenCalled();
    fireEvent.click(remove!);
    fireEvent.click(screen.getByRole("button", { name: "Save as investigation only" }));
    await waitFor(() => expect(client.reviseResearchPlan).toHaveBeenCalledExactlyOnceWith(
      scope, original, "Review the forecast designs without running experiments.", expect.any(String), undefined, false,
      { clear_python_evaluation: true },
    ));
  } else {
    expect(remove).not.toBeInTheDocument();
    expect(client.reviseResearchPlan).not.toHaveBeenCalled();
  }
  expect(client.interpretObjective).not.toHaveBeenCalled();
  expect(client.createResearchPlan).not.toHaveBeenCalled();
});

it("clears the displayed preview after a rejected Python scope reset without dispatching again", async () => {
  currentRole.value = "owner";
  const scope = { workspaceId: "workspace", projectId: "project" };
  client.getResearchPlan.mockResolvedValue({ id: "pending-python", objective: "Compare forecasts in Python.",
    domain: "greenfield_engineering", objective_review_pending: true, python_evaluation_draft: true, experiment_required: true });
  client.researchCapabilities.mockResolvedValue({ objective_preview_available: true });
  client.interpretObjective.mockResolvedValue({
    intent: " prior forecast".trim(), problem: "Compare models.", expected_outcomes: [], deliverables: [],
    explicit_constraint_quotes: [], inferred_constraints: [], assumptions: [], success_criteria: [],
    declared_constraints: [], unspecified_information: [], clarifying_questions: [], receipt: "a".repeat(64),
  });
  client.reviseResearchPlan.mockRejectedValueOnce(new ApiError({
    type: "about:blank", status: 422, title: "Plan revision rejected", detail: "Refresh the draft before trying again.",
    code: "VALIDATION_FAILED", request_id: "test",
  }));
  render(<QueryClientProvider client={new QueryClient()}><ResearchScreen scope={scope} planId="pending-python" /></QueryClientProvider>);
  const interpret = await screen.findByRole("button", { name: "Interpret objective" });
  await waitFor(() => expect(interpret).toBeEnabled());
  fireEvent.click(interpret);
  expect(await screen.findByText("prior forecast")).toBeVisible();
  const dialog = document.querySelector<HTMLDialogElement>('dialog[aria-label="Remove Python experiment scope?"]')!;
  dialog.showModal = () => { dialog.open = true; };
  dialog.close = () => { dialog.open = false; };
  const remove = screen.getByRole("button", { name: "Remove Python experiment scope" });
  fireEvent.click(remove);
  fireEvent.click(screen.getByRole("button", { name: "Save as investigation only" }));
  expect(await screen.findByText("Refresh the draft before trying again.")).toBeVisible();
  expect(screen.queryByText("prior forecast")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Save pending revision" })).toBeDisabled();
  expect(remove).toBeEnabled();
  expect(client.interpretObjective).toHaveBeenCalledTimes(1);
  expect(client.reviseResearchPlan).toHaveBeenCalledTimes(1);
});

it("shows the isolated synthetic pending objective to a viewer without offering any write or review action", async () => {
  currentRole.value = "viewer";
  const scope = { workspaceId: "workspace", projectId: "project" };
  const plan = Object.freeze({
    id: "synthetic-draft", revision: 1, domain: "auto", state: "needs_input",
    objective: "Compare two ways to organize a synthetic research notebook.",
    objective_review_pending: true, plan_sha256: "a".repeat(64),
  });
  const cache = new QueryClient();
  client.getResearchPlan.mockResolvedValue(plan);
  client.researchCapabilities.mockResolvedValue({ objective_preview_available: true, local_objective_models: true });
  render(<QueryClientProvider client={cache}><ResearchScreen scope={scope} planId={plan.id} /></QueryClientProvider>);
  expect(await screen.findByRole("heading", { name: "Objective interpretation pending" })).toBeVisible();
  expect(screen.getByText(plan.objective)).toBeVisible();
  expect(screen.getByText(/An editor with access to the active project can interpret this draft/)).toBeVisible();
  expect(screen.queryByRole("textbox", { name: "Research objective" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Interpret objective|Save|Prepare evaluation|Request review|Approve|Start/i })).not.toBeInTheDocument();
  expect(client.getResearchPlan).toHaveBeenCalledWith(scope, plan.id, expect.any(AbortSignal));
  expect(cache.getQueryData(["research-plan", scope.workspaceId, scope.projectId, plan.id])).toBe(plan);
  expect(client.createResearchPlan).not.toHaveBeenCalled();
  expect(client.reviseResearchPlan).not.toHaveBeenCalled();
  expect(client.interpretObjective).not.toHaveBeenCalled();
});
