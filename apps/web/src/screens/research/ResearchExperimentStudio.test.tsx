import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { expect, it, vi } from "vitest";
import { decisionConfirmed, decisionMeasurement, ObjectiveAgents, ObjectiveEvidence } from "./ObjectiveRunViews";
import { ExperimentLaboratory, FixtureOutcome, ResearchOutcome, SandboxRecords, studyApproaches } from "./ResearchExperimentStudio";

const path = "/w/workspace/p/project/research/run";

it("shows stored fixture output separately from a recovered attempt", () => {
  const refresh = vi.fn();
  const download = vi.fn();
  const date = "2026-12-05T12:00:00Z";
  const basic = { created_at: date, updated_at: date };
  const output = { text: "observed fixture output", size_bytes: 23, sha256: "a".repeat(64) };
  render(<SandboxRecords refresh={refresh} download={download} attempts={[
    { ...basic, id: "fixture-1", status: "succeeded", error_code: null, independently_verified: true, receipt: {
      runtime_version: "0.8.4", image_digest: "sha256:image", exit_code: 0, stdout: output,
      stderr: { text: "", size_bytes: 0, sha256: "b".repeat(64) }, artifact: output,
      cpu_time_ns: 200_000_000, memory_bytes: null, upper_used_bytes: null,
      retained_artifact: { version_id: "version", sha256: "a".repeat(64), size_bytes: 262144 },
    } },
    { ...basic, id: "fixture-2", status: "failed", error_code: "worker_interrupted", receipt: null },
  ]} />);
  fireEvent.click(screen.getByText("Completed"));
  const journal = within(screen.getByRole("list", { name: "Fixture attempt journal" }));
  expect(journal.getByText("Independent fixture verification passed")).toBeVisible();
  expect(journal.getAllByText("observed fixture output").every(item => !item.closest("details")?.open)).toBe(true);
  fireEvent.click(journal.getByText("Logs and receipt fingerprints"));
  expect(screen.getAllByText("observed fixture output")).toHaveLength(2);
  expect(screen.getByText("Independent fixture verification passed")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Download fixture artifact" }));
  expect(download).toHaveBeenCalledWith("fixture-1");
  const usage = within(screen.getByLabelText("Recorded guest usage"));
  expect(usage.getByText("200 ms")).toBeVisible();
  expect(usage.getAllByText("Not reported")).toHaveLength(2);
  fireEvent.click(journal.getByText("Failed"));
  expect(screen.getByText(/worker was interrupted/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Refresh records" }));
  expect(refresh).toHaveBeenCalledOnce();
});
const cohort = { status: "development_gain", case_count: 4, baseline_correct: 3, candidate_correct: 4,
  cohort_sha256: "development", candidate_sha256: "candidate" };
const selection = {
  status: "confirmed_decision_improvement", selected_approach: "Alternative", candidate_sha256: "candidate",
  cohort_sha256: "development", validation: { ...cohort, cohort_sha256: "validation" },
  holdout: { ...cohort, cohort_sha256: "holdout" },
};
const study = {
  specialists: [{ id: "agent-one", approaches: [{ title: "Alternative" }, { title: "Second option" }, { title: "Proposal" }] }],
  citation_audit: [{ specialist_id: "agent-one", approach: "Alternative", experiment_executed: true, experiment: cohort },
    { specialist_id: "agent-one", approach: "Second option", experiment_executed: true, experiment: {
      ...cohort, status: "no_development_gain", candidate_correct: 2, candidate_sha256: "second",
    } }, { specialist_id: "agent-one", approach: "Proposal" }],
  experiment_selection: selection,
};

it("renders recorded accuracy and relative change with a scoped supporting measurement", () => {
  render(<ResearchOutcome study={study} path={path} state="Confirmed on supplied cases" nextAction="Review findings" researchOnly={false} />);
  expect(screen.getByRole("heading", { name: "+25 pp on the development cohort" })).toBeVisible();
  expect(screen.getByText("33.3% relative change")).toBeVisible();
  expect(screen.getByRole("meter", { name: "Baseline correct cases" })).toHaveAttribute("value", "3");
  expect(screen.getByRole("link", { name: "Supporting measurement" }))
    .toHaveAttribute("href", `${path}?view=experiments&record=agent-one%3A1`);
});

it("keeps proposals and rejected or malformed scores from becoming numerical claims", () => {
  const unmeasured = { ...study, citation_audit: [
    { ...study.citation_audit[0], experiment_executed: false },
    { ...study.citation_audit[1], experiment: { ...cohort, candidate_correct: 5 } },
    study.citation_audit[2],
  ] };
  render(<ResearchOutcome study={unmeasured} path={path} state="Unverified" nextAction="Gather sources" researchOnly={false} />);
  expect(screen.getByRole("heading", { name: "3 approaches proposed" })).toBeVisible();
  expect(screen.getByText(/No experimental result was measured/)).toBeVisible();
  expect(screen.queryByRole("meter")).toBeNull();
  expect(screen.queryByRole("region", { name: "Overall improvements" })).toBeNull();
  expect(decisionMeasurement({ ...cohort, baseline_correct: 0 })).toMatchObject({ baseline: 0, difference: 100, relative: undefined });
  expect(decisionMeasurement({ ...cohort, baseline_correct: -1 })).toBeUndefined();
});

it("does not show empty measurement placeholders for an investigation that returned no approaches", () => {
  render(<ResearchOutcome study={{ specialists: [] }} path={path} state="Evaluation proposal missing"
    nextAction="Review the blocker" researchOnly={false} />);
  expect(screen.getByText(/No experimental result was measured/)).toBeVisible();
  expect(screen.queryByRole("region", { name: "Overall improvements" })).toBeNull();
  expect(screen.queryByRole("heading", { name: /Experimental work/ })).toBeNull();
});

it("requires a positive execution receipt and shows the recorded blocker without inventing a score", () => {
  const noReceipt = { specialist_id: "agent-one", approach: "Alternative", experiment: cohort };
  const blocked = { ...study, citation_audit: [noReceipt, study.citation_audit[2]],
    execution_status: "blocked", resource_gaps: ["Evaluator-owned inputs have not been pinned."] };
  const rows = studyApproaches(blocked);
  expect(rows.every(item => !item.measurement)).toBe(true);
  render(<ExperimentLaboratory study={blocked} path={path} selected={[]} setSelected={vi.fn()} />);
  const status = screen.getByRole("region", { name: "Execution status" });
  expect(within(status).getByRole("heading", { name: "Experiment execution blocked" })).toBeVisible();
  expect(within(status).getByText("Evaluator-owned inputs have not been pinned.")).toBeVisible();
  expect(within(status).getByRole("link", { name: "Inspect sandbox records" })).toHaveAttribute("href", path + "?view=sandboxes");
});

it("does not let a stale investigation blocker overwrite durable execution", () => {
  const blocked = {
    specialists: [{ id: "agent-one", approaches: [{ title: "Alternative" }, { title: "Unselected" }] }],
    experimental_workspaces: [{ specialist_id: "agent-one", title: "Alternative", version_sha256: "a".repeat(64) }],
    execution_status: "blocked", resource_gaps: ["Evaluator-owned inputs have not been pinned."],
  };
  const execution = { status: "scoring", workspace_version_sha256: "a".repeat(64) } as const;
  expect(studyApproaches(blocked).map(row => row.status)).toEqual(["Code generated", "Proposed"]);
  expect(studyApproaches(blocked, { ...execution, workspace_version_sha256: "b".repeat(64) })[0]?.status).toBe("Code generated");
  render(<ExperimentLaboratory study={blocked} execution={execution} path={path} selected={[]} setSelected={vi.fn()} />);
  expect(screen.queryByRole("region", { name: "Execution status" })).toBeNull();
  expect(screen.getByText("Independent evaluation in progress")).toBeVisible();
  expect(screen.getAllByText("Not measured")).toHaveLength(2);
});

it("associates recorded iteration scores only with the same candidate version", () => {
  const proposed = {
    specialists: [{ id: "agent-one", approaches: [{ title: "Alternative" }, { title: "Unselected" }] }],
    experimental_workspaces: [{ specialist_id: "agent-one", title: "Alternative", version_sha256: "a".repeat(64) }],
  };
  const scored = new Set(["a".repeat(64)]);
  render(<ResearchOutcome study={proposed} scoredVersions={scored} path={path} state="Complete"
    nextAction="Review findings" researchOnly={false} independentMeasurement />);
  const verified = screen.getByRole("row", { name: /Alternative/ });
  expect(within(verified).getByText("Independent evaluation recorded")).toBeVisible();
  expect(within(verified).getByRole("link", { name: "See iteration history" })).toHaveAttribute("href", path + "?view=experiments");
  expect(within(screen.getByRole("row", { name: /Unselected/ })).getByText("Not measured")).toBeVisible();
  expect(studyApproaches(proposed, undefined, new Set(["c".repeat(64)]))[0]?.independentlyScored).toBe(false);
});

it("does not call two results comparable if the recorded baseline differs", () => {
  const mismatched = { ...study, citation_audit: [
    study.citation_audit[0],
    { ...study.citation_audit[1], experiment: { ...cohort, baseline_correct: 2, candidate_correct: 1 } },
    study.citation_audit[2],
  ] };
  render(<ExperimentLaboratory study={mismatched} path={path} selected={["agent-one:1", "agent-one:2"]} setSelected={vi.fn()} />);
  const modal = document.querySelector<HTMLDialogElement>('dialog[aria-label="Compare approaches"]')!;
  modal.showModal = () => { modal.open = true; };
  fireEvent.click(screen.getByRole("button", { name: "Compare (2)" }));
  expect(within(screen.getByRole("dialog", { name: "Compare approaches" })).getByText(/Read them separately/)).toBeVisible();
});

it("rejects mismatched candidate and reused cohort fingerprints for confirmation", () => {
  expect(decisionConfirmed(selection)).toBe(true);
  expect(decisionConfirmed({ ...selection, holdout: { ...selection.holdout, candidate_sha256: "different" } })).toBe(false);
  expect(decisionConfirmed({ ...selection, holdout: { ...selection.holdout, cohort_sha256: "validation" } })).toBe(false);
  expect(decisionConfirmed({ ...selection, holdout: undefined })).toBe(false);
});

it("shows source coverage for an exploratory study without requiring an experiment", () => {
  render(<ResearchOutcome study={{ collected_public_sources: [{ id: "external", name: "Published method" }] }}
    path={path} state="Investigation complete" nextAction="Review the evidence" researchOnly />);
  expect(screen.getByText(/Experiment execution was outside this study’s scope. 1 source receipt recorded/)).toBeVisible();
  expect(screen.queryByRole("region", { name: "Overall improvements" })).toBeNull();
});

it("preserves repeated names as distinct approach identities without borrowing unrelated scores", () => {
  const repeated = {
    specialists: [{ id: "agent-one", approaches: [{ title: "Alternative" }, { title: "Alternative" }] }],
    citation_audit: [study.citation_audit[0]],
  };
  expect(studyApproaches(repeated).map(item => [item.id, item.measurement])).toEqual([
    ["agent-one:1", undefined], ["agent-one:2", undefined],
  ]);
});

it("shows weaker, proposed and measured candidates and compares the selected rows", () => {
  function Laboratory() {
    const [selected, setSelected] = useState<string[]>([]);
    return <ExperimentLaboratory study={study} path={path} selected={selected} setSelected={setSelected} />;
  }
  render(<Laboratory />);
  expect(screen.getByText("-25 pp")).toBeVisible();
  fireEvent.change(screen.getByRole("combobox", { name: "Evaluation filter" }), { target: { value: "measured" } });
  expect(screen.queryByRole("link", { name: "Proposal" })).toBeNull();
  fireEvent.click(screen.getByRole("checkbox", { name: "Compare Alternative" }));
  fireEvent.click(screen.getByRole("checkbox", { name: "Compare Second option" }));
  const modal = document.querySelector<HTMLDialogElement>('dialog[aria-label="Compare approaches"]')!;
  modal.showModal = () => { modal.open = true; };
  fireEvent.click(screen.getByRole("button", { name: "Compare (2)" }));
  const dialog = screen.getByRole("dialog", { name: "Compare approaches" });
  expect(within(dialog).getByText(/same recorded cohort/)).toBeVisible();
  expect(within(dialog).getByText("-25 pp")).toBeVisible();
});

it("renders a confirmed lower-is-better receipt without inventing separate fixture attempts", () => {
  render(<><FixtureOutcome confirmation={{ accepted: true, baseline_ns: 50, selected_ns: 35 }} metric="median_batch_ns" path={path} />
    <SandboxRecords /></>);
  expect(screen.getByRole("heading", { name: "30% lower on separate confirmation inputs" })).toBeVisible();
  expect(screen.getByText(/50 → 35 ns/)).toBeVisible();
  expect(screen.getByText(/No fixture attempts are attached to this plan/)).toBeVisible();
  expect(screen.getByRole("heading", { name: "No fixture sandbox attempts" })).toBeVisible();
});

it("keeps large specialist and evidence lists on bounded pages", () => {
  const specialists = Array.from({ length: 100 }, (_, index) => ({ id: `a-${index}`, role: `Analyst ${index}` }));
  const sources = Array.from({ length: 5000 }, (_, index) => ({ id: `s-${index}`, name: `Source ${index}` }));
  render(<><ObjectiveAgents study={{ specialists }} /><ObjectiveEvidence study={{ collected_public_sources: sources }} /></>);
  expect(screen.getByText("1–30 of 100")).toBeVisible();
  expect(screen.getByText("1–30 of 5000")).toBeVisible();
  expect(document.querySelectorAll("article")).toHaveLength(30);
  fireEvent.click(within(screen.getByRole("group", { name: "Source pages" })).getByRole("button", { name: "Next" }));
  expect(screen.getByText("31–60 of 5000")).toBeVisible();
  expect(document.querySelectorAll("article")).toHaveLength(30);
  fireEvent.change(screen.getByRole("textbox", { name: "Find sources" }), { target: { value: "Source 4999" } });
  expect(screen.getByRole("heading", { name: "Source 4999" })).toBeVisible();
  expect(document.querySelectorAll("article")).toHaveLength(1);
});

it("includes a digest-bound independent score in the measured approach filter", () => {
  const digest = "a".repeat(64);
  const current = {
    specialists: [{ id: "agent-one", approaches: [{ title: "Scored candidate" }, { title: "Untested proposal" }] }],
    experimental_workspaces: [{ specialist_id: "agent-one", title: "Scored candidate", version_sha256: digest }],
  };
  render(<ExperimentLaboratory study={current} path={path} selected={[]} setSelected={vi.fn()}
    execution={{ status: "completed", workspace_version_sha256: digest, result: {
      cases: 4, baseline_correct: 3, candidate_correct: 4,
      baseline_receipt_sha256: "b".repeat(64), candidate_receipt_sha256: "c".repeat(64),
    } }} />);
  const filter = screen.getByRole("combobox", { name: "Evaluation filter" });
  fireEvent.change(filter, { target: { value: "measured" } });
  expect(screen.getByRole("link", { name: "Scored candidate" })).toBeVisible();
  expect(screen.getByText("See iteration history")).toBeVisible();
  expect(screen.queryByRole("link", { name: "Untested proposal" })).not.toBeInTheDocument();
  fireEvent.change(filter, { target: { value: "unmeasured" } });
  expect(screen.queryByRole("link", { name: "Scored candidate" })).not.toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Untested proposal" })).toBeVisible();
});

it("does not show search or compare controls when there are no candidate approaches", () => {
  render(<ExperimentLaboratory study={null} path={path} selected={[]} setSelected={vi.fn()} />);
  expect(screen.getByRole("heading", { name: "No candidate approaches recorded" })).toBeVisible();
  expect(screen.queryByRole("textbox", { name: "Find approaches" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Compare" })).toBeNull();
});

it("does not count a fixture as independently verified if no receipt exists", () => {
  render(<SandboxRecords attempts={[{
    id: "fixture-unverified", status: "succeeded", created_at: "", updated_at: "",
    error_code: null, independently_verified: true, receipt: null,
  }]} />);
  const stats = within(screen.getByLabelText("Fixture execution counts"));
  expect(stats.getByText("Independently verified").nextElementSibling).toHaveTextContent("0");
  const journal = within(screen.getByRole("list", { name: "Fixture attempt journal" }));
  expect(journal.getByText("Receipt not recorded")).toBeVisible();
  expect(journal.queryByText(/Invalid Date/)).not.toBeInTheDocument();
  expect(journal.queryByText("Independent fixture verification passed")).toBeNull();
  expect(journal.queryByRole("button", { name: "Download fixture artifact" })).toBeNull();
});