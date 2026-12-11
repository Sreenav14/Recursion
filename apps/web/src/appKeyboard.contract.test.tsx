import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "./App";

const json = (value: unknown) => new Response(JSON.stringify(value), {
  headers: { "Content-Type": "application/json" },
});

beforeEach(() => {
  const local = document.createElement("meta");
  local.name = "recursion-local-session";
  document.head.append(local);
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = input.toString();
    if (url === "/_local/session") return json({ token: "hotkey-test-token" });
    if (url === "/api/v1/users/me") return json({ id: "user", display_name: "User", workspace_ids: [], workspace_roles: {} });
    return json({ items: [], next_cursor: null });
  }));
});
afterEach(() => {
  const signOut = screen.queryAllByRole("button", { name: "Sign out" })[0];
  if (signOut) fireEvent.click(signOut);
  cleanup();
  document.querySelector('meta[name="recursion-local-session"]')?.remove();
  window.history.replaceState(null, "", "/");
  vi.unstubAllGlobals();
});

it("reserves only the advertised modified shortcut for global search", async () => {
  window.history.replaceState(null, "", "/settings");
  render(<App />);
  const trigger = await screen.findByRole("button", { name: "Search research plans" });
  const dialog = document.querySelector<HTMLDialogElement>('dialog[aria-label="Search research plans"]')!;
  dialog.showModal = () => { dialog.open = true; };
  dialog.close = () => { dialog.open = false; };
  expect(fireEvent.keyDown(document.body, { key: "k", ctrlKey: true })).toBe(true);
  expect(fireEvent.keyDown(document.body, { key: "k", metaKey: true, altKey: true, shiftKey: true })).toBe(true);
  expect(fireEvent.keyDown(document.body, { key: "k", ctrlKey: true, shiftKey: true, isComposing: true })).toBe(true);
  expect(fireEvent.keyDown(document.body, { key: "k", ctrlKey: true, shiftKey: true, repeat: true })).toBe(true);
  expect(dialog.open).toBe(false);
  expect(trigger).toHaveAttribute("aria-keyshortcuts", "Control+Shift+K Meta+Shift+K");
  expect(fireEvent.keyDown(document.body, { key: "K", ctrlKey: true, shiftKey: true })).toBe(false);
  const search = await screen.findByRole("dialog", { name: "Search research plans" });
  const input = within(search).getByRole("textbox", { name: "Objective or plan title" });
  expect(input).toHaveFocus();
  expect(fireEvent.keyDown(input, { key: "K", metaKey: true, shiftKey: true })).toBe(true);
});

it("moves focus to the missing route heading and offers a project-directory recovery", async () => {
  window.history.replaceState(null, "", "/not-a-route");
  render(<App />);
  expect(await screen.findByRole("heading", { name: "Page not found" })).toHaveFocus();
  expect(screen.getByRole("link", { name: "Open Projects" })).toHaveAttribute("href", "/projects");
});
