import { useEffect, useState } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { useProjects, useWorkspaces } from "../../api/queries";
import { useSession } from "../../api/session";
import { Chip } from "../../components/ui/Status";
import { Button } from "../../components/ui/Button";
import { ProblemNotice } from "../../components/ui/Notice";
import { researchPath, type ResearchPlan } from "../../lib/research";
import { Link, navigate } from "../../lib/router";
import type { ProjectScope } from "../../lib/types";
import { ResearchScopePicker } from "./ResearchScopePicker";

export const researchHistoryKey = (scope: ProjectScope) => ["research-history", scope.workspaceId, scope.projectId] as const;

export function useResearchHistory(scope: ProjectScope) {
  const { client } = useSession();
  return useInfiniteQuery({
    queryKey: researchHistoryKey(scope),
    queryFn: ({ signal, pageParam }) => client.listResearchPlans(scope, pageParam ?? undefined, signal),
    initialPageParam: null as string | null,
    getNextPageParam: page => page.next_cursor,
  });
}

const planState: Record<ResearchPlan["state"], string> = {
  needs_input: "Needs input",
  scope_proposed: "Proposed scope",
  plan_ready: "Plan ready",
};

export function ResearchPlanList({ scope }: { scope: ProjectScope }) {
  const history = useResearchHistory(scope);
  if (history.isPending) return <p role="status" className="text-sm text-muted">Loading research plans.</p>;
  if (history.isError && !history.data) return <ProblemNotice error={history.error} />;
  const plans = history.data?.pages.flatMap(page => page.items) ?? [];
  if (!plans.length) return <p className="text-sm text-muted">No research plans in this project yet.</p>;
  return <div className="grid min-w-0 gap-3">
    <p className="text-xs text-muted">Saved plans, newest first. Open a plan for execution and evaluation evidence.</p>
    <ul aria-label="Saved research plans" className="divide-y divide-line border-y border-line">
      {plans.map(plan => {
        const execution = plan.experimental_execution_scope;
        return <li key={plan.id} className="grid gap-1 py-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-start sm:gap-4">
          <div className="min-w-0">
            <Link className="inline-block min-h-11 max-w-full break-words py-2.5 text-sm font-semibold text-brand underline-offset-4 hover:underline"
              to={researchPath(scope, plan.id)}>{plan.objective}</Link>
            <p className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted">
              <span>Plan revision {plan.revision}</span>
              {plan.linked_campaign_id && <span>Retrieval campaign linked</span>}
              {execution?.requirement === "required" && <span>Experiment required</span>}
              {execution?.mode === "investigation_only" && <span>Investigation only</span>}
            </p>
          </div>
          <div className="justify-self-start pt-1 sm:justify-self-end">
            <Chip>{plan.superseded_by_id ? "Superseded" : planState[plan.state]}</Chip>
          </div>
        </li>;
      })}
    </ul>
    {history.isFetchNextPageError && <ProblemNotice error={history.error} />}
    {history.hasNextPage && <div><Button disabled={history.isFetchingNextPage}
      onClick={() => void history.fetchNextPage()}>{history.isFetchingNextPage ? "Loading." : "Load more plans"}</Button></div>}
  </div>;
}

function scopeFromUrl(initialScope?: ProjectScope): ProjectScope {
  const params = new URLSearchParams(window.location.search);
  if (!params.has("workspace") && !params.has("project")) {
    return initialScope ?? { workspaceId: "", projectId: "" };
  }
  const workspaceId = params.getAll("workspace").length === 1 ? params.get("workspace") ?? "" : "";
  const projectId = workspaceId && params.getAll("project").length === 1 ? params.get("project") ?? "" : "";
  return { workspaceId, projectId };
}

function ValidatedPlanList({ scope }: { scope: ProjectScope }) {
  const projects = useProjects(scope.workspaceId);
  if (projects.isPending) return <p role="status" className="text-sm text-muted">Checking project access.</p>;
  if (projects.isError) return null; // The scoped picker owns this error notice.
  if (!projects.data?.items.some(project => project.id === scope.projectId && project.durable)) {
    return <p className="text-sm text-muted">This project is not available in the selected workspace. Choose another project.</p>;
  }
  return <ResearchPlanList scope={scope} />;
}

export function ResearchHistory({ initialScope }: { initialScope?: ProjectScope }) {
  const [requested, setRequested] = useState(() => scopeFromUrl(initialScope));
  const workspaces = useWorkspaces();
  const workspaceAllowed = !workspaces.isError && workspaces.data?.items.some(workspace => workspace.id === requested.workspaceId);
  const scope = workspaceAllowed ? requested : { workspaceId: "", projectId: "" };
  const scoped = Boolean(scope.workspaceId && scope.projectId);

  useEffect(() => {
    const sync = () => setRequested(scopeFromUrl(initialScope));
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, [initialScope]);

  function select(next: ProjectScope) {
    const search = new URLSearchParams(window.location.search);
    search.delete("workspace");
    search.delete("project");
    if (next.workspaceId) search.set("workspace", next.workspaceId);
    if (next.workspaceId && next.projectId) search.set("project", next.projectId);
    navigate(window.location.pathname + (search.size ? "?" + search.toString() : ""));
  }

  return <div className="mx-auto grid min-w-0 max-w-4xl gap-5">
    <header className="border-b border-line pb-4">
      <p className="text-xs font-medium text-muted">Research notebook</p>
      <h1 className="workspace-title">Research history</h1>
      <p className="mt-1 text-sm text-muted">Find plans and revisions within a project.</p>
    </header>
    <section aria-label="Choose project for research history" className="grid gap-3">
      <ResearchScopePicker scope={scope} onChange={select} />
      {requested.workspaceId && workspaces.isPending
        ? <p role="status" className="text-sm text-muted">Checking workspace access.</p>
        : requested.workspaceId && !workspaceAllowed && !workspaces.isError
          ? <p className="text-sm text-muted">This workspace is not available. Choose another workspace.</p>
          : !scoped && <p className="text-sm text-muted">Choose a workspace and project to see its plans.</p>}
    </section>
    {scoped && <ValidatedPlanList scope={scope} />}
    <Link className="w-fit text-sm text-brand underline" to="/journal">Open the retrieval campaign journal</Link>
  </div>;
}
