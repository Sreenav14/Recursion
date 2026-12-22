import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "./client";
import type { ResearchPlan } from "../lib/research";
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

it("gives objective interpretation time for the planner without extending other requests", async () => {
  const calls = stubFetch({});
  const deadline = vi.spyOn(AbortSignal, "timeout");
  try {
    const client = new ApiClient("dev-token");
    await client.interpretObjective(scope, {
      objective: "Explain the infinitude of primes.", constraints: [], requested_method: "auto",
      draft_code: false, require_experiment: false,
    }, "one-approved-preview");
    await client.healthReady();
    expect(deadline.mock.calls.map(([ms]) => ms)).toEqual([75_000, 30_000]);
    expect(calls[0]?.url).toBe("/api/v1/workspaces/w1/projects/p1/research/objective-interpretation");
    expect(calls[0]?.headers.get("Idempotency-Key")).toBe("one-approved-preview");
  } finally {
    deadline.mockRestore();
  }
});

it("sends a metered approval with the exact cap shown in the preview dialog", async () => {
  const calls = stubFetch({});
  const client = new ApiClient("dev-token");
  await client.interpretObjective(scope, {
    objective: "Forecast demand.", constraints: [], requested_method: "auto",
    draft_code: false, require_experiment: false,
  }, "approval", true, 3500);
  expect(JSON.parse(calls[0]?.body ?? "{}")).toMatchObject({ accept_metered_usage: true, approved_max_output_tokens: 3500 });
});

it("checks a paid preview only on the non-dispatching replay endpoint with original authorization bytes", async () => {
  const calls = stubFetch({});
  const client = new ApiClient("dev-token");
  const input = { objective: "Forecast demand.", constraints: [], requested_method: "auto" as const, draft_code: false, require_experiment: false };
  await client.interpretObjective(scope, input, "original", true, 3500);
  await client.interpretObjective(scope, input, "original", true, 3500, true);
  expect(calls[1]?.url).toBe("/api/v1/workspaces/w1/projects/p1/research/objective-interpretation/replay");
  expect(calls[1]?.body).toBe(calls[0]?.body);
  expect(calls[1]?.headers.get("Idempotency-Key")).toBe("original");
});

it("binds prepared evaluation inputs with a revision PATCH, not interpretation or approval", async () => {
  const calls = stubFetch({});
  const client = new ApiClient("dev-token");
  await client.reviseResearchPlan(scope, { id: "plan", plan_sha256: "current-sha" } as Parameters<ApiClient["reviseResearchPlan"]>[1],
    "Same objective", "attach-key", "same-snapshot", false,
    { dataset_version_id: "dataset-version", reference_baseline_artifact_id: "baseline-version" });
  expect(calls).toHaveLength(1);
  expect(calls[0]?.url).toBe("/api/v1/workspaces/w1/projects/p1/research/intakes/plan");
  expect(JSON.parse(calls[0]?.body ?? "{}")).toEqual({ objective: "Same objective", plan_sha256: "current-sha",
    snapshot_id: "same-snapshot", dataset_version_id: "dataset-version", reference_baseline_artifact_id: "baseline-version" });
});

it("uses the scoped recoverable workspace lifecycle endpoint", async () => {
  const calls = stubFetch(null);
  const client = new ApiClient("dev-token");
  await client.changeWorkspaceLifecycle("workspace id", "remove");
  await client.listWorkspaces(undefined, true);
  await client.changeWorkspaceLifecycle("workspace id", "restore");
  expect(calls.map(call => [call.method, call.url, call.body])).toEqual([
    ["PATCH", "/api/v1/workspaces/workspace%20id/lifecycle", '{"action":"remove"}'],
    ["GET", "/api/v1/workspaces?limit=100&removed=true", null],
    ["PATCH", "/api/v1/workspaces/workspace%20id/lifecycle", '{"action":"restore"}'],
  ]);
  expect(calls[0]!.headers.get("Authorization")).toBe("Bearer dev-token");
});

it.each([
  [403, "LAB_SCOPE_DENIED", "Action unavailable in this local setup"],
  [403, "PROJECT_HISTORY_READ_ONLY", "Existing project is read-only"],
  [403, "LAB_ACTION_DISABLED", "Action not available in this lab"],
  [403, "WORKSPACE_KNOWLEDGE_UNAVAILABLE", "Document ingestion is not enabled"],
  [403, "WORKSPACE_EXECUTION_UNAVAILABLE", "Sandbox execution is not enabled"],
  [422, "OFFLINE_INVESTIGATION_REQUIRED", "This plan cannot run offline"],
  [422, "BUNDLED_FIXTURE_APPROVAL_REQUIRED", "Bundled experiment unavailable"],
  [422, "LAB_BUDGET_REQUIRED", "Check the research budget"],
])("reports a lab rejection (%s, %s) without calling it a network error", async (status, code, title) => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ code }), { status })));
  await expect(new ApiClient("dev-token").changeWorkspaceLifecycle("workspace id", "remove"))
    .rejects.toMatchObject({ problem: { code, title, status } });
});

it("preserves the scoped reference-staging denial instead of reporting a bare HTTP error", async () => {
  const problem = {
    type: "about:blank", title: "Reference staging unavailable", status: 403,
    detail: "Generated references may be saved only in the approved active project.",
    code: "REFERENCE_STAGING_UNAVAILABLE", request_id: "unknown",
  };
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(problem), { status: 403 })));
  await expect(new ApiClient("dev-token").publishReferenceWorkspace(scope, "plan", "a".repeat(64), "exact"))
    .rejects.toMatchObject({ problem });
});

describe("scoped research intake", () => {
  it("sends the original archive bytes with authentication and ZIP content type", async () => {
    const archive = new File(["archive fixture"], "source.zip", { type: "application/zip" });
    const fetch = vi.fn(async (_url: string, _init: RequestInit) =>
      new Response(JSON.stringify({ id: "snapshot-id" }), { status: 201 }));
    vi.stubGlobal("fetch", fetch);
    const result = await new ApiClient("dev-token").uploadRepository(scope, archive);
    const [url, init] = fetch.mock.calls[0]!;
    expect(result.id).toBe("snapshot-id");
    expect(url).toBe("/api/v1/workspaces/w1/projects/p1/research/repositories");
    expect(init.method).toBe("POST");
    expect(init.body).toBe(archive);
    expect(new Headers(init.headers).get("Content-Type")).toBe("application/zip");
    expect(new Headers(init.headers).get("Authorization")).toBe("Bearer dev-token");
  });

  it("posts only the pinned workspace hash to the scoped existing run execution action", async () => {
    const workspaceSha = "b".repeat(64);
    const response = { restricted_execution: { status: "queued", workspace_version_sha256: workspaceSha } };
    const calls = stubFetch(response);
    const result = await new ApiClient("dev-token").startResearchExecution(scope, "plan revision", workspaceSha);
    expect(result.restricted_execution).toEqual(response.restricted_execution);
    expect(calls).toHaveLength(1);
    expect(calls[0]!.url).toBe("/api/v1/workspaces/w1/projects/p1/research/intakes/plan%20revision/run/execution");
    expect(calls[0]!.method).toBe("POST");
    expect(JSON.parse(calls[0]!.body!)).toEqual({ workspace_version_sha256: workspaceSha });
    expect(calls[0]!.headers.get("Authorization")).toBe("Bearer dev-token");
    expect(calls[0]!.headers.get("Content-Type")).toBe("application/json");
  });
  it("sends automatic restricted execution consent only when explicitly requested", async () => {
    const calls = stubFetch({ id: "run" });
    const client = new ApiClient("dev-token");
    const plan: ResearchPlan = {
      id: "plan", revision: 1, domain: "greenfield_engineering", objective: "Design inventory decisions",
      plan_sha256: "a".repeat(64), snapshot_id: null, scope: [], findings: [], hypothesis: null,
      next_action: "Review", state: "plan_ready", generate_workspace: true,
    };
    await client.approveResearchPlan(scope, plan, "verified_free");
    await client.approveResearchPlan(scope, plan, "verified_free", undefined, false, true);
    expect(calls.map(call => call.url)).toEqual(
      Array(2).fill("/api/v1/workspaces/w1/projects/p1/research/intakes/plan/approve"),
    );
    expect(JSON.parse(calls[0]!.body!)).not.toHaveProperty("automatic_restricted_execution");
    expect(JSON.parse(calls[1]!.body!)).toHaveProperty("automatic_restricted_execution", true);
  });
  it("binds the idempotency key to the objective request and scopes plan history", async () => {
    const calls = stubFetch({ id: "plan" });
    const client = new ApiClient("dev-token");
    const input = { objective: "Improve export", domain: "repository" as const, snapshot_id: "snapshot-id" };
    await client.createResearchPlan(scope, input, "plan-key");
    await client.listResearchPlans(scope, "next");
    expect(calls[0]!.url).toBe("/api/v1/workspaces/w1/projects/p1/research/intakes");
    expect(calls[0]!.headers.get("Idempotency-Key")).toBe("plan-key");
    expect(JSON.parse(calls[0]!.body!)).toEqual(input);
    expect(calls[1]!.url).toBe("/api/v1/workspaces/w1/projects/p1/research/intakes?limit=10&cursor=next");
  });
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

it("keeps the HTTP status when a gateway returns an unstructured rejection", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response("Not found", {
    status: 404, headers: { "x-request-id": "gateway-id" },
  })));
  await expect(new ApiClient("dev-token").getProject(scope)).rejects.toMatchObject({
    status: 404, problem: { code: "HTTP_ERROR", request_id: "gateway-id" },
  });
});

it("preserves status when a file download is explicitly denied", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response("Denied", { status: 403 })));
  await expect(new ApiClient("dev-token").downloadArtifact(scope, "artifact")).rejects.toMatchObject({
    status: 403, problem: { code: "HTTP_ERROR" },
  });
});
