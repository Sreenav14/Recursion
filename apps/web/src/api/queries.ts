import { useQuery, type QueryClient, type QueryKey } from "@tanstack/react-query";
import { ApiError } from "../lib/problem";
import type { CampaignScope, CampaignView, Page, ProjectScope } from "../lib/types";
import type { ApiClient } from "./client";
import { useSession } from "./session";

export async function refreshAfterMutation(client: QueryClient, queryKey: QueryKey): Promise<void> {
  // An initial fetch may still carry the list from before the write.
  await client.cancelQueries({ queryKey });
  await client.invalidateQueries({ queryKey });
}

/**
 * Query hooks. Every key embeds the scope IDs from the URL, so cached
 * data can never bleed across workspaces or projects (handoff §3).
 */

export function useDevelopmentInputAvailability(scope: ProjectScope, enabled = true, planId?: string) {
  const { client } = useSession();
  return useQuery({
    queryKey: ["development-input-import-capability", scope.workspaceId, scope.projectId, planId],
    enabled,
    queryFn: () => planId ? client.developmentInputsAvailable(scope, planId) : client.developmentInputsAvailable(scope),
    refetchInterval: 10_000,
  });
}

export function useHealth() {
  const { client } = useSession();
  return useQuery({
    queryKey: ["health"],
    queryFn: () => client.healthReady(),
    staleTime: 15_000,
    retry: false,
  });
}

export function useMe() {
  const { client, token } = useSession();
  return useQuery({
    queryKey: ["me"],
    queryFn: () => client.me(),
    enabled: token !== null,
    staleTime: 60_000,
  });
}

export function useWorkspace(workspaceId: string) {
  const { client } = useSession();
  return useQuery({
    queryKey: ["workspace", workspaceId],
    queryFn: () => client.getWorkspace(workspaceId),
    retry: false,
  });
}

export function useWorkspaces(enabled = true) {
  const { client } = useSession();
  return useQuery({
    queryKey: ["workspaces"],
    queryFn: () => collectPages((cursor) => client.listWorkspaces(cursor)),
    enabled,
  });
}

export function useRemovedWorkspaces(enabled: boolean) {
  const { client } = useSession();
  return useQuery({
    queryKey: ["workspaces", "removed"],
    queryFn: () => collectPages((cursor) => client.listWorkspaces(cursor, true)),
    enabled,
  });
}

export function useProjects(workspaceId: string) {
  const { client } = useSession();
  return useQuery({
    queryKey: ["projects", workspaceId],
    queryFn: () => collectPages((cursor) => client.listProjects(workspaceId, { limit: 100, cursor })),
  });
}

export function useProject(scope: ProjectScope) {
  const { client } = useSession();
  return useQuery({
    queryKey: ["project", scope.workspaceId, scope.projectId],
    queryFn: () => client.getProject(scope),
    retry: false,
  });
}

export function useCampaigns(scope: ProjectScope, enabled = true) {
  const { client } = useSession();
  return useQuery({
    queryKey: ["campaigns", scope.workspaceId, scope.projectId],
    queryFn: () => collectPages((cursor) => client.listCampaigns(scope, { limit: 100, cursor })),
    enabled,
  });
}

async function collectPages<T>(load: (cursor?: string) => Promise<Page<T>>): Promise<Page<T>> {
  const items: T[] = [];
  const seen = new Set<string>();
  let cursor: string | undefined;
  do {
    const page = await load(cursor);
    items.push(...page.items);
    cursor = page.next_cursor ?? undefined;
    if (cursor) {
      if (seen.has(cursor)) throw new Error("The server repeated a page cursor.");
      seen.add(cursor);
    }
  } while (cursor);
  return { items, next_cursor: null };
}

export function useSources(scope: ProjectScope, enabled = true) {
  const { client } = useSession();
  return useQuery({
    queryKey: ["sources", scope.workspaceId, scope.projectId],
    queryFn: () => collectPages((cursor) => client.listSources(scope, cursor)),
    enabled,
  });
}

export function useCorpora(scope: ProjectScope, enabled = true) {
  const { client } = useSession();
  return useQuery({
    queryKey: ["corpora", scope.workspaceId, scope.projectId],
    queryFn: () => collectPages((cursor) => client.listCorpora(scope, cursor)),
    enabled,
  });
}

export function useDatasets(scope: ProjectScope, enabled = true) {
  const { client } = useSession();
  return useQuery({
    queryKey: ["datasets", scope.workspaceId, scope.projectId],
    queryFn: () => collectPages((cursor) => client.listDatasets(scope, cursor)),
    enabled,
  });
}

export function useDatasetVersions(scope: ProjectScope, datasetId: string) {
  const { client } = useSession();
  return useQuery({
    queryKey: ["dataset-versions", scope.workspaceId, scope.projectId, datasetId],
    queryFn: () => collectPages((cursor) => client.listDatasetVersions(scope, datasetId, cursor)),
    enabled: datasetId !== "",
  });
}

export function useProtocols(scope: ProjectScope, enabled = true) {
  const { client } = useSession();
  return useQuery({
    queryKey: ["protocols", scope.workspaceId, scope.projectId],
    queryFn: () => collectPages((cursor) => client.listProtocols(scope, cursor)),
    enabled,
  });
}

export function useArtifacts(scope: ProjectScope, enabled = true) {
  const { client } = useSession();
  return useQuery({
    queryKey: ["artifacts", scope.workspaceId, scope.projectId],
    queryFn: () => collectPages((cursor) => client.listArtifacts(scope, cursor)),
    enabled,
  });
}

export function useSourceVersions(scope: ProjectScope, sourceId: string | null) {
  const { client } = useSession();
  return useQuery({
    queryKey: ["source-versions", scope.workspaceId, scope.projectId, sourceId],
    queryFn: () => collectPages((cursor) => client.listSourceVersions(scope, sourceId!, cursor)),
    enabled: sourceId !== null,
  });
}

export function useCampaign(scope: CampaignScope) {
  const { client } = useSession();
  return useQuery({
    queryKey: ["campaign", scope.workspaceId, scope.projectId, scope.campaignId],
    queryFn: () => client.getCampaign(scope),
    retry: false,
    refetchInterval: (query) => {
      const view = query.state.data?.view;
      return view?.durable && ["queued", "running", "pausing", "finalizing", "cancelling"].includes(view.status) ? 2000 : false;
    },
  });
}

export function useCampaignBudget(scope: CampaignScope, revision: string | undefined, live = false) {
  const { client } = useSession();
  return useQuery({
    queryKey: ["campaign-budget", scope.workspaceId, scope.projectId, scope.campaignId, revision],
    queryFn: () => client.getCampaignBudget(scope),
    enabled: revision !== undefined,
    refetchInterval: live ? 3000 : false,
  });
}

export function useCampaignExperiments(scope: CampaignScope, revision: string | undefined) {
  const { client } = useSession();
  return useQuery({
    queryKey: ["campaign-experiments", scope.workspaceId, scope.projectId, scope.campaignId, revision],
    queryFn: () => collectPages((cursor) => client.listExperiments(scope, cursor)),
    enabled: revision !== undefined,
    placeholderData: (previous, query) => {
      const key = query?.queryKey;
      return key?.[1] === scope.workspaceId && key[2] === scope.projectId && key[3] === scope.campaignId
        ? previous : undefined;
    },
  });
}

/**
 * Report fetch: the report exists only once a campaign has completed;
 * active campaigns return REPORT_PENDING if the report is not ready.
 */
export function useCampaignReport(scope: CampaignScope, enabled: boolean) {
  const { client } = useSession();
  return useQuery({
    queryKey: ["campaign-report", scope.workspaceId, scope.projectId, scope.campaignId],
    queryFn: () => client.getCampaignReport(scope),
    enabled,
    retry: false,
    refetchInterval: (query) => query.state.error instanceof ApiError &&
      query.state.error.code === "REPORT_PENDING" ? 1000 : false,
  });
}

/**
 * Cross-scope composition for the workspace-level Inbox and Journal
 * (handbook ch.06 §1: V1 home/inbox/journal are bounded compositions of
 * authorized scoped endpoints — there is no global list endpoint).
 * A workspace the token cannot read
 * (404) is skipped, never leaked.
 */
export interface ScopedCampaign {
  scope: CampaignScope;
  campaign: CampaignView;
}

// Keep the local API responsive while overlapping independent scopes.
const SCOPED_READ_CAP = 3;

async function collectScopedReads<S, T>(
  scopes: readonly S[],
  read: (scope: S) => Promise<T[]>,
  signal?: AbortSignal,
): Promise<T[]> {
  const items: T[] = [];
  for (let offset = 0; offset < scopes.length; offset += SCOPED_READ_CAP) {
    signal?.throwIfAborted();
    const batch = await Promise.allSettled(scopes.slice(offset, offset + SCOPED_READ_CAP).map(read));
    signal?.throwIfAborted();
    // Wait for this batch to settle before surfacing an error that may trigger a retry.
    for (const result of batch) {
      if (result.status === "rejected") throw result.reason;
      items.push(...result.value);
    }
  }
  return items;
}

export async function campaignsAcrossWorkspaces(
  client: ApiClient,
  workspaceIds: string[],
  signal?: AbortSignal,
): Promise<ScopedCampaign[]> {
  const projects = await collectScopedReads(workspaceIds, async (workspaceId) => {
    try {
      const page = await collectPages((cursor) => client.listProjects(workspaceId, { limit: 100, cursor }, signal));
      return page.items.map((project) => ({ workspaceId, projectId: project.id }));
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) return [];
      throw err;
    }
  }, signal);

  return collectScopedReads(projects, async (scope) => {
    const page = await collectPages((cursor) => client.listCampaigns(scope, { limit: 100, cursor }, signal));
    return page.items.map((campaign) => ({
      scope: { ...scope, campaignId: campaign.id },
      campaign,
    }));
  }, signal);
}

export async function listInboxApprovals(client: ApiClient, reviewable: readonly ScopedCampaign[], signal?: AbortSignal) {
  const pending = await collectScopedReads(reviewable, async (entry) => {
    try {
      const page = await collectPages((cursor) => client.listBudgetApprovals(entry.scope, cursor, signal));
      return page.items.map((approval) => ({ ...entry, approval }));
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) return [];
      throw err;
    }
  }, signal);
  return pending.sort((first, second) => Date.parse(first.approval.expires_at) - Date.parse(second.approval.expires_at));
}

export function useCampaignsAcrossWorkspaces(watch = false) {
  const { client, token } = useSession();
  const me = useMe();
  const workspaceIds = me.data?.workspace_ids ?? [];
  return useQuery({
    queryKey: ["campaigns-across", ...workspaceIds],
    queryFn: ({ signal }) => campaignsAcrossWorkspaces(client, workspaceIds, signal),
    enabled: token !== null && me.data !== undefined,
    staleTime: 30_000,
    refetchInterval: watch ? 30_000 : false,
  });
}

export function useInboxApprovals() {
  const { client } = useSession();
  const campaigns = useCampaignsAcrossWorkspaces(true);
  const reviewable = (campaigns.data ?? []).filter(({ campaign }) =>
    campaign.status === "draft" || campaign.status === "paused" || campaign.status === "awaiting_approval");
  const approvals = useQuery({
    queryKey: ["inbox-approvals", ...reviewable.map(({ scope, campaign }) =>
      [scope.workspaceId, scope.projectId, scope.campaignId, campaign.row_version])],
    enabled: campaigns.data !== undefined,
    refetchInterval: 30_000,
    queryFn: ({ signal }) => listInboxApprovals(client, reviewable, signal),
  });
  return {
    pending: campaigns.isPending || approvals.isPending,
    error: campaigns.error ?? approvals.error,
    fetching: campaigns.isFetching || approvals.isFetching,
    retry: campaigns.isError ? campaigns.refetch : approvals.refetch,
    items: approvals.data ?? [],
  };
}

