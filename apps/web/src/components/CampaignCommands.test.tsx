import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { CampaignView } from "../lib/types";
import { CampaignCommands } from "./CampaignCommands";

const run = vi.hoisted(() => vi.fn());
vi.mock("./useCampaignCommand", () => ({
  useCampaignCommand: () => ({ run, pending: null, problem: null, clearProblem: vi.fn() }),
}));

it("blocks a confirmation that became stale after the dialog opened", () => {
  const campaign: CampaignView = {
    id: "c", workspace_id: "w", project_id: "p", objective: "Research objective", hypothesis: "Compare BM25",
    status: "draft", outcome: null, durable: true, frozen: true, protocol_id: "protocol", candidate_limit: 2,
    budget_limit_micros: "0", minimum_gain: 0.05, row_version: "7", event_sequence: 6,
  };
  const view = (streamStale: boolean) =>
    <CampaignCommands campaign={campaign} streamStale={streamStale} onOpenReport={vi.fn()} />;
  const { rerender } = render(view(false));
  fireEvent.click(screen.getByRole("button", { name: "Start" }));
  document.querySelector<HTMLDialogElement>("dialog")!.open = true;
  expect(screen.getByRole("button", { name: "Start campaign" })).toBeEnabled();

  rerender(view(true));
  const confirm = screen.getByRole("button", { name: "Start campaign" });
  expect(confirm).toBeDisabled();
  expect(within(screen.getByRole("dialog")).getByRole("status")).toHaveTextContent("commands unlock once the snapshot reconciles");
  fireEvent.click(confirm);
  expect(run).not.toHaveBeenCalled();
});
