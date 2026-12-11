import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { networkProblem } from "../lib/problem";
import { SettingsScreen } from "./Settings";

const hooks = vi.hoisted(() => ({ useHealth: vi.fn(), useMe: vi.fn(), signOut: vi.fn() }));
vi.mock("../api/queries", () => hooks);
vi.mock("../api/session", () => ({ useSession: () => ({ signOut: hooks.signOut }) }));

it("shows connection readiness separately from a failed session check", () => {
  const refetchSession = vi.fn();
  const refetchHealth = vi.fn();
  hooks.useMe.mockReturnValue({ isError: true, error: networkProblem("Session unavailable"), refetch: refetchSession });
  hooks.useHealth.mockReturnValue({ isError: true, data: true, refetch: refetchHealth });
  render(<SettingsScreen />);
  const connection = within(screen.getByRole("region", { name: "Connection" }));
  expect(connection.getByRole("status")).toHaveTextContent("API readiness could not be confirmed");
  fireEvent.click(connection.getByRole("button", { name: "Check connection" }));
  expect(refetchHealth).toHaveBeenCalledOnce();
  expect(refetchSession).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Retry session check" }));
  expect(refetchSession).toHaveBeenCalledOnce();
  expect(hooks.signOut).not.toHaveBeenCalled();
});
