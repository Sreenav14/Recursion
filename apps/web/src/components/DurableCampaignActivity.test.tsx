import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { ApiError } from "../lib/problem";
import { DurableCampaignActivity } from "./DurableCampaignActivity";

const campaignActivity = vi.hoisted(() => vi.fn());
vi.mock("../api/session", () => ({ useSession: () => ({ client: { campaignActivity } }) }));

it("keeps recorded findings visible and allows retry when the next page fails", async () => {
  campaignActivity
    .mockResolvedValueOnce({
      items: [{ id: "one", title: "Stored finding", body: "Existing evidence", kind: "verified" }],
      next_cursor: "next",
    })
    .mockRejectedValueOnce(new Error("Could not fetch another page"))
    .mockResolvedValueOnce({
      items: [{ id: "two", title: "Recovered finding", body: "More evidence", kind: "verified" }],
      next_cursor: null,
    });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={queryClient}>
    <DurableCampaignActivity scope={{ workspaceId: "w", projectId: "p", campaignId: "c" }} live={false} section="findings" />
  </QueryClientProvider>);
  expect(await screen.findByText("Stored finding")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Load more activity" }));
  expect(await screen.findByText("Could not fetch another page")).toBeVisible();
  expect(screen.getByText("Stored finding")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Load more activity" }));
  expect(await screen.findByText("Recovered finding")).toBeVisible();
  expect(screen.queryByText("Could not fetch another page")).not.toBeInTheDocument();
});

it("hides cached findings when authorization is denied", async () => {
  campaignActivity
    .mockResolvedValueOnce({
      items: [{ id: "one", title: "Previously visible", body: "Scoped evidence", kind: "verified" }],
      next_cursor: "next",
    })
    .mockRejectedValueOnce(new ApiError({
      type: "about:blank", title: "Forbidden", status: 403, detail: "Access denied", code: "FORBIDDEN", request_id: "denied",
    }));
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={queryClient}>
    <DurableCampaignActivity scope={{ workspaceId: "w", projectId: "p", campaignId: "c" }} live={false} section="findings" />
  </QueryClientProvider>);
  expect(await screen.findByText("Previously visible")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Load more activity" }));
  expect(await screen.findByText("Access denied")).toBeVisible();
  expect(screen.queryByText("Previously visible")).not.toBeInTheDocument();
});
