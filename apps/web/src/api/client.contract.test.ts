import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "./client";
import type { CampaignScope, FreezeRequestInput } from "../lib/types";

/**
 * Contract test against the committed snapshot (docs/api/openapi.json)
 * and the real API shapes (src/research/api): the client's request
 * builders must produce exactly the headers the command gate requires
 * (C-3), and money/row_version must round-trip as decimal STRINGS.
 */

const scope: CampaignScope = { workspaceId: "w1", projectId: "p1", campaignId: "c1" };

const campaignViewJson = {
  id: "c1",
  workspace_id: "w1",
  project_id: "p1",
  objective: "Improve recall",
  hypothesis: "b < 0.75 helps",
  status: "draft",
  outcome: null,
  frozen: false,
  candidate_limit: 10,
  budget_limit_micros: "5000000",
  minimum_gain: 0.05,
  row_version: "7",
  event_sequence: 3,
};

interface Captured {
  url: string;
  method: string;
  headers: Headers;
  body: string | null;
}

function stubFetch(responseBody: unknown, headers: Record<string, string> = {}): Captured[] {
  const calls: Captured[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit) => {
      calls.push({
        url,
        method: init.method ?? "GET",
        headers: new Headers(init.headers),
        body: typeof init.body === "string" ? init.body : null,
      });
      return new Response(JSON.stringify(responseBody), {
        status: 200,
        headers: { "Content-Type": "application/json", ...headers },
      });
    }),
  );
  return calls;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("campaign command gate headers (C-3)", () => {
  it("scopes draft cancellation and sends its current control version", async () => {
    const calls = stubFetch({ status: "cancelled", control_version: "8" });
    const client = new ApiClient("dev-token");
    expect((await client.changeDraftResearch(scope, "cancel", "7", "cancel-req")).status).toBe("cancelled");
    expect(calls[0]!.url).toBe("/api/v1/workspaces/w1/projects/p1/campaigns/c1/research-rounds");
    expect(calls[0]!.headers.get("If-Match")).toBe('"7"');
    expect(calls[0]!.headers.get("Idempotency-Key")).toBe("cancel-req");
    expect(JSON.parse(calls[0]!.body!)).toEqual({ action: "cancel" });
  });

  it("sends Idempotency-Key and a quoted decimal-string If-Match", async () => {
    const calls = stubFetch(campaignViewJson);
    const client = new ApiClient("dev-token");
    await client.command(scope, "start", { ifMatch: "7", idempotencyKey: "key-123" });
    expect(calls).toHaveLength(1);
    expect(calls[0]!.url).toBe("/api/v1/workspaces/w1/projects/p1/campaigns/c1/start");
    expect(calls[0]!.method).toBe("POST");
    expect(calls[0]!.headers.get("Idempotency-Key")).toBe("key-123");
    // row_version is a decimal string on the wire; the ETag is its quoted form.
    expect(calls[0]!.headers.get("If-Match")).toBe('"7"');
    expect(calls[0]!.body).toBeNull();
  });

  it("freeze carries the FreezeRequest JSON body", async () => {
    const calls = stubFetch({ ...campaignViewJson, frozen: true });
    const client = new ApiClient("dev-token");
    const body: FreezeRequestInput = {
      documents: { d1: "text" },
      validation_queries: { v1: "q" },
      holdout_queries: { h1: "q" },
      validation_labels: { v1: ["d1"] },
      holdout_labels: { h1: ["d1"] },
      candidates: [{ chunk_size: 512, chunk_overlap: 64, retrieval_mode: "bm25", bm25_b: 0.75 }],
    };
    await client.command(scope, "freeze", { ifMatch: "7", idempotencyKey: "k", body });
    expect(calls[0]!.url).toContain("/freeze");
    expect(calls[0]!.headers.get("Content-Type")).toBe("application/json");
    expect(JSON.parse(calls[0]!.body!)).toEqual(body);
  });

  it("pause/resume/cancel hit their own routes with the same gate headers", async () => {
    const calls = stubFetch(campaignViewJson);
    const client = new ApiClient("dev-token");
    for (const command of ["pause", "resume", "cancel"] as const) {
      await client.command(scope, command, { ifMatch: "9", idempotencyKey: `k-${command}` });
    }
    expect(calls.map((c) => c.url.split("/").pop())).toEqual(["pause", "resume", "cancel"]);
    for (const call of calls) {
      expect(call.headers.get("If-Match")).toBe('"9"');
      expect(call.headers.get("Idempotency-Key")).toMatch(/^k-/);
    }
  });
});

describe("string-typed money and versions", () => {
  it("create sends budget_limit_micros as a JSON number per the request schema", async () => {
    const calls = stubFetch(campaignViewJson);
    const client = new ApiClient("dev-token");
    await client.createCampaign(
      { workspaceId: "w1", projectId: "p1" },
      {
        objective: "o",
        hypothesis: "h",
        candidate_limit: 10,
        budget_limit_micros: 5_000_000,
        minimum_gain: 0.05,
      },
      "create-key",
    );
    const sent = JSON.parse(calls[0]!.body!);
    expect(typeof sent.budget_limit_micros).toBe("number");
    expect(sent.budget_limit_micros).toBe(5_000_000);
    expect(calls[0]!.headers.get("Idempotency-Key")).toBe("create-key");
  });

  it("response view keeps budget_limit_micros and row_version as strings", async () => {
    stubFetch(campaignViewJson, { ETag: '"7"' });
    const client = new ApiClient("dev-token");
    const { view, etag } = await client.getCampaign(scope);
    expect(typeof view.budget_limit_micros).toBe("string");
    expect(view.budget_limit_micros).toBe("5000000");
    expect(typeof view.row_version).toBe("string");
    expect(view.row_version).toBe("7");
    expect(etag).toBe('"7"');
  });

  it("PATCH sends If-Match only — no Idempotency-Key (api/app.py)", async () => {
    const calls = stubFetch({ ...campaignViewJson, row_version: "8" });
    const client = new ApiClient("dev-token");
    await client.patchCampaign(scope, { objective: "new" }, "7");
    expect(calls[0]!.method).toBe("PATCH");
    expect(calls[0]!.headers.get("If-Match")).toBe('"7"');
    expect(calls[0]!.headers.get("Idempotency-Key")).toBeNull();
    expect(JSON.parse(calls[0]!.body!)).toEqual({ objective: "new" });
  });

  it("list uses keyset pagination params", async () => {
    const calls = stubFetch({ items: [], next_cursor: null });
    const client = new ApiClient("dev-token");
    await client.listCampaigns({ workspaceId: "w1", projectId: "p1" }, { limit: 25, cursor: "abc" });
    expect(calls[0]!.url).toBe("/api/v1/workspaces/w1/projects/p1/campaigns?limit=25&cursor=abc");
  });
});
