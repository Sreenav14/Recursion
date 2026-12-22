import { ApiError, isProblem, networkProblem } from "../lib/problem";
import type { ObjectiveInterpretation, ObjectiveInterpretationInput, ObjectiveModelBudget, PythonPlanReview, RepositorySnapshot, RepositoryUpload, ResearchCapabilities, ResearchIntakeInput, ResearchLaneEvent, ResearchMemory, ResearchPlan, ResearchRun, ResearchRunAction, ResearchSearchResults, ResearchSource } from "../lib/research";
import type {
  ArtifactView,
  ApprovalView,
  BaselinePreview,
  BudgetDecision,
  BudgetView,
  CampaignCreateInput,
  CampaignPatchInput,
  CampaignReportView,
  CampaignScope,
  CampaignView,
  CandidateConfigInput,
  RetrievalConstraintInput,
  CandidateProposal,
  CorpusView,
  DatasetImportView,
  DatasetView,
  DatasetVersionView,
  DevelopmentComparison,
  DraftDevelopmentReview,
  DraftResearch,
  EvaluationView,
  ExperimentView,
  FreezeRequestInput,
  KnowledgeHit,
  KnowledgeIndexStatus,
  KnowledgeUsage,
  Page,
  ProjectScope,
  ProjectView,
  WorkerCapability,
  ProtocolView,
  SourceVersionView,
  UserView,
  WorkspaceView,
  WorkspaceMember,
  WorkspaceRole,
} from "../lib/types";

/** Lifecycle commands (snapshot routes under C). Freeze carries a body. */
export type CampaignCommand = "freeze" | "start" | "pause" | "resume" | "cancel";

const REQUEST_TIMEOUT_MS = 30_000;
// Give the planner its 60-second provider deadline plus room for API processing.
export const OBJECTIVE_PREVIEW_TIMEOUT_MS = 75_000;

interface DurableProtocolChoice {
  id: string;
  name: string;
  minimum_gain: number;
  retrieval_operator?: "bm25" | "semantic";
  available?: boolean;
}

function httpFailure(response: Response, action: "Request" | "Download"): ApiError {
  return new ApiError({ type: "about:blank", title: action + " failed", status: response.status,
    detail: `${action} failed with HTTP ${response.status} and no problem details.`, code: "HTTP_ERROR",
    request_id: response.headers.get("x-request-id") ?? "unavailable" });
}

function projectBase(scope: ProjectScope): string {
  return `/api/v1/workspaces/${encodeURIComponent(scope.workspaceId)}/projects/${encodeURIComponent(scope.projectId)}`;
}

function campaignBase(scope: CampaignScope): string {
  return `${projectBase(scope)}/campaigns/${encodeURIComponent(scope.campaignId)}`;
}

/**
 * The one API client (spec §12.2: centralize conventions, no duplicate
 * fetch logic in components). The credential comes from the session
 * module — held in memory only, never web storage (handoff §6).
 * Production replaces it with the BFF session cookie behind the same
 * interface; components never see a token.
 */
export class ApiClient {
  constructor(
    private readonly token: string | null,
    private readonly onUnauthorized: () => void = () => {},
  ) {}

  private async request<T>(
    path: string,
    init: RequestInit = {},
    opts: { auth?: boolean; timeoutMs?: number } = {},
  ): Promise<{ body: T; headers: Headers }> {
    const headers = new Headers(init.headers);
    if ((opts.auth ?? true) && this.token) {
      headers.set("Authorization", `Bearer ${this.token}`);
    }
    const deadline = AbortSignal.timeout(opts.timeoutMs ?? REQUEST_TIMEOUT_MS);
    let response: Response;
    try {
      response = await fetch(path, {
        ...init,
        headers,
        signal: init.signal
          ? AbortSignal.any([init.signal, deadline])
          : deadline,
      });
    } catch {
      if (deadline.aborted && opts.timeoutMs === OBJECTIVE_PREVIEW_TIMEOUT_MS) {
        throw new ApiError({ ...networkProblem(`No interpretation arrived within ${OBJECTIVE_PREVIEW_TIMEOUT_MS / 1000} seconds. The provider may still charge for this request. No automatic retry was made.`).problem, code: "OBJECTIVE_PREVIEW_TIMEOUT", title: "Preview timed out" });
      }
      throw networkProblem("Could not reach the API server. Check that it is running, then retry.");
    }
    const parsed: unknown = await response.json().catch(() => null);
    if (!response.ok) {
      if (response.status === 401 && (opts.auth ?? true)) this.onUnauthorized();
      if (isProblem(parsed)) throw new ApiError(parsed);
      // The local rehearsal write guard runs before the API problem handler.
      if (typeof parsed === "object" && parsed !== null && "code" in parsed) {
        let labProblem: { title: string; detail: string } | undefined;
        if (response.status === 403 && parsed.code === "LAB_SCOPE_DENIED") {
          labProblem = { title: "Action unavailable in this local setup",
            detail: "This action isn’t enabled in the selected workspace. Your data wasn’t changed." };
        } else if (response.status === 403 && parsed.code === "PROJECT_HISTORY_READ_ONLY") {
          labProblem = { title: "Existing project is read-only",
            detail: "Create a new project in a workspace where research is enabled. Existing runs are unchanged." };
        } else if (response.status === 403 && parsed.code === "LAB_ACTION_DISABLED") {
          labProblem = { title: "Action not available in this lab",
            detail: "This action is not enabled for this workspace. No changes were made." };
        } else if (response.status === 403 && parsed.code === "WORKSPACE_KNOWLEDGE_UNAVAILABLE") {
          labProblem = { title: "Document ingestion is not enabled",
            detail: "This workspace still needs authorized document storage and search." };
        } else if (response.status === 403 && parsed.code === "WORKSPACE_EXECUTION_UNAVAILABLE") {
          labProblem = { title: "Sandbox execution is not enabled",
            detail: "This workspace still needs an authorized sandbox and independent evaluator." };
        } else if (response.status === 422 && parsed.code === "OFFLINE_INVESTIGATION_REQUIRED") {
          labProblem = { title: "This plan cannot run offline",
            detail: "Review the plan’s execution requirements. Offline investigation requires a saved research-only plan without model or external access." };
        } else if (response.status === 422 && parsed.code === "BUNDLED_FIXTURE_APPROVAL_REQUIRED") {
          labProblem = { title: "Bundled experiment unavailable",
            detail: "Open New objective and review the current bundled experiment. Use its original workload without model or external access." };
        } else if (response.status === 422 && parsed.code === "LAB_BUDGET_REQUIRED") {
          labProblem = { title: "Check the research budget",
            detail: "Use the configured local model route, up to 24,000 tokens, and at most one follow-up. Turn off external references. A call cap is optional for investigation." };
        }
        if (labProblem && typeof parsed.code === "string") {
          throw new ApiError({ ...labProblem, type: "about:blank", status: response.status, code: parsed.code,
            request_id: response.headers.get("x-request-id") ?? "unavailable" });
        }
      }
      throw httpFailure(response, "Request");
    }
    return { body: parsed as T, headers: response.headers };
  }

  /** Anonymous readiness probe; false means the server is unavailable. */
  async healthReady(): Promise<boolean> {
    try {
      const { body } = await this.request<{ status: string }>("/health/ready", {}, { auth: false });
      return body.status === "ready";
    } catch {
      return false;
    }
  }

  async me(): Promise<UserView> {
    return (await this.request<UserView>("/api/v1/users/me")).body;
  }

  async uploadRepository(scope: ProjectScope, archive: File): Promise<RepositorySnapshot> {
    return (await this.request<RepositorySnapshot>(`${projectBase(scope)}/research/repositories`, {
      method: "POST", headers: { "Content-Type": "application/zip" }, body: archive,
    })).body;
  }

  async queueRepositoryUpload(scope: ProjectScope, archive: File): Promise<RepositoryUpload> {
    return (await this.request<RepositoryUpload>(`${projectBase(scope)}/research/repository-uploads`, {
      method: "POST", headers: { "Content-Type": "application/zip" }, body: archive,
    })).body;
  }

  async repositoryUploadStatus(scope: ProjectScope, jobId: string, signal?: AbortSignal): Promise<RepositoryUpload> {
    return (await this.request<RepositoryUpload>(`${projectBase(scope)}/research/repository-uploads/${encodeURIComponent(jobId)}`, { signal })).body;
  }

  async interpretObjective(scope: ProjectScope, input: ObjectiveInterpretationInput, key: string, acceptMeteredUsage = false, approvedMaxOutputTokens?: number, replayOnly = false): Promise<ObjectiveInterpretation> {
    return (await this.request<ObjectiveInterpretation>(`${projectBase(scope)}/research/objective-interpretation${replayOnly ? "/replay" : ""}`, {
      method: "POST", headers: { "Content-Type": "application/json", "Idempotency-Key": key },
      body: JSON.stringify(acceptMeteredUsage ? {
        ...input, accept_metered_usage: true, approved_max_output_tokens: approvedMaxOutputTokens,
      } : input),
    }, { timeoutMs: OBJECTIVE_PREVIEW_TIMEOUT_MS }).catch(error => {
      if (error instanceof ApiError && error.code === "NETWORK_ERROR") {
        throw networkProblem("The connection ended before the interpretation arrived. A metered approval may already have been used.");
      }
      throw error;
    })).body;
  }

  async createResearchPlan(scope: ProjectScope, input: ResearchIntakeInput, key: string): Promise<ResearchPlan> {
    return (await this.request<ResearchPlan>(`${projectBase(scope)}/research/intakes`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "Idempotency-Key": key },
      body: JSON.stringify(input),
    })).body;
  }

  async getResearchPlan(scope: ProjectScope, planId: string, signal?: AbortSignal): Promise<ResearchPlan> {
    return (await this.request<ResearchPlan>(
      `${projectBase(scope)}/research/intakes/${encodeURIComponent(planId)}`, { signal },
    )).body;
  }

  async reviseResearchPlan(scope: ProjectScope, plan: ResearchPlan, objective: string, key: string,
    snapshotId?: string, adoptSpecialistScope = false,
    guidance?: Pick<ResearchIntakeInput, "dataset_version_id" | "reference_baseline_artifact_id" | "constraints" | "external_references" |
      "generate_workspace" | "objective_understanding" | "interpretation_receipt" | "source_version_ids"> & { clear_python_evaluation?: true }): Promise<ResearchPlan> {
    return (await this.request<ResearchPlan>(`${projectBase(scope)}/research/intakes/${encodeURIComponent(plan.id)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json", "Idempotency-Key": key },
      body: JSON.stringify({ objective, plan_sha256: plan.plan_sha256, snapshot_id: snapshotId,
        adopt_specialist_scope: adoptSpecialistScope || undefined, ...guidance }),
    })).body;
  }

  async listResearchPlans(scope: ProjectScope, cursor?: string, signal?: AbortSignal): Promise<Page<ResearchPlan>> {
    const query = new URLSearchParams({ limit: "10" });
    if (cursor) query.set("cursor", cursor);
    return (await this.request<Page<ResearchPlan>>(`${projectBase(scope)}/research/intakes?${query}`, { signal })).body;
  }

  async searchResearch(workspaceId: string | undefined, term: string, signal?: AbortSignal): Promise<ResearchSearchResults> {
    const query = new URLSearchParams({ q: term });
    const base = workspaceId ? `/api/v1/workspaces/${encodeURIComponent(workspaceId)}` : "/api/v1";
    return (await this.request<ResearchSearchResults>(
      `${base}/research/search?${query}`, { signal },
    )).body;
  }

  async researchCapabilities(scope: ProjectScope, signal?: AbortSignal): Promise<ResearchCapabilities> {
    return (await this.request<ResearchCapabilities>(`${projectBase(scope)}/research/capabilities`, { signal })).body;
  }

  async researchMemory(scope: ProjectScope, signal?: AbortSignal): Promise<ResearchMemory[]> {
    return (await this.request<ResearchMemory[]>(`${projectBase(scope)}/research/memory`, { signal })).body;
  }

  async getPythonPlanReview(scope: ProjectScope, planId: string, signal?: AbortSignal): Promise<PythonPlanReview | null> {
    return (await this.request<PythonPlanReview | null>(
      `${projectBase(scope)}/research/intakes/${encodeURIComponent(planId)}/python-review`, { signal },
    )).body;
  }

  async requestPythonPlanReview(scope: ProjectScope, plan: ResearchPlan, modelBudget?: ObjectiveModelBudget, acceptMeteredUsage?: true, fetchPublicReferences?: true): Promise<PythonPlanReview> {
    return (await this.request<PythonPlanReview>(
      `${projectBase(scope)}/research/intakes/${encodeURIComponent(plan.id)}/python-review`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plan_sha256: plan.plan_sha256, revision: plan.revision, model_budget: modelBudget,
          accept_metered_usage: acceptMeteredUsage, ...(modelBudget && fetchPublicReferences && { fetch_public_references: true }) }),
      },
    )).body;
  }

  async revokePythonPlanAuthorization(scope: ProjectScope, plan: ResearchPlan): Promise<PythonPlanReview> {
    return (await this.request<PythonPlanReview>(
      `${projectBase(scope)}/research/intakes/${encodeURIComponent(plan.id)}/python-review/revoke`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plan_sha256: plan.plan_sha256, revision: plan.revision }),
      },
    )).body;
  }

  async publishReferenceWorkspace(scope: ProjectScope, planId: string, version: string, key: string): Promise<ArtifactView> {
    return (await this.request<ArtifactView>(
      `${projectBase(scope)}/research/intakes/${encodeURIComponent(planId)}/run/reference-workspaces/${encodeURIComponent(version)}`,
      { method: "POST", headers: { "Idempotency-Key": key } },
    )).body;
  }

  async researchReferences(scope: ProjectScope, planId: string, retry = false) {
    const path = `${projectBase(scope)}/research/intakes/${encodeURIComponent(planId)}/run/references`;
    return (await this.request<{ status: string }>(path, { method: retry ? "POST" : "GET" })).body;
  }

  async approveResearchPlan(scope: ProjectScope, plan: ResearchPlan,
    modelExecution?: "verified_free" | "approved_budget" | "local_development", modelBudget?: ObjectiveModelBudget,
    fetchPublicReferences?: boolean, automaticRestrictedExecution?: boolean, saveReferences?: boolean, acceptLocalMeteredUsage?: true): Promise<ResearchRun> {
    return (await this.request<ResearchRun>(`${projectBase(scope)}/research/intakes/${encodeURIComponent(plan.id)}/approve`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ plan_sha256: plan.plan_sha256, revision: plan.revision,
        model_execution: modelExecution, model_budget: modelBudget, fetch_public_references: fetchPublicReferences,
        automatic_restricted_execution: automaticRestrictedExecution, save_public_references: saveReferences, accept_local_metered_usage: acceptLocalMeteredUsage }),
    })).body;
  }

  async getResearchRun(scope: ProjectScope, planId: string, signal?: AbortSignal): Promise<ResearchRun | null> {
    return (await this.request<ResearchRun | null>(
      `${projectBase(scope)}/research/intakes/${encodeURIComponent(planId)}/run`, { signal },
    )).body;
  }

  async startResearchExecution(scope: ProjectScope, planId: string, workspaceVersionSha256: string): Promise<ResearchRun> {
    return (await this.request<ResearchRun>(`${projectBase(scope)}/research/intakes/${encodeURIComponent(planId)}/run/execution`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ workspace_version_sha256: workspaceVersionSha256 }),
    })).body;
  }
  async researchActivity(scope: ProjectScope, planId: string, before?: string, signal?: AbortSignal): Promise<Page<ResearchLaneEvent>> {
    const params = new URLSearchParams();
    if (before) params.set("before", before);
    return (await this.request<Page<ResearchLaneEvent>>(
      `${projectBase(scope)}/research/intakes/${encodeURIComponent(planId)}/activity?${params}`, { signal },
    )).body;
  }

  async commandResearchRun(scope: ProjectScope, planId: string, action: ResearchRunAction, revision: number): Promise<ResearchRun> {
    return (await this.request<ResearchRun>(`${projectBase(scope)}/research/intakes/${encodeURIComponent(planId)}/run/commands`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, control_revision: revision }),
    })).body;
  }

  async cancelRegisteredExperiment(scope: ProjectScope, planId: string, pins: {
    control_revision: number; plan_sha256: string; comparison_id: string;
  }): Promise<ResearchRun> {
    return (await this.request<ResearchRun>(projectBase(scope) + "/research/intakes/" + encodeURIComponent(planId) + "/run/commands", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "cancel_registered_experiment", ...pins }),
    })).body;
  }

  async getResearchSource(scope: ProjectScope, planId: string, path: string, signal?: AbortSignal): Promise<ResearchSource> {
    const params = new URLSearchParams({ path });
    return (await this.request<ResearchSource>(
      `${projectBase(scope)}/research/intakes/${encodeURIComponent(planId)}/source?${params}`, { signal },
    )).body;
  }

  async createWorkspace(name: string, idempotencyKey: string): Promise<WorkspaceView> {
    return (
      await this.request<WorkspaceView>("/api/v1/workspaces", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Idempotency-Key": idempotencyKey },
        body: JSON.stringify({ name }),
      })
    ).body;
  }

  async listWorkspaces(cursor?: string, removed = false): Promise<Page<WorkspaceView>> {
    const query = new URLSearchParams({ limit: "100" });
    if (cursor) query.set("cursor", cursor);
    if (removed) query.set("removed", "true");
    return (await this.request<Page<WorkspaceView>>(`/api/v1/workspaces?${query}`)).body;
  }

  async changeWorkspaceLifecycle(workspaceId: string, action: "remove" | "restore"): Promise<void> {
    await this.request(`/api/v1/workspaces/${encodeURIComponent(workspaceId)}/lifecycle`, {
      method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action }),
    });
  }

  async getWorkspace(workspaceId: string): Promise<WorkspaceView> {
    return (
      await this.request<WorkspaceView>(`/api/v1/workspaces/${encodeURIComponent(workspaceId)}`)
    ).body;
  }

  async listProjects(
    workspaceId: string,
    page: { limit?: number; cursor?: string } = {},
    signal?: AbortSignal,
  ): Promise<Page<ProjectView>> {
    const params = new URLSearchParams();
    if (page.limit) params.set("limit", String(page.limit));
    if (page.cursor) params.set("cursor", page.cursor);
    const qs = params.toString();
    return (
      await this.request<Page<ProjectView>>(
        `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/projects${qs ? `?${qs}` : ""}`,
        { signal },
      )
    ).body;
  }

  async createProject(workspaceId: string, name: string, idempotencyKey: string): Promise<ProjectView> {
    return (
      await this.request<ProjectView>(
        `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/projects`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json", "Idempotency-Key": idempotencyKey },
          body: JSON.stringify({ name }),
        },
      )
    ).body;
  }

  async getProject(scope: ProjectScope): Promise<ProjectView> {
    return (await this.request<ProjectView>(projectBase(scope))).body;
  }

  async getWorkerCapabilities(scope: ProjectScope): Promise<WorkerCapability[]> {
    return (await this.request<{ items: WorkerCapability[] }>(`${projectBase(scope)}/worker-capabilities`)).body.items;
  }

  async patchProject(scope: ProjectScope, body: { name?: string; status?: "archived" | "active" }) {
    return (await this.request<ProjectView>(projectBase(scope), {
      method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    })).body;
  }

  async workspaceMembers(workspace: string, cursor?: string) {
    const query = new URLSearchParams({ limit: "100" });
    if (cursor) query.set("cursor", cursor);
    return (await this.request<Page<WorkspaceMember>>(
      `/api/v1/workspaces/${encodeURIComponent(workspace)}/members?${query}`)).body;
  }

  async assignWorkspaceMember(workspace: string, subject: string, role: WorkspaceRole) {
    return (await this.request<WorkspaceMember>(
      `/api/v1/workspaces/${encodeURIComponent(workspace)}/members/${encodeURIComponent(subject)}`, {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ role }),
      })).body;
  }

  async removeWorkspaceMember(workspace: string, member: WorkspaceMember) {
    await this.request(`/api/v1/workspaces/${encodeURIComponent(workspace)}/members/${encodeURIComponent(member.user_id)}`, {
      method: "DELETE", headers: { "If-Match": `"${member.revision}"` },
    });
  }

  async campaignActivity<T>(
    scope: CampaignScope, kind: "agents" | "tasks" | "findings", cursor?: string, signal?: AbortSignal,
  ): Promise<Page<T>> {
    const search = new URLSearchParams({ limit: "100" });
    if (cursor) search.set("cursor", cursor);
    return (await this.request<Page<T>>(`${campaignBase(scope)}/${kind}?${search}`, { signal })).body;
  }

  async createCampaign(
    scope: ProjectScope,
    input: CampaignCreateInput,
    idempotencyKey: string,
  ): Promise<CampaignView> {
    return (
      await this.request<CampaignView>(`${projectBase(scope)}/campaigns`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "Idempotency-Key": idempotencyKey },
        body: JSON.stringify(input),
      })
    ).body;
  }

  async listDurableProtocols(scope: ProjectScope): Promise<{ items: DurableProtocolChoice[] }> {
    return (await this.request<{ items: DurableProtocolChoice[] }>(
      `${projectBase(scope)}/durable-protocols`)).body;
  }

  async listCampaigns(
    scope: ProjectScope,
    page: { limit?: number; cursor?: string } = {},
    signal?: AbortSignal,
  ): Promise<Page<CampaignView>> {
    const params = new URLSearchParams();
    if (page.limit) params.set("limit", String(page.limit));
    if (page.cursor) params.set("cursor", page.cursor);
    const qs = params.toString();
    return (
      await this.request<Page<CampaignView>>(
        `${projectBase(scope)}/campaigns${qs ? `?${qs}` : ""}`,
        { signal },
      )
    ).body;
  }

  /** Returns the view plus the ETag header (`"<row_version>"`). */
  async getCampaign(scope: CampaignScope): Promise<{ view: CampaignView; etag: string | null }> {
    const { body, headers } = await this.request<CampaignView>(campaignBase(scope));
    return { view: body, etag: headers.get("ETag") };
  }

  async getCampaignBudget(scope: CampaignScope): Promise<BudgetView> {
    return (await this.request<BudgetView>(`${campaignBase(scope)}/budget`)).body;
  }

  async listCorpora(scope: ProjectScope, cursor?: string): Promise<Page<CorpusView>> {
    const query = new URLSearchParams({ limit: "100" });
    if (cursor) query.set("cursor", cursor);
    return (await this.request<Page<CorpusView>>(`${projectBase(scope)}/corpora?${query}`)).body;
  }

  async listDatasets(scope: ProjectScope, cursor?: string): Promise<Page<DatasetView>> {
    const query = new URLSearchParams({ limit: "100" });
    if (cursor) query.set("cursor", cursor);
    return (await this.request<Page<DatasetView>>(`${projectBase(scope)}/datasets?${query}`)).body;
  }

  async importDataset(scope: ProjectScope, form: FormData, key: string): Promise<DatasetVersionView | DatasetImportView> {
    return (await this.request<DatasetVersionView | DatasetImportView>(`${projectBase(scope)}/datasets`, {
      method: "POST", headers: { "Idempotency-Key": key }, body: form,
    })).body;
  }

  async developmentInputsAvailable(scope: ProjectScope, planId?: string): Promise<boolean> {
    const path = planId ? `/research/intakes/${encodeURIComponent(planId)}/public-development-source` : "/datasets/development-inputs";
    return (await this.request<boolean>(projectBase(scope) + path)).body;
  }

  async importDevelopmentInputs(scope: ProjectScope, form: FormData, key: string): Promise<DatasetImportView> {
    return (await this.request<DatasetImportView>(projectBase(scope) + "/datasets/development-inputs", {
      method: "POST", headers: { "Idempotency-Key": key }, body: form,
    })).body;
  }

  async getDatasetImport(scope: ProjectScope, id: string): Promise<DatasetImportView> {
    return (await this.request<DatasetImportView>(projectBase(scope) + "/dataset-imports/" + encodeURIComponent(id))).body;
  }

  async importedVersion(scope: ProjectScope, datasetId: string): Promise<DatasetVersionView> {
    const page = (await this.request<Page<DatasetVersionView>>(projectBase(scope) + "/datasets/" +
      encodeURIComponent(datasetId) + "/versions?limit=2")).body;
    const version = page.items[0];
    if (!version || page.items.length !== 1 || version.dataset_id !== datasetId)
      throw new Error("The import must resolve to one exact dataset version.");
    return version;
  }

  async listDatasetImports(scope: ProjectScope): Promise<DatasetImportView[]> {
    return (await this.request<DatasetImportView[]>(`${projectBase(scope)}/dataset-imports`)).body;
  }

  async listDatasetVersions(scope: ProjectScope, dataset: string, cursor?: string): Promise<Page<DatasetVersionView>> {
    const query = new URLSearchParams({ limit: "100" });
    if (cursor) query.set("cursor", cursor);
    const route = `${projectBase(scope)}/datasets/${encodeURIComponent(dataset)}/versions`;
    return (await this.request<Page<DatasetVersionView>>(`${route}?${query}`)).body;
  }

  async previewBaseline(scope: CampaignScope, protocolId: string, baseline: CandidateConfigInput): Promise<BaselinePreview> {
    return (await this.request<BaselinePreview>(`${campaignBase(scope)}/baseline-preview`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ protocol_id: protocolId, baseline_config: baseline }),
    })).body;
  }

  async developmentReviews(scope: CampaignScope, queue = false) {
    return (await this.request<{ items: DraftDevelopmentReview[] }>(`${campaignBase(scope)}/development-reviews`,
      queue ? { method: "POST" } : undefined)).body.items;
  }

  async draftResearch(scope: CampaignScope, rounds?: number) {
    return (await this.request<DraftResearch>(`${campaignBase(scope)}/research-rounds`, rounds === undefined
      ? undefined
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ rounds }) })).body;
  }

  async changeDraftResearch(scope: CampaignScope, action: "pause" | "resume" | "cancel", revision: string, key: string) {
    return (await this.request<DraftResearch>(`${campaignBase(scope)}/research-rounds`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json", "If-Match": `"${revision}"`, "Idempotency-Key": key },
      body: JSON.stringify({ action }),
    })).body;
  }

  async proposeCandidate(scope: CampaignScope, protocolId: string, baseline: CandidateConfigInput,
                         revision: string): Promise<CandidateProposal> {
    return (await this.request<CandidateProposal>(`${campaignBase(scope)}/candidate-proposal`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "If-Match": `"${revision}"` },
      body: JSON.stringify({ protocol_id: protocolId, baseline_config: baseline }),
    })).body;
  }

  async compareDevelopment(scope: CampaignScope, protocolId: string, baseline: CandidateConfigInput,
                           candidate: CandidateConfigInput): Promise<DevelopmentComparison> {
    return (await this.request<DevelopmentComparison>(`${campaignBase(scope)}/development-comparison`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ protocol_id: protocolId, baseline_config: baseline, candidate }),
    })).body;
  }

  async listProtocols(scope: ProjectScope, cursor?: string): Promise<Page<ProtocolView>> {
    const query = new URLSearchParams({ limit: "100" });
    if (cursor) query.set("cursor", cursor);
    return (await this.request<Page<ProtocolView>>(`${projectBase(scope)}/protocols?${query}`)).body;
  }

  async createProtocol(
    scope: ProjectScope, name: string, datasetId: string, gain: number, key: string,
    options?: { operator: "bm25" | "semantic"; constraints: RetrievalConstraintInput },
  ): Promise<ProtocolView> {
    return (await this.request<ProtocolView>(`${projectBase(scope)}/protocols`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "Idempotency-Key": key },
      body: JSON.stringify({ name, dataset_version_id: datasetId, minimum_gain: gain,
        ...(options ? { retrieval_operator: options.operator, constraints: options.constraints } : {}) }),
    })).body;
  }

  async createCorpus(scope: ProjectScope, name: string, versions: string[], key: string): Promise<CorpusView> {
    return (await this.request<CorpusView>(`${projectBase(scope)}/corpora`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "Idempotency-Key": key },
      body: JSON.stringify({ name, source_version_ids: versions }),
    })).body;
  }

  async listBudgetApprovals(scope: CampaignScope, cursor?: string, signal?: AbortSignal): Promise<Page<ApprovalView>> {
    const query = new URLSearchParams({ limit: "100", status: "pending" });
    if (cursor) query.set("cursor", cursor);
    return (await this.request<Page<ApprovalView>>(`${campaignBase(scope)}/approvals?${query}`, { signal })).body;
  }

  async requestBudgetIncrease(scope: CampaignScope, amount: number, reason: string, key: string): Promise<ApprovalView> {
    return (await this.request<ApprovalView>(`${campaignBase(scope)}/approvals`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "Idempotency-Key": key },
      body: JSON.stringify({ proposed_budget_limit_micros: amount, reason }),
    })).body;
  }

  async decideBudgetApproval(
    scope: CampaignScope, approval: ApprovalView, decision: BudgetDecision, key: string,
  ): Promise<ApprovalView> {
    const url = `${campaignBase(scope)}/approvals/${encodeURIComponent(approval.id)}/decision`;
    return (await this.request<ApprovalView>(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", "Idempotency-Key": key },
      body: JSON.stringify({ action_sha256: approval.action_sha256, decision }),
    })).body;
  }

  async listExperiments(scope: CampaignScope, cursor?: string): Promise<Page<ExperimentView>> {
    const query = new URLSearchParams({ limit: "100" });
    if (cursor) query.set("cursor", cursor);
    return (await this.request<Page<ExperimentView>>(`${campaignBase(scope)}/experiments?${query}`)).body;
  }

  async listExperimentEvaluations(scope: CampaignScope, id: string, cursor?: string): Promise<Page<EvaluationView>> {
    const query = new URLSearchParams({ limit: "100" });
    if (cursor) query.set("cursor", cursor);
    const path = `${campaignBase(scope)}/experiments/${encodeURIComponent(id)}/evaluations`;
    return (await this.request<Page<EvaluationView>>(`${path}?${query}`)).body;
  }

  /**
   * Draft editing (PATCH C). The precondition is If-Match alone — the
   * command gate (and its required Idempotency-Key) applies to the
   * lifecycle commands, not to PATCH (api/app.py patch_campaign).
   * `ifMatch` is the view's decimal-string row_version.
   */
  async patchCampaign(
    scope: CampaignScope,
    patch: CampaignPatchInput,
    ifMatch: string,
  ): Promise<{ view: CampaignView; etag: string | null }> {
    const { body, headers } = await this.request<CampaignView>(campaignBase(scope), {
      method: "PATCH",
      headers: { "Content-Type": "application/json", "If-Match": `"${ifMatch}"` },
      body: JSON.stringify(patch),
    });
    return { view: body, etag: headers.get("ETag") };
  }

  /**
   * Lifecycle command (contract C-3). The server REQUIRES the
   * Idempotency-Key (missing -> 400) and answers a replay BEFORE
   * checking If-Match (missing -> 428, stale -> 412, illegal
   * transition -> 409). `ifMatch` is the view's decimal-string
   * row_version, quoted as an ETag. Freeze carries the FreezeRequest
   * body; the other commands have no body.
   */
  async command(
    scope: CampaignScope,
    command: CampaignCommand,
    opts: { ifMatch: string; idempotencyKey: string; body?: FreezeRequestInput },
  ): Promise<CampaignView> {
    const headers: Record<string, string> = {
      "If-Match": `"${opts.ifMatch}"`,
      "Idempotency-Key": opts.idempotencyKey,
    };
    const init: RequestInit = { method: "POST", headers };
    if (opts.body !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    return (await this.request<CampaignView>(`${campaignBase(scope)}/${command}`, init)).body;
  }

  /**
   * The immutable campaign report. Only a completed campaign has one;
   * the server returns REPORT_PENDING while it is being prepared.
   */
  async getCampaignReport(scope: CampaignScope): Promise<CampaignReportView> {
    return (await this.request<CampaignReportView>(`${campaignBase(scope)}/report`)).body;
  }

  eventsUrl(scope: CampaignScope): string {
    return `${campaignBase(scope)}/events`;
  }

  async listSources(scope: ProjectScope, cursor?: string): Promise<Page<SourceVersionView>> {
    const query = new URLSearchParams({ limit: "100" });
    if (cursor) query.set("cursor", cursor);
    return (await this.request<Page<SourceVersionView>>(`${projectBase(scope)}/sources?${query}`)).body;
  }

  async searchSources(scope: ProjectScope, text: string, corpusVersionId?: string,
                      mode?: "bm25" | "vector" | "hybrid", indexId?: string): Promise<KnowledgeHit[]> {
    const query = new URLSearchParams({ q: text });
    if (corpusVersionId) query.set("corpus_version_id", corpusVersionId);
    if (mode) query.set("mode", mode);
    if (indexId) query.set("index_id", indexId);
    return (await this.request<{ items: KnowledgeHit[] }>(`${projectBase(scope)}/knowledge/search?${query}`)).body.items;
  }

  async listKnowledgeCorpora(scope: ProjectScope): Promise<{ id: string; name: string }[]> {
    return (await this.request<{ id: string; name: string }[]>(`${projectBase(scope)}/knowledge/corpora`)).body;
  }

  async listKnowledgeCorpusPage(scope: ProjectScope, cursor?: string) {
    const query = new URLSearchParams({ paged: "true" });
    if (cursor) query.set("cursor", cursor);
    return (await this.request<Page<{ id: string; name: string }>>(
      `${projectBase(scope)}/knowledge/corpora?${query}`)).body;
  }

  async knowledgeIndexStatus(scope: ProjectScope, corpusVersionId: string) {
    const path = `${projectBase(scope)}/knowledge/index/${encodeURIComponent(corpusVersionId)}`;
    return (await this.request<KnowledgeIndexStatus>(path)).body;
  }

  async buildKnowledgeIndex(scope: ProjectScope, corpusVersionId: string): Promise<KnowledgeIndexStatus> {
    const path = `${projectBase(scope)}/knowledge/index/${encodeURIComponent(corpusVersionId)}`;
    return (await this.request<KnowledgeIndexStatus>(path, { method: "PUT" })).body;
  }

  async knowledgeUsage(scope: ProjectScope): Promise<KnowledgeUsage[]> {
    return (await this.request<{ items: KnowledgeUsage[] }>(`${projectBase(scope)}/knowledge/usage`)).body.items;
  }

  async searchFindings(scope: ProjectScope, text: string) {
    const query = new URLSearchParams({ q: text });
    return (await this.request<{ items: { finding_id: string; campaign_id: string; title: string;
      body: string; kind: string }[] }>(`${projectBase(scope)}/knowledge/findings?${query}`)).body.items;
  }

  async listSourceVersions(scope: ProjectScope, sourceId: string, cursor?: string): Promise<Page<SourceVersionView>> {
    const query = new URLSearchParams({ limit: "100" });
    if (cursor) query.set("cursor", cursor);
    const base = `${projectBase(scope)}/sources/${encodeURIComponent(sourceId)}/versions`;
    return (await this.request<Page<SourceVersionView>>(`${base}?${query}`)).body;
  }

  get bearerToken(): string | null {
    return this.token;
  }

  async uploadSource(
    scope: ProjectScope,
    input: { file: File; name?: string; kind: "text" | "markdown" },
    idempotencyKey?: string,
  ): Promise<SourceVersionView> {
    const form = new FormData();
    form.set("file", input.file);
    if (input.name) form.set("name", input.name);
    form.set("kind", input.kind);
    return (
      await this.request<SourceVersionView>(`${projectBase(scope)}/sources`, {
        method: "POST",
        headers: idempotencyKey ? { "Idempotency-Key": idempotencyKey } : undefined,
        body: form,
      })
    ).body;
  }

  async uploadSourceVersion(
    scope: ProjectScope,
    sourceId: string,
    file: File,
    idempotencyKey?: string,
  ): Promise<SourceVersionView> {
    const form = new FormData();
    form.set("file", file);
    return (
      await this.request<SourceVersionView>(
        `${projectBase(scope)}/sources/${encodeURIComponent(sourceId)}/versions`,
        { method: "POST", body: form, headers: idempotencyKey ? { "Idempotency-Key": idempotencyKey } : undefined },
      )
    ).body;
  }

  async getSource(scope: ProjectScope, sourceId: string): Promise<SourceVersionView> {
    return (
      await this.request<SourceVersionView>(
        `${projectBase(scope)}/sources/${encodeURIComponent(sourceId)}`,
      )
    ).body;
  }

  async createArtifact(
    scope: ProjectScope,
    input: { name: string; media_type: string; content_base64: string },
    idempotencyKey?: string,
  ): Promise<ArtifactView> {
    return (
      await this.request<ArtifactView>(`${projectBase(scope)}/artifacts`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...(idempotencyKey ? { "Idempotency-Key": idempotencyKey } : {}) },
        body: JSON.stringify(input),
      })
    ).body;
  }

  async listArtifacts(scope: ProjectScope, cursor?: string): Promise<Page<ArtifactView>> {
    const query = new URLSearchParams({ limit: "100" });
    if (cursor) query.set("cursor", cursor);
    return (await this.request<Page<ArtifactView>>(`${projectBase(scope)}/artifacts?${query}`)).body;
  }

  /** Download with the server's SHA-256 header preserved for verification. */
  async downloadArtifact(
    scope: ProjectScope,
    artifactId: string,
  ): Promise<{ blob: Blob; sha256: string | null; filename: string | null }> {
    return this.download(`${projectBase(scope)}/artifacts/${encodeURIComponent(artifactId)}/download`);
  }

  async downloadCampaignReport(scope: CampaignScope) {
    return this.download(`${campaignBase(scope)}/report/download`);
  }

  async downloadResearchPatch(scope: ProjectScope, planId: string) {
    return this.download(`${projectBase(scope)}/research/intakes/${encodeURIComponent(planId)}/patch`);
  }

  async downloadObjectiveReport(scope: ProjectScope, planId: string) {
    return this.download(`${projectBase(scope)}/research/intakes/${encodeURIComponent(planId)}/objective-report`);
  }

  async downloadComputationReport(scope: ProjectScope, planId: string) {
    return this.download(`${projectBase(scope)}/research/intakes/${encodeURIComponent(planId)}/computation-report`);
  }

  async downloadSandboxArtifact(scope: ProjectScope, planId: string, attemptId: string) {
    return this.download(`${projectBase(scope)}/research/intakes/${encodeURIComponent(planId)}/sandbox-attempts/${encodeURIComponent(attemptId)}/artifact`);
  }

  private async download(path: string): Promise<{ blob: Blob; sha256: string | null; filename: string | null }> {
    let response: Response;
    try {
      response = await fetch(
        path,
        {
          headers: this.token ? { Authorization: `Bearer ${this.token}` } : {},
          signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
        },
      );
    } catch {
      throw networkProblem("Could not reach the API server to download the artifact.");
    }
    if (!response.ok) {
      if (response.status === 401) this.onUnauthorized();
      const parsed: unknown = await response.json().catch(() => null);
      if (isProblem(parsed)) throw new ApiError(parsed);
      throw httpFailure(response, "Download");
    }
    const disposition = response.headers.get("Content-Disposition") ?? "";
    const match = /filename="([^"]+)"/.exec(disposition);
    const encoded = /filename\*=UTF-8''([^;\s]+)/i.exec(disposition);
    let filename = match?.[1] ?? null;
    if (encoded) {
      try { filename = decodeURIComponent(encoded[1]!); } catch { /* use the fallback */ }
    }
    return {
      blob: await response.blob(),
      sha256: response.headers.get("X-Content-SHA256"),
      filename,
    };
  }
}

/** SHA-256 hex of bytes, for verifying downloads against the header (§12.1). */
export async function sha256Hex(blob: Blob): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", await blob.arrayBuffer());
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export async function saveVerifiedDownload(
  download: { blob: Blob; sha256: string | null; filename: string | null }, fallbackName: string,
): Promise<string> {
  if (!download.sha256 || await sha256Hex(download.blob) !== download.sha256) {
    throw new Error("The file could not be verified against the server's SHA-256.");
  }
  const filename = download.filename ?? fallbackName;
  const url = URL.createObjectURL(download.blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  try { link.click(); } finally { window.setTimeout(() => URL.revokeObjectURL(url), 1000); }
  return filename;
}

/** Base64-encode a file for the artifact registry (chunked: no stack blowup). */
export async function fileToBase64(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  const CHUNK = 0x8000;
  for (let i = 0; i < bytes.length; i += CHUNK) {
    binary += String.fromCharCode(...bytes.subarray(i, i + CHUNK));
  }
  return btoa(binary);
}
