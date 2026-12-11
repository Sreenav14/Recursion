
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { InboxScreen } from "./Inbox";

const hooks = vi.hoisted(() => ({ useMe: vi.fn(), useInboxApprovals: vi.fn() }));
vi.mock("../api/queries", () => hooks);
vi.mock("../api/session", () => ({ useSession: () => ({ client: {} }) }));

it.each(["owner", "viewer"] as const)("shows exact caps and scoped actions for a %s", (role) => {
  hooks.useMe.mockReturnValue({ data: { workspace_roles: { "field notes": role } } });
  hooks.useInboxApprovals.mockReturnValue({ items: [{
    scope: { workspaceId: "field notes", projectId: "data?", campaignId: "campaign" },
    campaign: { objective: "Compare both samples", status: "paused" },
    approval: { id: "review", reason: "More samples are needed.", requested_by: "Researcher", expires_at: "2099-01-01T00:00:00Z", base_budget_limit_micros: "1000000", proposed_budget_limit_micros: "2000050" },
  }] });
  render(<QueryClientProvider client={new QueryClient()}><InboxScreen /></QueryClientProvider>);
  const row = within(screen.getByRole("listitem"));
  expect(row.getByRole("link", { name: "Open campaign: Compare both samples" })).toHaveAttribute("href", "/w/field%20notes/p/data%3F/c/campaign");
  expect(row.getByText("Current cap").nextElementSibling).toHaveTextContent("1,000,000");
  expect(row.getByText("Requested cap").nextElementSibling).toHaveTextContent("2,000,050");
  expect(row.getByText(/expires/i).querySelector("time")).toHaveAttribute("datetime", "2099-01-01T00:00:00.000Z");
  if (role === "owner") expect(row.getByRole("button", { name: "Approve" })).toBeInTheDocument();
  else {
    expect(row.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(row.getByText("Workspace owner decision required")).toBeInTheDocument();
  }
});

it("disables confirmation when its exact request is absent, even if another scope has the same receipt", () => {
  hooks.useMe.mockReturnValue({ data: { workspace_roles: { workspace: "owner" } } });
  const item = {
    scope: { workspaceId: "workspace", projectId: "first", campaignId: "campaign" },
    campaign: { objective: "First campaign", status: "paused" },
    approval: { id: "review", action_sha256: "digest", expires_at: "2099-01-01T00:00:00Z", base_budget_limit_micros: "100", proposed_budget_limit_micros: "200" },
  };
  hooks.useInboxApprovals.mockReturnValue({ items: [item] });
  const client = new QueryClient();
  const app = <QueryClientProvider client={client}><InboxScreen /></QueryClientProvider>;
  const { rerender } = render(app);
  const dialog = document.querySelector("dialog")!;
  dialog.showModal = () => { dialog.open = true; };
  fireEvent.click(screen.getByRole("button", { name: "Approve" }));
  expect(screen.getByRole("button", { name: "Confirm approval" })).toBeEnabled();
  hooks.useInboxApprovals.mockReturnValue({ items: [{ ...item, scope: { ...item.scope, projectId: "second" } }] });
  rerender(<QueryClientProvider client={client}><InboxScreen /></QueryClientProvider>);
  expect(screen.getByRole("button", { name: "Confirm approval" })).toBeDisabled();
  expect(screen.getByText("This request is no longer pending.")).toBeVisible();
});

it("retries a failed scoped Inbox read", () => {
  const retry = vi.fn();
  hooks.useMe.mockReturnValue({ data: { workspace_roles: {} } });
  hooks.useInboxApprovals.mockReturnValue({ items: [], error: new Error("Connection failed"), retry });
  render(<QueryClientProvider client={new QueryClient()}><InboxScreen /></QueryClientProvider>);
  fireEvent.click(screen.getByRole("button", { name: "Retry Inbox" }));
  expect(retry).toHaveBeenCalledOnce();
});
