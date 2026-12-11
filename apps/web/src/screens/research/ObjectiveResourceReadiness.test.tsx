import { render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { ResearchPlan } from "../../lib/research";
import { ObjectiveResourceReadiness } from "./ObjectiveRunViews";

const plan = {
  id: "plan", revision: 1, domain: "greenfield_engineering", objective: "Compare implementations",
  snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
  plan_sha256: "a".repeat(64),
} satisfies ResearchPlan;

it("distinguishes plan availability, unnecessary inputs, and version-scoped missing resources", () => {
  const earlier = "b".repeat(64);
  const latest = "c".repeat(64);
  render(<ObjectiveResourceReadiness
    plan={{ ...plan, required_resources: [
      { label: "Independent evaluator", status: "available", required: true, detail: "Recorded in the plan." },
      { label: "Unsupported tool", status: "unsupported", required: true, detail: "No approved handler." },
    ] }}
    study={{ objective_completeness: { version: 1, requirements: {
      no_dataset_reason: "The evaluator generates deterministic cases.",
      no_dependency_reason: "Uses the standard library.",
    }, workspaces: [
      { status: "blocked", workspace_version_sha256: earlier, missing_resources: [
        { id: "verification", category: "evaluation", expectation: "Find a compatible evaluator." },
      ] },
      { status: "ready_for_admission_review", workspace_version_sha256: latest, missing_resources: [] },
    ] } }}
  />);
  expect(screen.getByText("Required · Available in plan")).toBeVisible();
  expect(screen.getByText("Required · Unsupported")).toBeVisible();
  expect(screen.getByText("The evaluator generates deterministic cases.")).toBeVisible();
  expect(screen.getByText("Uses the standard library.")).toBeVisible();
  const gaps = within(screen.getByRole("region", { name: "Missing prerequisites in recorded checks" }));
  expect(gaps.getByText(earlier.slice(0, 12))).toBeVisible();
  expect(gaps.getByText(/Find a compatible evaluator/)).toBeVisible();
  expect(gaps.queryByText(latest.slice(0, 12))).not.toBeInTheDocument();
  expect(screen.getByText(/do not grant execution approval/)).toBeVisible();
});

it("does not infer readiness or display malformed missing-resource evidence", () => {
  render(<ObjectiveResourceReadiness plan={plan} study={{ objective_completeness: {
    version: 1, workspaces: [{ status: "blocked", workspace_version_sha256: "untrusted", missing_resources: [
      { id: "fake", category: "dataset", expectation: "Unverified binding" },
    ] }],
  } }} />);
  expect(screen.queryByRole("region", { name: "Resource readiness" })).not.toBeInTheDocument();
});
