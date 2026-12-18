import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { type ReactNode, StrictMode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { SessionProvider } from "./api/session";
import { AppShell } from "./components/AppShell";
import { Login } from "./screens/Login";
import { Sample } from "./screens/Sample";

/**
 * Headless render smoke (jsdom): the signed-out gate renders the login
 * screen, and the labelled sample workspace renders end to end —
 * including the string-micros budget panel — with no API present.
 */
function wrap(node: ReactNode) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <SessionProvider>{node}</SessionProvider>
    </QueryClientProvider>,
  );
}

describe("smoke renders", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("login screen renders the dev-token sign-in", () => {
    wrap(<Login />);
    expect(screen.getByText(/sign in/i)).toBeTruthy();
  });

  it("sample workspace renders with string-micros budget figures", () => {
    wrap(<Sample />);
    expect(screen.getByText(/Sample workspace/)).toBeTruthy();
    expect(screen.getByText("Budget commitment")).toBeTruthy();
    expect(screen.getByText(/cap \$5\.00/)).toBeTruthy();
    expect(screen.getByText(/\$1\.84/)).toBeTruthy();
  });

  it("keeps history and sign out accessible from home and settings inside the drawer", async () => {
    window.history.replaceState(null, "", "/");
    const { container } = wrap(<AppShell><h1>Research home</h1></AppShell>);
    const header = within(screen.getByRole("banner"));
    const rail = within(screen.getByRole("complementary"));
    const history = rail.getByRole("link", { name: "Research history" });
    expect(history).toBeVisible();
    expect(history).toHaveAttribute("href", "/history");
    expect(rail.getByRole("button", { name: "Sign out" })).toBeEnabled();

    // jsdom does not implement the native modal methods.
    const dialog = container.querySelector<HTMLDialogElement>('dialog[aria-label="Navigation"]')!;
    dialog.showModal = () => { dialog.open = true; };
    dialog.close = () => { dialog.open = false; };
    const trigger = header.getByRole("button", { name: "Open navigation" });
    fireEvent.click(trigger);
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    const drawer = within(screen.getByRole("dialog", { name: "Navigation" }));
    expect(drawer.getByRole("link", { name: "Settings" })).toHaveAttribute("href", "/settings");
    expect(drawer.getByRole("link", { name: "Research history" })).toHaveAttribute("href", "/history");
    expect(drawer.getByRole("button", { name: "Sign out" })).toBeEnabled();
    fireEvent.click(drawer.getByRole("button", { name: "Close dialog" }));
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(rail.getByRole("button", { name: "Sign out" })).toBeVisible();
    const desktop = Object.assign(new EventTarget(), { matches: false });
    const media = vi.fn(() => desktop);
    vi.stubGlobal("matchMedia", media);
    fireEvent.click(trigger);
    expect(media).toHaveBeenCalledWith("(min-width: 700px)");
    await act(async () => {
      desktop.matches = true;
      desktop.dispatchEvent(new Event("change"));
    });
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("dialog", { name: "Navigation" })).toBeNull();
  });

  it("auto-authenticates in React StrictMode when dev local session is enabled", async () => {
    vi.stubEnv("DEV", true);
    vi.stubEnv("MODE", "development");
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url === "/_local/session" && method === "GET") {
        if (init?.signal?.aborted) {
          return Promise.reject(new DOMException("Aborted", "AbortError"));
        }
        return new Promise<Response>((resolve, reject) => {
          const timer = setTimeout(() => {
            resolve(new Response(JSON.stringify({ enabled: true }), { status: 200 }));
          }, 0);
          init?.signal?.addEventListener("abort", () => {
            clearTimeout(timer);
            reject(new DOMException("Aborted", "AbortError"));
          });
        });
      }
      if (url === "/_local/session" && method === "POST") {
        return Promise.resolve(new Response(JSON.stringify({ token: "dev-jwt-token" }), { status: 200 }));
      }
      if (url === "/api/v1/users/me") {
        return Promise.resolve(new Response(JSON.stringify({
          id: "dev-user",
          display_name: "Dev User",
          workspace_ids: [],
          workspace_roles: {},
        }), { status: 200 }));
      }
      if (url.startsWith("/api/v1/workspaces")) {
        return Promise.resolve(new Response(JSON.stringify({ items: [], next_cursor: null }), { status: 200 }));
      }
      return Promise.resolve(new Response("{}", { status: 404 }));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <StrictMode>
        <App />
      </StrictMode>,
    );

    await waitFor(() => {
      expect(screen.getAllByText(/Sign out/i).length).toBeGreaterThan(0);
    });
    expect(screen.queryByLabelText(/Bearer token/i)).toBeNull();
    expect(fetchMock.mock.calls.some(([u, i]) => {
      const headers = new Headers(i?.headers);
      return u === "/_local/session" && (i?.method ?? "GET") === "POST" && headers.get("X-Recursion-Local-Session") === "1";
    })).toBe(true);
  });
});
