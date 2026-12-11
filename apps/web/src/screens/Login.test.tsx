import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { Login } from "./Login";

const mocks = vi.hoisted(() => ({
  useHealth: vi.fn(), signIn: vi.fn(), clearNotice: vi.fn(), refetch: vi.fn(),
}));
vi.mock("../api/queries", () => ({ useHealth: mocks.useHealth }));
vi.mock("../api/session", () => ({
  useSession: () => ({ signIn: mocks.signIn, notice: null, clearNotice: mocks.clearNotice }),
}));

beforeEach(() => {
  vi.resetAllMocks();
  mocks.useHealth.mockReturnValue({ data: true, isFetching: false, refetch: mocks.refetch });
});

it("masks the local token and offers the public sample without submitting", () => {
  render(<Login />);
  const token = screen.getByLabelText("Development bearer token");
  expect(token).toHaveAttribute("type", "password");
  expect(token).toHaveAccessibleDescription(/held in memory/i);
  expect(screen.getByRole("link", { name: "View sample workspace" })).toHaveAttribute("href", "/sample");
  fireEvent.submit(token.closest("form")!);
  expect(mocks.signIn).not.toHaveBeenCalled();
});

it("checks readiness again after a transport failure without trying sign-in", () => {
  mocks.useHealth.mockReturnValue({ isError: true, isFetching: false, refetch: mocks.refetch });
  const { rerender } = render(<Login />);
  expect(screen.getByRole("status")).toHaveTextContent("The local API is not ready");
  fireEvent.click(screen.getByRole("button", { name: "Check connection" }));
  expect(mocks.refetch).toHaveBeenCalledOnce();
  expect(mocks.signIn).not.toHaveBeenCalled();
  mocks.useHealth.mockReturnValue({ data: true, isFetching: false, refetch: mocks.refetch });
  rerender(<Login />);
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});

it("allows one submission per pending attempt and clears a past error on edit", async () => {
  let reject!: (reason: Error) => void;
  mocks.signIn.mockReturnValue(new Promise((_, fail) => { reject = fail; }));
  render(<Login />);
  const token = screen.getByLabelText("Development bearer token");
  fireEvent.change(token, { target: { value: "  demo-token  " } });
  const form = token.closest("form")!;
  act(() => {
    fireEvent.submit(form);
    fireEvent.submit(form);
  });
  expect(mocks.signIn).toHaveBeenCalledExactlyOnceWith("demo-token");
  expect(screen.getByRole("status")).toHaveTextContent("Verifying your token");
  expect(form).toHaveAttribute("aria-busy", "true");
  await act(async () => { reject(new Error("Sign-in verification failed")); });
  expect(screen.getByRole("alert")).toHaveTextContent("Sign-in verification failed");
  expect(screen.getByRole("button", { name: "Sign in" })).toBeEnabled();
  fireEvent.change(token, { target: { value: "different-token" } });
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});
