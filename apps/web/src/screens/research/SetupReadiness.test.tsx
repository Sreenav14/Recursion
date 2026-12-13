import { render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { pendingSetupChecks, SetupReadiness } from "./SetupReadiness";

const pending = { status: "pending", reason: null, requested_at: "2026-01-01", decided_at: null } as const;

it("shows independent blockers first, alongside waiting prerequisites and available resources", () => {
  const checks = pendingSetupChecks({ ...pending, setup_checks: [
    { key: "dataset_source", state: "ready", detail: "A compatible source is available." },
    { key: "feature", state: "waiting", detail: "Waiting for a development split." },
    { key: "dataset", state: "blocked", detail: "Select a dataset." },
    { key: "runtime", state: "blocked", detail: "Choose an approved runtime." },
  ] });
  render(<SetupReadiness checks={checks} />);
  const panel = within(screen.getByRole("region", { name: "Experiment readiness" }));
  expect(panel.getByRole("status")).toHaveTextContent("2 blocked · 1 waiting · 1 ready");
  expect(panel.getAllByRole("listitem").map(row => row.querySelector("strong")?.textContent))
    .toEqual(["Dataset", "Runtime", "Feature", "Dataset source"]);
  expect(panel.getByText("Choose an approved runtime.")).toBeVisible();
  expect(panel.getByText("A compatible source is available.")).toBeVisible();
});

it("keeps ready prerequisites distinct from a decision and hides stale or absent checks", () => {
  const checks = pendingSetupChecks({ ...pending, setup_checks: [
    { key: "metric", state: "ready", detail: "Scoring rule proposed." },
  ] });
  const { rerender } = render(<SetupReadiness checks={checks} />);
  expect(screen.getByText(/Independent approval is still required/)).toBeVisible();
  rerender(<SetupReadiness checks={pendingSetupChecks({ ...pending, status: "declined", setup_checks: checks })} />);
  expect(screen.queryByRole("region")).toBeNull();
  expect(pendingSetupChecks(pending)).toEqual([]);
  expect(pendingSetupChecks(null)).toEqual([]);
});
