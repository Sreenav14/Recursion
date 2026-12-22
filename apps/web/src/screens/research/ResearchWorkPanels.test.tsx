import { AgentBrief } from "./AgentBrief";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import type { ResearchLane, ResearchRun } from "../../lib/research";
import { ExperimentActivitySummary, ResearchAgentActivity, ResearchOutputs, ResearchSynthesis } from "./ResearchWorkPanels";
import { ObjectiveOverview } from "./ObjectiveRunViews";

const alpha = "a".repeat(64);
const beta = "b".repeat(64);
const gamma = "c".repeat(64);
const lane = (status: ResearchLane["status"]): ResearchLane => ({ status, attempt: 1, evidence: null, error: null });
const run: ResearchRun = {
  plan_id: "plan", plan_sha256: alpha, control_state: "running", control_revision: 0,
  investigation: lane("succeeded"), experiment: lane("succeeded"),
};
const path = "/w/w/p/p/research/plan";

afterEach(cleanup);

it("shows the answer with its limitations and labels criterion verdicts as model self-checks", () => {
  const { rerender } = render(<ResearchSynthesis study={null} />);
  expect(screen.queryByRole("region", { name: "Research answer" })).toBeNull();
  rerender(<ResearchSynthesis study={{ synthesis: {
    answer: "Use an event log with periodic checkpoints.",
    reasoning: ["Replay restores the committed state."],
    limitations: ["Writing more events adds storage overhead."],
    criterion_verdicts: [{ criterion_index: 0, criterion: "Explain recovery", verdict: "met", reason: "Replay is described." }],
    assessment: "model_self_check",
  } }} />);
  const answer = within(screen.getByRole("region", { name: "Research answer" }));
  expect(answer.getByText("Use an event log with periodic checkpoints.")).toBeVisible();
  expect(answer.getByText("Writing more events adds storage overhead.")).toBeVisible();
  const disclosure = answer.getByText("Success criteria · Model self-check").closest("details")!;
  expect(disclosure).not.toHaveAttribute("open");
  expect(within(disclosure).getByText("Met · Explain recovery")).toBeInTheDocument();
});

it("keeps historical planning issues distinct from the completed investigation", () => {
  const recorded = { ...run, model_steps: [{ id: "plan", status: "rejected", tokens: 12 }] };
  const study = { review_kind: "live_objective_study", proposal: { title: "Review" },
    specialists: [{ id: "p1", role: "Analyst", status: "investigated", assigned_resources: ["Observation record"] }] };
  const { rerender } = render(<ResearchAgentActivity path={path} study={study} run={recorded} />);
  expect(screen.getByText("Investigation findings recorded")).toBeVisible();
  expect(screen.getByText("Planning record")).toBeVisible();
  expect(screen.queryByText("The investigation needs attention.")).toBeNull();
  expect(screen.getByText(/Research focus · 1 input/)).toBeVisible();
  rerender(<ResearchAgentActivity path={path} study={study} run={{ ...recorded, investigation: lane("failed") }} />);
  expect(screen.getByText("The investigation needs attention.")).toBeVisible();
  expect(screen.queryByText("Planning record")).toBeNull();
});

it("counts proposed approaches, fixture attempts and scored versions independently", () => {
  const study = { specialists: [{ id: "s1", approaches: [{ title: "Shared notebook" }, { title: "Event log" }] }] };
  const outcome = { cases: 3, baseline_correct: 2, candidate_correct: 2,
    baseline_receipt_sha256: beta, candidate_receipt_sha256: gamma };
  const { rerender } = render(<ExperimentActivitySummary study={study} run={run} />);
  const entry = (label: string) => within(screen.getByText(label).closest("div")!);
  expect(entry("Proposed approaches").getByText("2")).toBeVisible();
  expect(entry("Sandbox fixture attempts").getByText("0")).toBeVisible();
  expect(entry("Independently scored candidate versions").getByText("0")).toBeVisible();

  rerender(<ExperimentActivitySummary study={study} run={{ ...run,
    sandbox_attempts: [{ id: "pending", status: "queued", created_at: "", updated_at: "", error_code: null, receipt: null }],
    restricted_execution: { status: "completed", workspace_version_sha256: alpha, result: outcome },
    experiment_history: { iterations: [
      { iteration: 1, candidate_version_sha256: alpha, status: "completed", result: outcome },
      { iteration: 2, candidate_version_sha256: beta, status: "completed", result: null },
    ] },
  }} />);
  expect(entry("Sandbox fixture attempts").getByText("1")).toBeVisible();
  expect(entry("Sandbox fixture attempts").getByText(/0 with an execution receipt\. Fixture checks are separate/)).toBeVisible();
  expect(entry("Independently scored candidate versions").getByText("1")).toBeVisible();
});

it("keeps supplied evaluator cases separate from missing or undelivered passages", () => {
  const study = {
    resource_matches: [{ status: "evaluator_input", required: true, resource: "Decision cases", reviewed_by: [] }],
    hypotheses: [{ hypothesis: "Try a different rule." }],
  };
  render(<>
    <AgentBrief study={study} run={run} path={path} />
    <ResearchOutputs study={study} run={run} path={path} />
    <ObjectiveOverview study={study} run={run} />
  </>);
  expect(screen.getByText(/Required · Supplied cases available only to the evaluator/)).toBeVisible();
  expect(screen.getByRole("link", { name: /reserved for the evaluator/ })).toHaveAttribute("href", path + "?view=experiments");
  expect(screen.queryByRole("region", { name: "Evidence to review" })).toBeNull();
  expect(screen.queryByText(/No matching passage|required resource missing|Find a source|Add a reference/)).toBeNull();
});

it("still flags an ordinary missing resource alongside evaluator-only cases", () => {
  const study = { resource_matches: [
    { status: "evaluator_input", required: true, resource: "Decision cases", source_ids: [] },
    { status: "no_match", required: true, resource: "Field data", source_ids: [] },
  ] };
  render(<><AgentBrief study={study} run={run} path={path} /><ResearchOutputs study={study} run={run} path={path} /></>);
  expect(screen.getByText(/1 required resource missing/)).toBeVisible();
  expect(screen.getByText(/Find a source for “Field data”/)).toBeVisible();
  const review = within(screen.getByRole("region", { name: "Evidence to review" }));
  expect(review.getByText("Field data")).toBeVisible();
  expect(review.queryByText("Decision cases")).toBeNull();
});

it("directs an unresolved assignment to its exact record and keeps its brief expandable", () => {
  const study = { specialist_failures: [{ id: "a/b", role: "Data review", status: "rejected", question: "Which samples are missing?" }] };
  render(<ResearchAgentActivity study={study} path={path} run={run} />);
  const summary = within(screen.getByRole("region", { name: "Agent activity summary" }));
  expect(summary.getByRole("link", { name: "Inspect assignment" })).toHaveAttribute("href", path + "?view=agents&record=a%2Fb");
  expect(summary.queryByText("Which samples are missing?")).toBeNull();
  fireEvent.click(summary.getByRole("button", { name: "Assignment question" }));
  expect(summary.getByText("Which samples are missing?")).toBeVisible();
});

it("reveals attributed hypotheses on demand and links to findings without implying a score", () => {
  const study = {
    specialists: [{ id: "team", role: "Latency analysis" }],
    shared_memory: { entries: [{ id: "a", specialist_id: "team", hypothesis: "Prefetching could help." }] },
  };
  render(<ResearchOutputs study={study} path={path} reportAvailable />);
  expect(screen.getByRole("link", { name: "Open findings" })).toHaveAttribute("href", path + "?view=findings");
  expect(screen.queryByRole("link", { name: "View independent evaluation" })).toBeNull();
  expect(screen.getByText("Prefetching could help.")).not.toBeVisible();
  fireEvent.click(screen.getByText("Read specialist hypotheses"));
  expect(screen.getByText("Latency analysis")).toBeVisible();
  expect(screen.getByText("Prefetching could help.")).toBeVisible();
});

it("attributes unresolved shared findings without treating handoffs as confirmation", () => {
  const entries = [
    { id: "a", specialist_id: "s1", title: "First test", hypothesis: "Caching reduces latency." },
    { id: "b", specialist_id: "s2", title: "Second test", hypothesis: "Caching increases latency." },
  ];
  const { rerender } = render(<ResearchOutputs study={{
    specialists: [{ id: "s1", role: "Performance" }],
    shared_memory: {
      entries,
      handoffs: [{ specialist_id: "s2", entry_ids: ["a"] }, { specialist_id: "s2", entry_ids: ["a"] },
        { specialist_id: "s3", entry_ids: ["unknown"] }],
      conflicts: [
        { kind: "opposing_statements", status: "unresolved", entry_ids: ["a", "b", "b", "missing"] },
        { kind: "source_changed", status: "resolved", entry_ids: ["a"] },
      ],
    },
  }} />);
  const shared = within(screen.getByRole("region", { name: "Shared findings" }));
  expect(shared.getByText("2 hypotheses recorded · Shared with 1 specialist")).toBeVisible();
  expect(shared.getByText("Unresolved disagreement")).toBeVisible();
  expect(shared.getByText("Performance (s1) · First test")).toBeVisible();
  expect(shared.getByText("s2 · Second test")).toBeVisible();
  for (const entry of entries) expect(shared.getByText(entry.hypothesis)).toBeVisible();
  expect(shared.getByText(/Verify the source evidence/)).toBeVisible();
  expect(shared.queryByText(/Source change|confirmed|missing/)).toBeNull();
  rerender(<ResearchOutputs study={{ shared_memory: { entries, conflicts: [
    { kind: "source_changed", status: "unresolved", entry_ids: ["a"] },
  ] } }} />);
  expect(shared.getByText("Source change to verify")).toBeVisible();
  expect(shared.queryByText("Unresolved disagreement")).toBeNull();
  expect(shared.queryByText("Caching increases latency.")).toBeNull();
  rerender(<ResearchOutputs study={null} />);
  expect(screen.queryByRole("region", { name: "Shared findings" })).toBeNull();
});

it("identifies only required evidence gaps and links back to this plan's sources", () => {
  const { rerender } = render(<ResearchOutputs path={path} study={{
    collected_project_sources: [{ id: "local" }],
    specialists: [{ evidence: [{ id: "specialist" }] }],
    resource_matches: [
      { required: true, resource: "Missing sample", source_ids: ["unknown"] },
      { required: true, resource: "Missing sample", source_ids: [] },
      { required: true, resource: "Unsent sample", source_ids: ["local"], reviewed_by: [] },
      { required: true, resource: "Covered sample", source_ids: ["specialist"] },
      { required: false, resource: "Optional control", source_ids: [] },
    ],
    citation_audit: [{ claims: [
      { evidence_id: "local", quote_matched: true },
      { evidence_id: "local", quote_matched: false },
      { evidence_id: "unknown", quote_matched: true },
    ] }],
  }} />);
  const review = within(screen.getByRole("region", { name: "Evidence to review" }));
  expect(review.getByText(/Unsent sample.*no completed assignment/)).toBeVisible();
  expect(review.getByText("Missing sample")).toBeVisible();
  expect(review.queryByText(/Covered sample|Optional control/)).toBeNull();
  expect(review.getByText(/Review 2 of 3 quotations/)).toBeVisible();
  expect(review.getByRole("link")).toHaveAttribute("href", path + "?view=resources");
  rerender(<ResearchOutputs path={path} study={{
    collected_public_sources: [{ id: "published" }],
    resource_matches: [{ required: true, resource: "New sample", source_ids: ["published"] }],
    citation_audit: [{ claims: [{ evidence_id: "published", quote_matched: true }] }],
  }} />);
  expect(screen.queryByRole("region", { name: "Evidence to review" })).toBeNull();
});

it("counts recorded specialists once and distinguishes investigation from measurements", () => {
  const assignment = (id: string, status: string) => ({
    id, role: id, status, question: "A bounded question", profile: "research", iteration: 0, creation_reason: "Assigned",
  });
  render(<ResearchAgentActivity study={{
    review_kind: "live_objective_study", proposal: { interpretation: "Accepted" },
    specialists: [assignment("Methods", "investigated")],
    specialist_failures: [assignment("Review", "skipped")],
  }} run={{ ...run, agent_activity: [assignment("Methods", "dispatching"), assignment("Review", "rejected")] }}
  recordId="Methods" path={path} />);
  const summary = screen.getByRole("region", { name: "Agent activity summary" });
  expect(within(summary).getByText("1 of 2 returned findings")).toBeVisible();
  expect(within(summary).getByText("1 without an accepted result")).toBeVisible();
  expect(within(summary).getByText("Investigation findings recorded")).toBeVisible();
  expect(screen.getByRole("heading", { name: "Methods" })).toBeVisible();
});

it("keeps an investigation deliverable free of invented code and evaluation requirements", () => {
  render(<ResearchOutputs study={null} run={run} path={path} researchOnly reportAvailable />);
  const output = within(screen.getByRole("region", { name: "Output evidence summary" }));
  expect(output.getByText("Investigation report ready")).toBeVisible();
  expect(output.queryByText("No workspace retained")).toBeNull();
  expect(output.queryByText("Not independently measured")).toBeNull();
  expect(output.getByRole("link", { name: "Open findings" })).toHaveAttribute("href", path + "?view=findings");
});

it("never calls generated code or a completed status alone independently measured", () => {
  render(<ResearchOutputs study={{
    experimental_workspaces: [{ version_sha256: alpha, title: "Candidate model", files: [] }],
  }} run={{ ...run, restricted_execution: { status: "completed", workspace_version_sha256: alpha } }}
  path={path} reportAvailable />);
  const summary = screen.getByRole("region", { name: "Output evidence summary" });
  expect(within(summary).getByText("1 workspace version")).toBeVisible();
  expect(within(summary).getByText("Not independently measured")).toBeVisible();
  expect(within(summary).getByText("Investigation report ready")).toBeVisible();
  expect(within(summary).queryByRole("link", { name: "View independent evaluation" })).toBeNull();
});

it("counts only receipts bound to distinct exact versions and links to the existing experiments view", () => {
  const outcome = {
    cases: 5, baseline_correct: 5, candidate_correct: 2,
    baseline_receipt_sha256: beta, candidate_receipt_sha256: gamma,
  };
  render(<ResearchOutputs study={null} run={{ ...run,
    restricted_execution: { status: "completed", workspace_version_sha256: alpha, result: outcome },
    experiment_history: { iterations: [
      { iteration: 1, status: "completed", candidate_version_sha256: alpha, result: outcome },
      { iteration: 2, status: "scoring", candidate_version_sha256: beta, result: outcome },
      { iteration: 3, status: "completed", candidate_version_sha256: gamma,
        result: { ...outcome, candidate_receipt_sha256: beta } },
    ] },
  }} path={path}  reportAvailable/>);
  const summary = screen.getByRole("region", { name: "Output evidence summary" });
  expect(within(summary).getByText("1 independently measured")).toBeVisible();
  expect(within(summary).getByText("Research report includes verified scores")).toBeVisible();
  expect(within(summary).getByText("1 scored candidate version included.")).toBeVisible();
  expect(within(summary).getByRole("link", { name: "View independent evaluation" })).toHaveAttribute("href", `${path}?view=experiments`);
});

it("does not call a paused latest round actively scoring even if history arrives out of order", () => {
  render(<ResearchOutputs study={null} run={{ ...run, control_state: "paused",
    experiment_history: { iterations: [
      { iteration: 2, status: "scoring", candidate_version_sha256: beta },
      { iteration: 1, status: "failed", candidate_version_sha256: alpha },
    ] },
  }} path={path} />);
  const summary = screen.getByRole("region", { name: "Output evidence summary" });
  expect(within(summary).getByText("Run paused")).toBeVisible();
  expect(within(summary).getByText("Run paused. The latest round has no verified score.")).toBeVisible();
  expect(within(summary).queryByText("Scoring in progress")).toBeNull();
});

it("pairs recorded contributions with exact specialist links and does not invent timestamps", () => {
  const first = "specialist one";
  const second = "specialist/two";
  render(<ResearchAgentActivity path={path} recordId={second} study={{
    specialists: [
      { id: first, role: "Analysis", status: "investigated", question: "Compare features",
        evidence: [{ id: "pinned" }, { id: "pinned" }, { name: "Unpinned" }] },
      { id: second, role: "Analysis", status: "running", question: "Verify results" },
    ],
    experimental_workspaces: [
      { specialist_id: first, title: "Candidate", version_sha256: alpha },
      { specialist_id: first, title: "Duplicate", version_sha256: alpha },
      { specialist_id: second, title: "Unverified version", version_sha256: "not-a-hash" },
    ],
  }} run={{ ...run, control_state: "paused" }} />);
  const contributionList = within(screen.getByRole("region", { name: "Recorded specialist contributions" }));
  const [returned, open] = contributionList.getAllByRole("listitem");
  if (!returned || !open) throw new Error("Expected two recorded contributions");
  expect(within(returned).getByRole("link", { name: "Analysis · specialist one" })).toHaveAttribute("href", path + "?view=agents&record=specialist+one");
  expect(within(returned).getByText("1 evidence reference")).toBeVisible();
  expect(within(returned).getByText("1 retained version")).toBeVisible();
  expect(within(open).getByRole("link", { name: "Analysis · specialist/two" })).toHaveAttribute("href", path + "?view=agents&record=specialist%2Ftwo");
  expect(within(open).getByText("Last recorded: assignment open")).toBeVisible();
  expect(within(open).queryByText(/retained version|evidence reference/)).not.toBeInTheDocument();
  expect(contributionList.queryByText(/published at/i)).not.toBeInTheDocument();
});

it("links retained source by exact digest and marks only its matching verified version", () => {
  const outcome = { cases: 4, baseline_correct: 3, candidate_correct: 4,
    baseline_receipt_sha256: beta, candidate_receipt_sha256: gamma };
  render(<ResearchOutputs path={path} study={{ experimental_workspaces: [
    { version_sha256: alpha, title: "Candidate", files: [] },
    { version_sha256: beta, title: "Candidate", files: [] },
    { version_sha256: "invalid", title: "Unknown source", files: [] },
  ] }} run={{ ...run, experiment_history: { iterations: [
    { iteration: 1, candidate_version_sha256: alpha, status: "completed", result: outcome },
    { iteration: 2, candidate_version_sha256: gamma, status: "completed", result: outcome },
  ] } }} />);
  const retained = within(screen.getByRole("region", { name: "Retained workspace versions" }));
  const [measured, unmeasured] = retained.getAllByRole("listitem");
  if (!measured || !unmeasured) throw new Error("Expected two retained versions");
  expect(within(measured).getByRole("link", { name: "Candidate · version " + alpha.slice(0, 12) })).toHaveAttribute("href", path + "?view=code&record=" + alpha);
  expect(within(measured).getByText("Independent score recorded")).toBeVisible();
  expect(within(unmeasured).getByText("No verified score for this version")).toBeVisible();
  expect(retained.queryByText("Unknown source")).not.toBeInTheDocument();
  expect(retained.queryByRole("link", { name: "Candidate · version " + gamma.slice(0, 12) })).not.toBeInTheDocument();
});

it("links to actual team members and distinguishes offline history", () => {
  const { rerender } = render(<AgentBrief run={run} study={null} path={path} />);
  expect(screen.getByText(/No specialists ran/)).toBeVisible();
  expect(screen.queryByText("View assignments →")).toBeNull();
  rerender(<AgentBrief run={run} path={path} study={{
    specialists: [{ id: "reviewer", role: "Coverage reviewer", status: "investigated" }],
    shared_memory: { conflicts: [{ status: "unresolved" }] },
  }} />);
  expect(screen.getByRole("link", { name: /Coverage reviewer/ })).toHaveAttribute("href", path + "?view=agents&record=reviewer");
  expect(screen.getByRole("link", { name: /Review disagreements/ })).toHaveAttribute("href", path + "?view=code");
});

it("distinguishes linked development data from evaluator-only cases", () => {
  const study = { resource_matches: [{ status: "evaluator_input", required: true,
    resource: "Measurements", dataset_version_id: "immutable-v2", verified_source: "Field records" }] };
  render(<>
    <AgentBrief study={study} run={run} path={path} />
    <ObjectiveOverview study={study} run={run} />
  </>);
  expect(screen.getByText(/Development dataset Field records .* version immutable-v2/)).toBeVisible();
  expect(screen.queryByText(/reserved for the evaluator|only to the evaluator/)).toBeNull();
});

it.each([
  ["budget_denied", "aggregate_calls", "Model response recovery was blocked before dispatch. The run had no approved model calls remaining."],
  ["budget_denied", "specialist_tokens", "Model response recovery was blocked before dispatch. The specialist’s approved token budget was insufficient."],
  ["budget_denied", "spend", "Model response recovery was blocked before dispatch. The approved spending budget was insufficient."],
  ["budget_denied", "route_context", "Model response recovery was blocked before dispatch. The request exceeded the model route’s context allowance."],
  ["budget_denied", "unknown_gate", "Model response recovery was blocked before dispatch. The approved model budget did not permit recovery."],
  ["attempted", undefined, "Recovery was attempted for an interrupted assignment; model dispatch is not confirmed."],
  ["succeeded", undefined, "A shorter model response recovered an interrupted assignment."],
])("displays recorded recovery status %s (%s) without overclaiming dispatch", (status, budget_gate, message) => {
  render(<ObjectiveOverview run={run} study={{ response_retries: [{ operation_id: "retry", status, budget_gate }] }} />);
  expect(screen.getByText(message)).toBeVisible();
  expect(screen.queryByText(/a shorter response was requested/i)).toBeNull();
  expect(screen.queryByText("unknown_gate")).toBeNull();
});
