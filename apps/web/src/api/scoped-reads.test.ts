import { describe, expect, it, vi } from "vitest";
import type { ApiClient } from "./client";
import { campaignsAcrossWorkspaces, listInboxApprovals } from "./queries";
import { ApiError } from "../lib/problem";

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { resolve, promise };
}

function page<T>(items: T[], next_cursor: string | null = null) {
  return { items, next_cursor };
}

function denied(status: number) {
  return new ApiError({ type: "about:blank", title: "Scope unavailable", status, detail: "Scope unavailable", code: "test", request_id: "test" });
}

function campaigns(ids: string[]): Parameters<typeof listInboxApprovals>[1] {
  return ids.map((id) => ({
    scope: { workspaceId: "workspace", projectId: "project", campaignId: id },
    campaign: {
      id, workspace_id: "workspace", project_id: "project", objective: id, hypothesis: "",
      status: "draft", outcome: null, frozen: false, candidate_limit: 1,
      budget_limit_micros: "0", minimum_gain: 0, row_version: "1", event_sequence: 0,
    },
  }));
}

describe("scoped campaign and Inbox reads", () => {
  it("overlaps three projects, bounds in-flight reads, and preserves cursor and project ordering", async () => {
    const first = deferred<ReturnType<typeof page<{ id: string }>>>();
    const second = deferred<ReturnType<typeof page<{ id: string }>>>();
    const third = deferred<ReturnType<typeof page<{ id: string }>>>();
    const started = deferred<void>();
    const listProjects = vi.fn().mockResolvedValueOnce(page([{ id: "one" }, { id: "two" }], "more")).mockResolvedValueOnce(page([{ id: "three" }, { id: "four" }]));
    const listCampaigns = vi.fn()
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise)
      .mockImplementationOnce(() => { started.resolve(); return third.promise; })
      .mockResolvedValueOnce(page([{ id: "first-page-2" }]))
      .mockResolvedValueOnce(page([{ id: "fourth" }]));
    const promise = campaignsAcrossWorkspaces({ listProjects, listCampaigns } as unknown as ApiClient, ["workspace"]);
    await started.promise;
    expect(listCampaigns).toHaveBeenCalledTimes(3);
    expect(listProjects).toHaveBeenLastCalledWith("workspace", { limit: 100, cursor: "more" }, undefined);
    third.resolve(page([{ id: "third" }]));
    second.resolve(page([{ id: "second" }]));
    first.resolve(page([{ id: "first" }], "next"));
    const campaigns = await promise;
    expect(listCampaigns.mock.calls.map(([scope, p]) => [scope.projectId, p.cursor])).toEqual([
      ["one", undefined], ["two", undefined], ["three", undefined], ["one", "next"], ["four", undefined],
    ]);
    expect(campaigns.map(({ campaign }) => campaign.id)).toEqual(["first", "first-page-2", "second", "third", "fourth"]);
  });

  it("retains workspace 404 skipping but surfaces a project campaign denial", async () => {
    const listProjects = vi.fn().mockRejectedValueOnce(denied(404)).mockResolvedValueOnce(page([{ id: "project" }]));
    const listCampaigns = vi.fn().mockRejectedValue(denied(403));
    await expect(campaignsAcrossWorkspaces({ listProjects, listCampaigns } as unknown as ApiClient, ["gone", "present"])).rejects.toMatchObject({ status: 403 });
    expect(listCampaigns).toHaveBeenCalledExactlyOnceWith({ workspaceId: "present", projectId: "project" }, { limit: 100, cursor: undefined }, undefined);
  });

  it("limits approval reads to three and skips a missing campaign while sorting by expiry", async () => {
    const held = deferred<ReturnType<typeof page<{ expires_at: string }>>>();
    const listBudgetApprovals = vi.fn()
      .mockReturnValueOnce(held.promise)
      .mockRejectedValueOnce(denied(404))
      .mockResolvedValueOnce(page([{ expires_at: "2099-04-01" }]))
      .mockResolvedValueOnce(page([{ expires_at: "2099-01-01" }]));
    const entries = campaigns(["one", "two", "three", "four"]);
    const promise = listInboxApprovals({ listBudgetApprovals } as unknown as ApiClient, entries);
    expect(listBudgetApprovals).toHaveBeenCalledTimes(3);
    held.resolve(page([{ expires_at: "2099-03-01" }]));
    expect((await promise).map(({ scope }) => scope.campaignId)).toEqual(["four", "one", "three"]);
    expect(listBudgetApprovals).toHaveBeenCalledTimes(4);
  });

  it("passes cancellation to in-flight approval reads and does not start another batch", async () => {
    const controller = new AbortController();
    const held = deferred<ReturnType<typeof page<never>>>();
    const listBudgetApprovals = vi.fn().mockReturnValue(held.promise);
    const entries = campaigns(["one", "two", "three", "four"]);
    const promise = listInboxApprovals({ listBudgetApprovals } as unknown as ApiClient, entries, controller.signal);
    expect(listBudgetApprovals).toHaveBeenCalledTimes(3);
    expect(listBudgetApprovals.mock.calls.every(([, , signal]) => signal === controller.signal)).toBe(true);
    controller.abort();
    held.resolve(page([]));
    await expect(promise).rejects.toMatchObject({ name: "AbortError" });
    expect(listBudgetApprovals).toHaveBeenCalledTimes(3);
  });
});
