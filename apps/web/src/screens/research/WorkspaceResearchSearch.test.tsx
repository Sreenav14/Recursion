import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { WorkspaceResearchSearch } from "./WorkspaceResearchSearch";

const client = vi.hoisted(() => ({ listWorkspaces: vi.fn(), searchResearch: vi.fn() }));
vi.mock("../../api/session", () => ({ useSession: () => ({ client }) }));

it("switches between authorized workspaces and clears results from the prior scope", async () => {
  client.listWorkspaces.mockResolvedValue({ items: [
    { id: "a", name: "Workspace A", durable: true }, { id: "b", name: "Workspace B", durable: true },
  ] });
  client.searchResearch.mockImplementation(async (workspaceId: string) => ({ items: [{
    id: "plan", project_id: `project-${workspaceId}`, project_name: "Engineering",
    objective: `Measure capacity in ${workspaceId}`, revision: 1,
  }], has_more: false }));
  render(<QueryClientProvider client={new QueryClient()}>
    <WorkspaceResearchSearch open workspaceId="a" onClose={vi.fn()} />
  </QueryClientProvider>);
  const dialog = document.querySelector<HTMLDialogElement>("dialog")!;
  dialog.open = true;
  await screen.findByRole("option", { name: "Workspace B" });
  fireEvent.change(screen.getByRole("textbox", { name: "Objective or plan title" }), { target: { value: "capacity" } });
  fireEvent.click(screen.getByRole("button", { name: "Search" }));
  expect(await screen.findByRole("link", { name: "Measure capacity in a" })).toHaveAttribute("href", "/w/a/p/project-a/research/plan");
  fireEvent.change(screen.getByRole("combobox", { name: "Workspace" }), { target: { value: "b" } });
  expect(screen.queryByRole("link", { name: "Measure capacity in a" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Search" }));
  expect(await screen.findByRole("link", { name: "Measure capacity in b" })).toHaveAttribute("href", "/w/b/p/project-b/research/plan");
  expect(client.searchResearch).toHaveBeenLastCalledWith("b", "capacity", expect.any(AbortSignal));
  client.searchResearch.mockResolvedValueOnce({ items: ["a", "b"].map(workspace_id => ({
    workspace_id, workspace_name: `Workspace ${workspace_id}`, id: "same-plan", project_id: "same-project",
    project_name: "Engineering", objective: `Cross-workspace match ${workspace_id}`, revision: 1,
  })), has_more: false });
  fireEvent.change(screen.getByRole("combobox", { name: "Workspace" }), { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: "Search" }));
  expect(await screen.findByRole("link", { name: "Cross-workspace match a" })).toHaveAttribute("href", "/w/a/p/same-project/research/same-plan");
  expect(screen.getByRole("link", { name: "Cross-workspace match b" })).toHaveAttribute("href", "/w/b/p/same-project/research/same-plan");
  expect(client.searchResearch).toHaveBeenLastCalledWith(undefined, "capacity", expect.any(AbortSignal));
});

it("resets to a changed URL scope and never silently broadens an unavailable scope", async () => {
  client.listWorkspaces.mockResolvedValue({ items: [{ id: "a", name: "Workspace A", durable: true }] });
  client.searchResearch.mockClear().mockResolvedValue({ items: [], has_more: false });
  const queryClient = new QueryClient();
  const view = (workspaceId: string) => <QueryClientProvider client={queryClient}>
    <WorkspaceResearchSearch open workspaceId={workspaceId} onClose={vi.fn()} />
  </QueryClientProvider>;
  const { rerender } = render(view("a"));
  document.querySelector<HTMLDialogElement>("dialog")!.open = true;
  await screen.findByRole("option", { name: "Workspace A" });
  fireEvent.change(screen.getByRole("textbox", { name: "Objective or plan title" }), { target: { value: "capacity" } });
  fireEvent.click(screen.getByRole("button", { name: "Search" }));
  await screen.findByText(/0 matches for .*capacity/);
  expect(client.searchResearch).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole("button", { name: "Clear search" }));
  expect(screen.getByRole("textbox", { name: "Objective or plan title" })).toHaveValue("");
  expect(screen.getByRole("textbox", { name: "Objective or plan title" })).toHaveFocus();
  expect(screen.queryByRole("region", { name: "Research search results" })).toBeNull();

  rerender(view("unavailable"));
  document.querySelector<HTMLDialogElement>("dialog")!.open = true;
  expect(screen.getByRole("combobox", { name: "Workspace" })).toHaveValue("unavailable");
  expect(screen.getByRole("textbox", { name: "Objective or plan title" })).toHaveValue("");
  fireEvent.change(screen.getByRole("textbox", { name: "Objective or plan title" }), { target: { value: "capacity" } });
  expect(screen.getByRole("button", { name: "Search" })).toBeDisabled();
  expect(client.searchResearch).toHaveBeenCalledOnce();
});
