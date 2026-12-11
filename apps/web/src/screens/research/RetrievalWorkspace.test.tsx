import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { CampaignScreen } from "../CampaignScreen";
import type { CampaignScope, CampaignView } from "../../lib/types";

const scope: CampaignScope = { workspaceId: "w", projectId: "p", campaignId: "c" };
const view: CampaignView = {
  id: "c", workspace_id: "w", project_id: "p", objective: "Recover more manuals", hypothesis: "Compare BM25",
  status: "running", outcome: null, durable: true, frozen: true, protocol_id: "protocol", candidate_limit: 2,
  budget_limit_micros: "0", minimum_gain: 0.05, row_version: "7", event_sequence: 6,
};
const campaignActivity = vi.hoisted(() => vi.fn(async (_scope: CampaignScope, kind: string, _cursor?: string, _signal?: AbortSignal) => ({
  items: kind === "agents" ? [{ id: "a", role: "Ranking analyst", objective: "Review misses", status: "done" }]
    : kind === "tasks" ? [{ id: "t", agent_id: "a", status: "done", summary: "Checked three examples" }]
      : [{ id: "f", title: "Independent validation", body: "Records exist", kind: "validation_gate" }],
  next_cursor: null,
})));

vi.mock("../../api/session", () => ({ useSession: () => ({ client: { campaignActivity } }) }));
vi.mock("../../api/queries", () => ({
  useCampaign: () => ({ data: { view } }), useMe: () => ({ data: { workspace_roles: { w: "viewer" } } }),
  useProject: () => ({ data: { status: "active" } }), useCampaignReport: () => ({ isPending: true }),
  useCampaignExperiments: () => ({ data: { items: [] } }), useCampaignBudget: () => ({}),
}));
vi.mock("../../components/useCampaignEvents", () => ({
  useCampaignEvents: () => ({ events: [], state: "live", stale: false, lastConfirmedStatus: "running" }),
}));

it("opens the durable campaign through shared tabs and fetches only the selected scoped records", async () => {
  window.history.replaceState(null, "", "/w/w/p/p/c/c?tab=agents");
  render(<QueryClientProvider client={new QueryClient()}><CampaignScreen scope={scope} /></QueryClientProvider>);
  expect(screen.getByRole("heading", { name: view.objective })).toBeVisible();
  expect(screen.getByRole("tab", { name: "Agents" })).toHaveAttribute("aria-selected", "true");
  const inspect = await screen.findByRole("button", { name: "Inspect Ranking analyst" });
  expect(campaignActivity.mock.calls.map(call => call[1])).toEqual(["agents", "tasks"]);
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", { configurable: true, value(this: HTMLDialogElement) {
    this.open = true;
  } });
  try {
    fireEvent.click(inspect);
    const dialog = screen.getByRole("dialog", { name: "Ranking analyst" });
    expect(within(dialog).getByText(/Checked three examples/)).toBeVisible();
    const close = within(dialog).getByRole("button", { name: "Close dialog" });
    close.focus();
    fireEvent.click(close);
    expect(inspect).toHaveFocus();
  } finally {
    Reflect.deleteProperty(HTMLDialogElement.prototype, "showModal");
  }
  fireEvent.click(screen.getByRole("tab", { name: "Resources" }));
  expect(screen.getByText("protocol", { exact: true })).toBeVisible();
  fireEvent.click(screen.getByRole("tab", { name: "Findings" }));
  expect(await screen.findByText("Independent validation")).toBeVisible();
  expect(campaignActivity.mock.calls.at(-1)?.slice(0, 2)).toEqual([scope, "findings"]);
});
