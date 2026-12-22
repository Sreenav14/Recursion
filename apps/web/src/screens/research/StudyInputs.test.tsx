import { render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { ResearchPlan } from "../../lib/research";
import { SavedStudyInputs } from "./StudyInputs";

const plan: ResearchPlan = {
  id: "scoped-plan", revision: 1, domain: "greenfield_engineering", objective: "Predict acoustic response",
  snapshot_id: null, scope: [], findings: [], hypothesis: null, next_action: "Review", state: "plan_ready",
  plan_sha256: "a".repeat(64),
  objective_understanding: {
    interpretation: {
      intent: "Predict acoustic response", problem: "Compare predictors", expected_outcomes: [], deliverables: [],
      explicit_constraint_quotes: [], inferred_constraints: [], assumptions: [], success_criteria: [],
      declared_constraints: [], unspecified_information: [], clarifying_questions: [],
    },
    clarification_answers: [],
  },
};

it("shows the exact reviewed grouping before a dataset is attached without implying approval", () => {
  const original = plan.objective_understanding!;
  render(<SavedStudyInputs plan={{ ...plan, objective_understanding: { ...original, interpretation: {
    ...original.interpretation, dataset_group_features: ["Angle of attack", "Chord length"],
  } } }} />);
  const region = within(screen.getByRole("region", { name: "Saved plan inputs" }));
  const features = within(region.getByRole("list", { name: "Grouping features" }));
  expect(features.getAllByRole("listitem").map(item => item.textContent)).toEqual(["Angle of attack", "Chord length"]);
  expect(region.getByText(/Keep rows with the same values for these features in the same split/)).toBeVisible();
  expect(region.getByText(/does not verify that the data was split or that evaluation is ready/)).toBeVisible();
  expect(region.queryByText("Dataset version")).not.toBeInTheDocument();
  expect(region.queryByRole("button")).not.toBeInTheDocument();
});

it("does not invent a grouping for legacy plan inputs", () => {
  const { rerender } = render(<SavedStudyInputs plan={plan} />);
  expect(screen.queryByRole("region", { name: "Saved plan inputs" })).not.toBeInTheDocument();
  rerender(<SavedStudyInputs plan={{ ...plan, source_version_ids: ["document-one"] }} />);
  expect(screen.getByText("Saved inputs for revision 1")).toBeVisible();
  expect(screen.queryByRole("list", { name: "Grouping features" })).not.toBeInTheDocument();
});


it("shows only the saved immutable reference, never a baseline named in objective prose", () => {
  const proposal = { artifact_id: "reference-A", object_version: "version-A", artifact_sha256: "c".repeat(64), size_bytes: 15, media_type: "application/json" as const };
  const pending = { ...plan, objective: "Use reference-B as baseline", objective_understanding: undefined };
  const { rerender } = render(<SavedStudyInputs plan={pending} />);
  expect(screen.queryByText("Reference artifact ID")).not.toBeInTheDocument();
  rerender(<SavedStudyInputs plan={{ ...pending, python_reference_baseline: proposal }} />);
  expect(screen.getByText(/not an evaluation approval or score/)).toBeVisible();
  for (const value of [proposal.artifact_id, proposal.object_version, proposal.artifact_sha256]) {
    expect(screen.getByText(value)).toBeInTheDocument();
  }
});
