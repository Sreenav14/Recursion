import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { EventStreamPanel } from "./EventStreamPanel";

it.each([
  ["connecting", "Connecting to campaign activity."],
  ["disconnected", "Reconnecting automatically."],
  ["live", "Connected. Checking for updates"],
] as const)("describes a stale %s stream without inventing status", (state, message) => {
  render(<EventStreamPanel events={[]} state={state} stale lastConfirmedStatus={null} />);
  expect(screen.getByRole("status")).toHaveTextContent(message);
  expect(screen.queryByText(/Last recorded status/)).not.toBeInTheDocument();
});

it.each([["running", true], ["paused", false]] as const)("dates %s only when confirmed by the latest transition", (status, matches) => {
  const created_at = "2026-12-18T00:00:00Z";
  render(<EventStreamPanel events={[{ sequence: 1, event_type: "status_changed", campaign_id: "test", status: "running", payload: {}, created_at }]} state="disconnected" stale lastConfirmedStatus={status} />);
  const notice = screen.getByRole("status");
  expect(notice).toHaveTextContent(status);
  expect(notice.querySelector("time")?.dateTime ?? null).toBe(matches ? created_at : null);
});
