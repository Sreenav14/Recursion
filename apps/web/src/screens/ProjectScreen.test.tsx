import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ProjectScreen } from "./ProjectScreen";

const state = vi.hoisted(() => ({
  role: "owner",
  status: "active",
  patchProject: vi.fn(),
}));
vi.mock("../api/session", () => ({ useSession: () => ({ client: { patchProject: state.patchProject } }) }));
vi.mock("../api/queries", () => ({
  useMe: () => ({ data: { workspace_roles: { w: state.role } } }),
  useProject: () => ({ data: { id: "p", name: "Test project", status: state.status, durable: false } }),
  refreshAfterMutation: vi.fn(),
}));
vi.mock("./project/CampaignsTab", () => ({ CampaignsTab: () => null }));

function showProject() {
  render(<QueryClientProvider client={new QueryClient()}>
    <ProjectScreen scope={{ workspaceId: "w", projectId: "p" }} />
  </QueryClientProvider>);
}

beforeEach(() => {
  Object.defineProperties(HTMLDialogElement.prototype, {
    showModal: { configurable: true, value(this: HTMLDialogElement) { this.open = true; } },
    close: { configurable: true, value(this: HTMLDialogElement) { this.open = false; } },
  });
  state.role = "owner";
  state.status = "active";
  state.patchProject.mockReset().mockResolvedValue({ id: "p", name: "Test project", status: "archived" });
});

afterEach(() => {
  Reflect.deleteProperty(HTMLDialogElement.prototype, "showModal");
  Reflect.deleteProperty(HTMLDialogElement.prototype, "close");
});

it("shows Archive project in the header without archiving until confirmed", async () => {
  showProject();
  const header = screen.getByRole("heading", { name: "Test project" }).closest("header")!;
  fireEvent.click(within(header).getByRole("button", { name: "Archive project" }));
  const dialog = screen.getByRole("dialog", { name: "Archive project?" });
  expect(within(dialog).getByText(/research and files are kept/i)).toBeVisible();
  expect(state.patchProject).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole("button", { name: "No, keep project" }));
  expect(state.patchProject).not.toHaveBeenCalled();
  fireEvent.click(within(header).getByRole("button", { name: "Archive project" }));
  fireEvent.click(screen.getByRole("button", { name: "Yes, archive" }));
  await waitFor(() => expect(state.patchProject).toHaveBeenCalledExactlyOnceWith(
    { workspaceId: "w", projectId: "p" }, { status: "archived" },
  ));
});

it.each(["developer", "viewer"])("does not show Archive project to a %s", role => {
  state.role = role;
  showProject();
  expect(screen.queryByRole("button", { name: "Archive project" })).not.toBeInTheDocument();
});

it("shows Restore project instead for an archived project", () => {
  state.status = "archived";
  showProject();
  expect(screen.queryByRole("button", { name: "Archive project" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Restore project" })).toBeVisible();
});