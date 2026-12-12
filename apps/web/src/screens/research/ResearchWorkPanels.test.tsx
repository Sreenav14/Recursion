import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import type { ResearchLane, ResearchRun } from "../../lib/research";
import { ResearchAgentActivity, ResearchOutputs } from "./ResearchWorkPanels";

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

it("identifies only required evidence gaps and links back to this plan's sources", () => {
  const { rerender } = render(<ResearchOutputs path={path} study={{
    collected_project_sources: [{ id: "local" }],
    specialists: [{ evidence: [{ id: "specialist" }] }],
    resource_matches: [
      { required: true, resource: "Missing sample", source_ids: ["unknown"] },
      { required: true, resource: "Missing sample", source_ids: [] },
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
  }} path={path} />);
  const summary = screen.getByRole("region", { name: "Output evidence summary" });
  expect(within(summary).getByText("1 independently measured")).toBeVisible();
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
