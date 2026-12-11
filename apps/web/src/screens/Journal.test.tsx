import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { networkProblem } from "../lib/problem";
import { JournalScreen } from "./Journal";

const hooks = vi.hoisted(() => ({ useMe: vi.fn(), useCampaignsAcrossWorkspaces: vi.fn() }));
vi.mock("../api/queries", () => hooks);

it("shows the failed prerequisite instead of an indefinite journal skeleton", () => {
  hooks.useMe.mockReturnValue({ isError: true, error: networkProblem("Could not check this session") });
  hooks.useCampaignsAcrossWorkspaces.mockReturnValue({ isPending: true });
  render(<JournalScreen />);
  expect(screen.getByText("Could not check this session")).toBeVisible();
});

it("uses scoped links and orders dated records before undated ones", () => {
  hooks.useMe.mockReturnValue({});
  const record = (objective: string, date: string, count: number) => ({
    scope: { workspaceId: "field notes", projectId: "data?", campaignId: objective },
    campaign: { id: objective, objective, created_at: date, status: "paused", budget_limit_micros: "2500000", event_sequence: count },
  });
  hooks.useCampaignsAcrossWorkspaces.mockReturnValue({ data: [
    record("Undated", "unknown", 0),
    record("First study", "2026-01-28T15:00:00Z", 4),
    record("Latest study", "2026-02-01T15:00:00Z", 10),
  ] });
  render(<JournalScreen />);
  const rows = within(screen.getByRole("list", { name: "Campaign history" })).getAllByRole("listitem");
  expect(rows.map(row => within(row).getByRole("heading").textContent)).toEqual(["Latest study", "First study", "Undated"]);
  expect(within(rows[0]!).getByRole("link", { name: "Open campaign: Latest study" })).toHaveAttribute("href", "/w/field%20notes/p/data%3F/c/Latest%20study");
  expect(rows[0]!.querySelector("time")).toHaveAttribute("datetime", "2026-02-01T15:00:00.000Z");
  expect(rows[2]).toHaveTextContent("Creation date not recorded");
  expect(rows[2]).not.toHaveTextContent("Invalid Date");
});

it("retries only the failed campaign history request", () => {
  const retry = vi.fn();
  hooks.useMe.mockReturnValue({});
  hooks.useCampaignsAcrossWorkspaces.mockReturnValue({
    isError: true, error: networkProblem("History request failed"), refetch: retry,
  });
  render(<JournalScreen />);
  fireEvent.click(screen.getByRole("button", { name: "Retry campaign history" }));
  expect(retry).toHaveBeenCalledOnce();
});
