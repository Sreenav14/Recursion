
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ResearchHistory } from "./ResearchHistory";

const mocks = vi.hoisted(() => ({ listResearchPlans: vi.fn(), projects: vi.fn() }));
vi.mock("../../api/session", () => ({ useSession: () => ({ client: mocks }) }));
vi.mock("../../api/queries", () => ({
  useWorkspaces: () => ({ data: { items: [{ id: "w", name: "Workspace" }] } }),
  useProjects: mocks.projects,
}));

beforeEach(() => {
  window.history.replaceState(null, "", "/history");
  mocks.listResearchPlans.mockReset().mockResolvedValue({ items: [] });
  mocks.projects.mockReset().mockReturnValue({ data: { items: [{ id: "p", name: "Project", durable: true }] } });
});
afterEach(() => { window.history.replaceState(null, "", "/"); });

function mount() {
  render(<QueryClientProvider client={new QueryClient()}><ResearchHistory /></QueryClientProvider>);
}

it("waits for explicit project scope, uses server order, and identifies plans without implying scores", async () => {
  mocks.listResearchPlans.mockClear().mockImplementation(async (_scope, cursor) => cursor === "next"
    ? { items: [{ id: "id-1", objective: "Earlier draft", revision: 1, state: "needs_input" }] }
    : { items: [
      { id: "id-3", objective: "Later plan", revision: 2, state: "plan_ready", experimental_execution_scope: { requirement: "required" } },
      { id: "id-2", objective: "Older plan", revision: 1, state: "plan_ready", superseded_by_id: "id-3", linked_campaign_id: "campaign" },
    ], next_cursor: "next" });
  mount();
  expect(screen.getByText("Choose a workspace and project to see its plans.")).toBeVisible();
  expect(mocks.listResearchPlans).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("Workspace"), { target: { value: "w" } });
  fireEvent.change(screen.getByLabelText("Project"), { target: { value: "p" } });
  expect(window.location.search).toBe("?workspace=w&project=p");
  const list = within(await screen.findByRole("list", { name: "Saved research plans" }));
  expect(list.getAllByRole("link").map(link => link.textContent)).toEqual(["Later plan", "Older plan"]);
  expect(list.getByRole("link", { name: "Later plan" })).toHaveAttribute("href", "/w/w/p/p/research/id-3");
  expect(list.getByText("Plan revision 2")).toBeVisible();
  expect(list.getByText("Experiment required")).toBeVisible();
  expect(list.getByText("Retrieval campaign linked")).toBeVisible();
  expect(list.getByText("Superseded")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Load more plans" }));
  expect(await list.findByRole("link", { name: "Earlier draft" })).toBeVisible();
  expect(mocks.listResearchPlans).toHaveBeenLastCalledWith({ workspaceId: "w", projectId: "p" }, "next", expect.anything());
});

it("keeps long repeated objectives on separate scoped links across revision pages", async () => {
  const objective = "Evaluate how the ordering changes under a fixed resource budget. ".repeat(6).trim();
  window.history.replaceState(null, "", "/history?workspace=w&project=p");
  mocks.listResearchPlans.mockImplementation(async (_scope, cursor) => cursor === "older"
    ? { items: [{ id: "previous", objective, revision: 1, state: "plan_ready", superseded_by_id: "current" }] }
    : { items: [{ id: "current", objective, revision: 2, state: "needs_input" }], next_cursor: "older" });
  mount();
  const list = within(await screen.findByRole("list", { name: "Saved research plans" }));
  expect(list.getByText("Open study")).toBeVisible();
  expect(list.getByText("Needs input")).toBeVisible();
  expect(mocks.listResearchPlans).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Load more plans" }));
  expect(await list.findByText("View revision")).toBeVisible();
  expect(list.getByText("Same objective as revision 2")).toBeVisible();
  expect(list.getAllByRole("link", { name: objective }).map(link => link.getAttribute("href")))
    .toEqual(["/w/w/p/p/research/current", "/w/w/p/p/research/previous"]);
  expect(mocks.listResearchPlans).toHaveBeenCalledTimes(2);
});

it("validates a direct saved scope and revalidates browser history changes without widening", async () => {
  window.history.replaceState(null, "", "/history?workspace=w&project=p");
  mount();
  expect(await screen.findByText("No research plans in this project yet.")).toBeVisible();
  expect(screen.getByLabelText("Workspace")).toHaveValue("w");
  expect(screen.getByLabelText("Project")).toHaveValue("p");
  mocks.listResearchPlans.mockClear();
  window.history.replaceState(null, "", "/history?workspace=w&project=hidden");
  fireEvent(window, new PopStateEvent("popstate"));
  expect(screen.getByText(/project is not available/)).toBeVisible();
  expect(mocks.listResearchPlans).not.toHaveBeenCalled();
});

it.each([
  "/history?workspace=hidden&project=p",
  "/history?project=p",
  "/history?workspace=w&workspace=hidden&project=p",
])("does not query project or plan lists for an absent or unlisted workspace %s", (path) => {
  window.history.replaceState(null, "", path);
  mount();
  expect(mocks.projects).not.toHaveBeenCalled();
  expect(mocks.listResearchPlans).not.toHaveBeenCalled();
});
