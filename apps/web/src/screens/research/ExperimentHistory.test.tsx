import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { ResearchExperimentIteration } from "../../lib/research";
import { ExperimentHistory } from "./ExperimentHistory";

const baselineSha = "a".repeat(64);
const candidateSha = "b".repeat(64);
const revisionSha = "e".repeat(64);
const decision = {
  cases: 16, baseline_correct: 11, candidate_correct: 9,
  baseline_receipt_sha256: "c".repeat(64), candidate_receipt_sha256: "d".repeat(64),
};
const first: ResearchExperimentIteration = {
  iteration: 1, status: "completed", baseline_version_sha256: baselineSha, candidate_version_sha256: candidateSha,
  result: decision, resource_usage: { elapsed_seconds: 2.25, memory_bytes: 1024, storage_bytes: 2048, model_calls: 0 },
  revision_decision: { action: "revise", reason: "Investigate the independently measured loss.", candidate_version_sha256: revisionSha },
};
const second: ResearchExperimentIteration = {
  iteration: 2, status: "completed", candidate_version_sha256: revisionSha,
  numeric_result: { metric: "rmse", k: null, samples: 12, baseline_score: 3, candidate_score: 2, direction: "minimize",
    candidate_minus_baseline: -1, baseline_receipt_sha256: "6".repeat(64), candidate_receipt_sha256: "7".repeat(64) },
  stopping_reason: "Approved round limit reached.",
};

it("renders recorded iterations, independently verified scores, usage, revision and stop reasons", () => {
  render(<ExperimentHistory history={{ iterations: [second, first], stopping_reason: "Budget exhausted." }} />);
  const history = screen.getByRole("region", { name: "Experiment history" });
  const [one, two] = within(history).getAllByRole("listitem");
  if (!one || !two) throw new Error("Expected two recorded iterations");
  expect(within(one).getByRole("heading", { name: "Iteration 1" })).toBeVisible();
  expect(within(one).getByText("Independent evaluation: baseline 11/16; candidate 9/16.")).toBeVisible();
  expect(within(history).getByText("2 of 2 iterations have a verified score.")).toBeVisible();
  expect(within(one).getByText("Measured")).toBeVisible();
  expect(within(one).getByText("Candidate minus baseline: -2 correct decisions.")).toBeVisible();
  const versions = within(one).getByText("Workspace versions");
  expect(versions.closest("details")).not.toHaveAttribute("open");
  fireEvent.click(versions);
  expect(within(one).getByText(candidateSha)).toBeVisible();
  expect(within(one).getByText(baselineSha)).toBeVisible();
  expect(within(one).getByText("2.25 s")).toBeVisible();
  expect(within(one).getByText("1,024 bytes")).toBeVisible();
  expect(within(one).getByText("2,048 bytes")).toBeVisible();
  expect(within(one).getByText("0")).toBeVisible();
  expect(within(one).queryByText("Model tokens:")).toBeNull();
  expect(within(one).getByText("Investigate the independently measured loss.")).toBeVisible();
  expect(within(one).getByText(revisionSha)).toBeVisible();
  expect(within(one).getByText("Open revision in iteration 2")).toBeVisible();
  const decisions = within(within(one).getByRole("group", { name: "Independent decision evaluation" })).getByRole("table", { name: "Correct decisions score comparison" });
  expect(within(decisions).getByRole("rowheader", { name: "Baseline" })).toBeVisible();
  const scores = within(within(two).getByRole("group", { name: "Independent numeric evaluation" })).getByRole("table", { name: "RMSE score comparison" });
  expect(within(scores).getByRole("cell", { name: "3" })).toBeVisible();
  expect(within(scores).getByRole("cell", { name: "2" })).toBeVisible();
  expect(within(two).getByText("Lower is better")).toBeVisible();
  expect(within(two).getByText(/Candidate performed better/)).toBeVisible();
  expect(within(two).getByRole("heading", { name: "Iteration 2" })).toBeVisible();
  expect(within(two).getByText("Independent evaluation: RMSE on 12 samples.")).toBeVisible();
  expect(within(two).getByText(/Approved round limit reached/)).toBeVisible();
  expect(within(history).getByText(/Budget exhausted/)).toBeVisible();
});

it("keeps unverified or invalid scores and unrecorded usage out of the history", () => {
  render(<ExperimentHistory history={{ iterations: [
    { ...first, status: "failed", resource_usage: { memory_bytes: null, elapsed_seconds: -1 }, revision_decision: null },
    { ...second, numeric_result: { ...second.numeric_result!, candidate_minus_baseline: 10 } },
    { ...first, iteration: 3, candidate_version_sha256: "not-a-digest" },
    { ...first, iteration: 4, status: "reconciling", resource_usage: null },
  ] }} />);
  expect(screen.getByText("Execution phase failed")).toBeVisible();
  expect(screen.getByText("Reconciling evidence")).toBeVisible();
  expect(screen.getByText("Execution ended without a verified score")).toBeVisible();
  expect(screen.getByText("0 of 3 iterations have a verified score.")).toBeVisible();
  expect(screen.getAllByText("No independently verified score for this iteration.")).toHaveLength(3);
  expect(screen.queryByRole("table")).toBeNull();
  expect(screen.queryByText(/Independent evaluation:/)).toBeNull();
  expect(screen.queryByText("Memory usage:")).toBeNull();
  expect(screen.queryByText(/^Total phase elapsed/)).toBeNull();
  expect(screen.queryByRole("heading", { name: "Iteration 3" })).toBeNull();
});

it("shows only recorded aggregates and does not call a ranking tie a win", () => {
  const numeric = {
    ...second.numeric_result!, metric: "ndcg_at_k" as const, k: 3, direction: "maximize" as const,
    samples: 1, baseline_score: 0.48, candidate_score: 0.48, candidate_minus_baseline: 0,
  };
  render(<ExperimentHistory history={{ iterations: [{ ...second, numeric_result: numeric }] }} />);
  expect(screen.getByText("1 of 1 iteration has a verified score.")).toBeVisible();
  expect(screen.getByText("Independent evaluation: NDCG@3 on 1 sample.")).toBeVisible();
  expect(screen.getByText("Higher is better")).toBeVisible();
  expect(screen.queryByRole("figure")).not.toBeInTheDocument();
  expect(screen.getByText(/Scores tied/)).toBeVisible();
  expect(screen.queryByText(/Candidate performed/)).toBeNull();
  expect(screen.getByRole("table", { name: "NDCG@3 score comparison" })).toBeVisible();
});

it("links a recorded revision without asserting that a queued revision was scored", () => {
  render(<ExperimentHistory history={{ iterations: [first, { ...second, status: "queued" }] }} />);
  const revision = screen.getByRole("link", { name: "Open revision in iteration 2" });
  const navigation = screen.getByRole("navigation", { name: "Jump to experiment iteration" });
  const destination = screen.getByRole("heading", { name: "Iteration 2" }).closest("li")!;
  expect(revision).toHaveAttribute("href", "#" + destination.id);
  expect(within(navigation).getByRole("link", { name: "Iteration 2" })).toHaveAttribute("href", "#" + destination.id);
  expect(screen.getByText("Queued for isolated execution")).toBeVisible();
  expect(screen.queryByRole("table", { name: "RMSE score comparison" })).toBeNull();
});

it("shows a verified stop once while retaining the decision and any distinct iteration reason", () => {
  const reason = "development_improvement_threshold_met";
  render(<ExperimentHistory history={{ iterations: [{ ...second,
    revision_decision: { action: "stop", reason }, stopping_reason: reason }], stopping_reason: reason }} />);
  expect(screen.getAllByText("The candidate met the required improvement on the development cases.")).toHaveLength(1);
  expect(screen.getByText("Revision decision:").parentElement).toHaveTextContent("Stop");
  expect(screen.queryByText("Iteration stopping reason:")).not.toBeInTheDocument();
  expect(screen.queryByText(reason)).toBeNull();
});

it("keeps the measured incumbent comparison when a requested revision did not complete", () => {
  const reason = "revision_request_not_completed";
  render(<ExperimentHistory history={{ stopping_reason: reason, iterations: [{
    ...first, revision_decision: { action: "stop", reason }, stopping_reason: reason,
  }] }} />);
  expect(screen.getByText("The revision did not complete. No revised candidate was scored.")).toBeVisible();
  expect(screen.getByText("Revision outcome:").parentElement).toHaveTextContent("Revision outcome: Did not complete");
  expect(screen.getByText("Independent evaluation: baseline 11/16; candidate 9/16.")).toBeVisible();
  expect(screen.queryByText("Revision decision:")).not.toBeInTheDocument();
  expect(screen.queryByText(reason)).not.toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Iteration 2" })).not.toBeInTheDocument();
});

it("resolves a stable iteration deep link once on data arrival and again after remount", () => {
  const original = window.location.pathname + window.location.search + window.location.hash;
  const planId = "active-plan";
  const history = { iterations: [first, second] };
  const firstView = render(<ExperimentHistory history={history} planId={planId} />);
  const href = within(screen.getByRole("navigation")).getByRole("link", { name: "Iteration 2" }).getAttribute("href")!;
  firstView.unmount();
  try {
    window.history.replaceState(null, "", "/research/active-plan?view=experiments" + href);
    const { rerender } = render(<ExperimentHistory history={{ iterations: [] }} planId={planId} />);
    expect(document.body).toHaveFocus();
    rerender(<ExperimentHistory history={history} planId={planId} />);
    const iteration = screen.getByRole("heading", { name: "Iteration 2" }).closest("li")!;
    expect("#" + iteration.id).toBe(href);
    expect(iteration).toHaveFocus();
    const link = within(screen.getByRole("navigation")).getByRole("link", { name: "Iteration 1" });
    link.focus();
    rerender(<ExperimentHistory history={{ ...history }} planId={planId} />);
    expect(link).toHaveFocus();
  } finally {
    window.history.replaceState(null, "", original);
  }
});

it.each(["heading", "button"] as const)("hands an exact initial iteration link off only from automatic route heading focus (%s)", focus => {
  const original = window.location.pathname + window.location.search + window.location.hash;
  const planId = "route-plan";
  const heading = { current: null as HTMLHeadingElement | null };
  const url = "/research/route-plan?view=experiments#experiment-route-plan-2-" + revisionSha;
  const page = (hasIteration: boolean) => <>
    <h1 ref={node => { heading.current = node; }} tabIndex={-1}>Saved research</h1>
    <button type="button">Reader control</button>
    <ExperimentHistory history={{ iterations: hasIteration ? [second] : [] }} planId={planId} routeHeading={heading} />
  </>;
  try {
    window.history.replaceState(null, "", url);
    const { rerender } = render(page(false));
    const initialFocus = focus === "heading" ? screen.getByRole("heading", { name: "Saved research" })
      : screen.getByRole("button", { name: "Reader control" });
    initialFocus.focus();
    rerender(page(true));
    const iteration = screen.getByRole("heading", { name: "Iteration 2" }).closest("li")!;
    expect(focus === "heading" ? iteration : initialFocus).toHaveFocus();
  } finally {
    window.history.replaceState(null, "", original);
  }
});
