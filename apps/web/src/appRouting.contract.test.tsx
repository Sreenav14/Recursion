import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App";

const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });

function localRoute(path: string) {
  window.history.replaceState(null, "", path);
  const marker = document.createElement("meta");
  marker.name = "recursion-local-session";
  document.head.append(marker);
}

afterEach(() => {
  const [signOut] = screen.queryAllByRole("button", { name: "Sign out" });
  if (signOut) fireEvent.click(signOut);
  cleanup();
  document.querySelector('meta[name="recursion-local-session"]')?.remove();
  window.history.replaceState(null, "", "/");
  vi.unstubAllGlobals();
});

describe("app routing and transport recovery", () => {
  it("renders the public sample without opening a local session, but authenticates when leaving it", async () => {
    localRoute("/sample");
    const fetchMock = vi.fn(() => Promise.reject(new TypeError("offline")));
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);
    expect(screen.getByText("Sample workspace.")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("link", { name: /back to sign in/i }));
    expect(await screen.findByText("Could not open the local workspace.")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledExactlyOnceWith("/_local/session", expect.objectContaining({ method: "POST" }));
    expect(screen.queryByText("Sample workspace.")).not.toBeInTheDocument();
  });

  it("retries a failed read transport without retrying a rejected API response", async () => {
    localRoute("/projects");
    let catalogReads = 0;
    let removedReads = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = input.toString();
      if (url === "/_local/session") return json({ token: "retry-dev-token" });
      if (url === "/api/v1/users/me") {
        return json({ id: "retry-user", display_name: "Retry User", workspace_ids: [], workspace_roles: {} });
      }
      if (url.startsWith("/api/v1/workspaces?")) {
        if (url.includes("removed=true")) {
          removedReads++;
          return json({
            type: "about:blank", title: "Forbidden", status: 403, detail: "Removed workspace access denied",
            code: "FORBIDDEN", request_id: "retry-regression",
          }, 403);
        }
        catalogReads++;
        if (catalogReads === 1) throw new TypeError("transient connection failure");
        return json({ items: [], next_cursor: null });
      }
      return json({}, 404);
    }));

    render(<App />);
    expect(await screen.findByText("Start with a workspace", {}, { timeout: 3500 })).toBeInTheDocument();
    const removed = screen.getByText("Removed workspaces").closest("details")!;
    removed.open = true;
    fireEvent(removed, new Event("toggle"));
    await waitFor(() => expect(screen.getByText("Removed workspace access denied")).toBeInTheDocument());
    expect(catalogReads).toBe(2);
    expect(removedReads).toBe(1);
  });
});

it.each(["owner", "developer", "viewer"] as const)("keeps the project notebook and recent research scoped for a %s", async (role) => {
  const id = "project-only-plan";
  const project = "/w/w/p/p";
  localRoute(project);
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = input.toString();
    if (url === "/_local/session") return json({ token: "project-dev-token" });
    if (url === "/api/v1/users/me") return json({ id: "project-user", display_name: "Project User", workspace_ids: ["w"], workspace_roles: { w: role } });
    if (url === "/api/v1/workspaces/w") return json({ id: "w", name: "Notebook Workspace" });
    if (url === "/api/v1/workspaces/w/projects/p") return json({ id: "p", name: "Notebook Project", workspace_id: "w", durable: true, status: "active" });
    if (url.startsWith("/api/v1/workspaces/w/projects/p/research/intakes?"))
      return json({ items: [{ id, objective: "Only this project's plan", revision: 1 }], next_cursor: null });
    return json({ items: [], next_cursor: null });
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  const notebook = within(await screen.findByRole("navigation", { name: "Project notebook" }));
  expect(notebook.getByRole("link", { name: "Project overview" })).toHaveAttribute("aria-current", "page");
  const recent = within(await screen.findByRole("navigation", { name: "Recent research" }));
  expect(recent.getByRole("link", { name: "Only this project's plan" })).toHaveAttribute("href", project + "/research/" + id);
  if (role === "viewer") {
    expect(notebook.queryByRole("link", { name: "Draft in this project" })).not.toBeInTheDocument();
    return;
  }
  const next = await notebook.findByRole("link", { name: "Draft in this project" });
  expect(next).toHaveAttribute("href", project + "/research");
  fireEvent.click(next);
  await waitFor(() => expect(notebook.getByRole("link", { name: "Draft in this project" })).toHaveAttribute("aria-current", "page"));
  expect(document.title).toMatch(/^New research/);
  expect(fetchMock.mock.calls.every(([url]) => !String(url).includes("/projects/other"))).toBe(true);
});
it("does not request durable research history on a demo project", async () => {
  const projectApi = "/api/v1/workspaces/w/projects/demo";
  localRoute("/w/w/p/demo");
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = input.toString();
    if (url === "/_local/session") return json({ token: "demo-dev-token" });
    if (url === "/api/v1/users/me") return json({ id: "demo-user", display_name: "Demo User", workspace_ids: ["w"], workspace_roles: { w: "owner" } });
    if (url === "/api/v1/workspaces/w") return json({ id: "w", name: "Demo Workspace" });
    if (url === projectApi) return json({ id: "demo", name: "Demo Project", workspace_id: "w", durable: false, status: "active" });
    return json({ items: [], next_cursor: null });
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  expect(await screen.findByRole("heading", { name: "Demo Project" })).toBeVisible();
  expect(screen.queryByRole("navigation", { name: "Recent research" })).toBeNull();
  expect(fetchMock.mock.calls.some(([url]) => String(url).startsWith(projectApi + "/research/intakes"))).toBe(false);
});

it.each(["owner", "developer", "viewer"] as const)("shows write actions only for eligible projects and a %s", async (role) => {
  localRoute("/w/ledger");
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = input.toString();
    if (url === "/_local/session") return json({ token: "workspace-ledger-token" });
    if (url === "/api/v1/users/me") return json({ id: "owner", workspace_ids: ["ledger"], workspace_roles: { ledger: role } });
    if (url === "/api/v1/workspaces/ledger") return json({ id: "ledger", name: "Field notes", durable: true });
    if (url.startsWith("/api/v1/workspaces/ledger/projects?")) return json({ items: [
      { id: "open", name: "River study", status: "active", durable: true },
      { id: "previous", name: "Past study", status: "archived", durable: true },
    ] });
    return json({ items: [] });
  }));

  render(<App />);
  const projects = within(await screen.findByRole("region", { name: "Projects" }));
  expect(await projects.findByRole("link", { name: "River study" })).toHaveAttribute("href", "/w/ledger/p/open");
  if (role === "viewer") {
    expect(projects.queryByRole("link", { name: "Open research for River study" })).not.toBeInTheDocument();
    expect(projects.getByRole("link", { name: "Open project River study" })).toHaveAttribute("href", "/w/ledger/p/open");
    expect(screen.queryByRole("region", { name: "Create project" })).not.toBeInTheDocument();
  } else {
    expect(projects.getByRole("link", { name: "Open research for River study" })).toHaveAttribute("href", "/w/ledger/p/open/research");
    expect(screen.getByRole("region", { name: "Create project" })).toBeInTheDocument();
  }
  expect(projects.getByRole("link", { name: "Past study" }).closest("li")).toHaveTextContent("Archived");
  expect(projects.queryByRole("link", { name: "Open research for Past study" })).not.toBeInTheDocument();
  expect(projects.getByRole("link", { name: "Open project Past study" })).toHaveAttribute("href", "/w/ledger/p/previous");
  if (role !== "owner") {
    expect(screen.queryByRole("button", { name: "Delete workspace" })).not.toBeInTheDocument();
    return;
  }
  const dialog = document.querySelector<HTMLDialogElement>('dialog[aria-label="Delete workspace?"]')!;
  dialog.showModal = () => { dialog.open = true; };
  fireEvent.click(await screen.findByRole("button", { name: "Delete workspace" }));
  expect(within(await screen.findByRole("dialog", { name: "Delete workspace?" })).getByText(/research and files are retained/i)).toBeInTheDocument();
});

it("keeps archived project resources available and describes restore without offering new research", async () => {
  localRoute("/w/ledger/p/previous");
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = input.toString();
    if (url === "/_local/session") return json({ token: "project-ledger-token" });
    if (url === "/api/v1/users/me") return json({ id: "owner", workspace_ids: ["ledger"], workspace_roles: { ledger: "owner" } });
    if (url === "/api/v1/workspaces/ledger") return json({ id: "ledger", name: "Field notes", durable: true });
    if (url === "/api/v1/workspaces/ledger/projects/previous")
      return json({ id: "previous", name: "Past study", status: "archived", durable: true, domain: "research" });
    return json({ items: [] });
  }));

  render(<App />);
  expect(await screen.findByRole("heading", { name: "Past study" })).toBeInTheDocument();
  expect(screen.getByText("This project is archived. Its research records and files are retained.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Back to workspace" })).toHaveAttribute("href", "/w/ledger");
  expect(await screen.findByRole("button", { name: "Restore project" })).toBeInTheDocument();
  expect(within(screen.getByRole("main")).queryByRole("link", { name: "New research" })).not.toBeInTheDocument();
  expect(screen.getByRole("tab", { name: "Reports" })).toBeInTheDocument();
});


it("restores the validated History project when Browser Back returns from a saved plan", async () => {
  const prefix = "/api/v1/workspaces/history-w";
  const path = prefix + "/projects/history-p/research/intakes";
  localRoute("/history");
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = input.toString();
    if (url === "/_local/session") return json({ token: "history-back-token" });
    if (url === "/api/v1/users/me") return json({ id: "history-user", workspace_ids: ["history-w"], workspace_roles: { "history-w": "owner" } });
    if (url.startsWith("/api/v1/workspaces?")) return json({ items: [{ id: "history-w", name: "Field lab" }], next_cursor: null });
    if (url.startsWith(prefix + "/projects?")) return json({ items: [{ id: "history-p", name: "Water study", durable: true }], next_cursor: null });
    if (url.startsWith(path + "?")) return json({ items: [{ id: "saved", objective: "Retained Plan", revision: 2, state: "plan_ready" }], next_cursor: null });
    return json({ items: [], next_cursor: null });
  }));
  render(<App />);
  await screen.findByRole("option", { name: "Field lab" });
  fireEvent.change(screen.getByRole("combobox", { name: "Workspace" }), { target: { value: "history-w" } });
  await screen.findByRole("option", { name: "Water study" });
  fireEvent.change(screen.getByRole("combobox", { name: "Project" }), { target: { value: "history-p" } });
  const list = within(await screen.findByRole("list", { name: "Saved research plans" }));
  fireEvent.click(list.getByRole("link", { name: "Retained Plan" }));
  expect(window.location.pathname).toBe("/w/history-w/p/history-p/research/saved");
  window.history.back();
  const restored = within(await screen.findByRole("list", { name: "Saved research plans" }));
  expect(restored.getByRole("link", { name: "Retained Plan" })).toBeInTheDocument();
  expect(screen.getByRole("combobox", { name: "Project" })).toHaveValue("history-p");
  expect(window.location.search).toBe("?workspace=history-w&project=history-p");
});

it("links Settings workspace access to the actual project directory", async () => {
  localRoute("/settings");
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = input.toString();
    if (url === "/_local/session") return json({ token: "settings-token" });
    if (url === "/api/v1/users/me") return json({ id: "settings-user", workspace_ids: [], workspace_roles: {} });
    if (url.startsWith("/api/v1/workspaces?")) return json({ items: [], next_cursor: null });
    return json({}, 503);
  }));
  render(<App />);
  const link = await screen.findByRole("link", { name: "Open workspaces" });
  expect(link).toHaveAttribute("href", "/projects");
  expect(await screen.findByText("API readiness could not be confirmed.")).toBeInTheDocument();
  fireEvent.click(link);
  expect(await screen.findByText("Start with a workspace")).toBeInTheDocument();
  expect(window.location.pathname).toBe("/projects");
});

it("explains a workspace-create denial without changing the workspace form or permissions", async () => {
  localRoute("/projects");
  const requests = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "/_local/session") return json({ token: "workspace-create-denied" });
    if (url === "/api/v1/users/me") return json({ id: "user", workspace_ids: [], workspace_roles: {} });
    if (url.startsWith("/api/v1/workspaces?")) return json({ items: [], next_cursor: null });
    if (url === "/api/v1/workspaces" && init?.method === "POST") return json({ code: "LAB_ACTION_DISABLED" }, 403);
    return json({}, 404);
  });
  vi.stubGlobal("fetch", requests);
  render(<App />);
  const form = within(await screen.findByRole("region", { name: "Create workspace" }));
  const input = form.getByRole("textbox", { name: "Workspace name" });
  fireEvent.change(input, { target: { value: "Draft name" } });
  fireEvent.click(form.getByRole("button", { name: "Create workspace" }));
  expect(await form.findByText("Workspace creation is disabled in this local setup")).toBeInTheDocument();
  expect(form.getByText(/permission to create projects/i)).toBeInTheDocument();
  expect(input).toHaveValue("Draft name");
  expect(requests.mock.calls.filter(([path, init]) => path === "/api/v1/workspaces" && init?.method === "POST")).toHaveLength(1);
});

it("offers an unauthenticated sample after local startup fails, without retrying on navigation", async () => {
  localRoute("/projects");
  const fetchMock = vi.fn(() => Promise.reject(new TypeError("offline")));
  vi.stubGlobal("fetch", fetchMock);

  render(<App />);
  expect(await screen.findByRole("heading", { name: "Could not open the local workspace." })).toBeVisible();
  expect(screen.getByText(/check that Recursion is running/i)).toBeVisible();
  expect(screen.getByRole("button", { name: "Try again" })).toBeEnabled();
  fireEvent.click(screen.getByRole("link", { name: "View sample workspace" }));
  expect(await screen.findByText("Sample workspace.")).toBeVisible();
  expect(window.location.pathname).toBe("/sample");
  expect(fetchMock).toHaveBeenCalledExactlyOnceWith("/_local/session", expect.objectContaining({ method: "POST" }));
});

it.each(["owner", "viewer"] as const)("focuses the available New research destination for a %s", async role => {
  localRoute("/projects");
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = input.toString();
    if (url === "/_local/session") return json({ token: "focus-test-token" });
    if (url === "/api/v1/users/me") return json({ id: "researcher", workspace_ids: ["w"], workspace_roles: { w: role } });
    return json({ items: [{ id: "w", name: "Research workspace" }], next_cursor: null });
  }));
  render(<App />);
  const start = await screen.findByRole("link", { name: "New research" });
  await screen.findByRole("link", { name: "Open Research workspace" });
  start.focus();
  fireEvent.click(start);
  const destination = role === "owner"
    ? await screen.findByRole("textbox", { name: "Research objective" })
    : await screen.findByText(/you have read-only access/i);
  expect(destination).toHaveFocus();
  fireEvent.click(screen.getByRole("link", { name: "Projects" }));
  fireEvent.click(screen.getByRole("link", { name: "Home" }));
  expect(document.activeElement?.id).not.toBe(destination.id);

});
