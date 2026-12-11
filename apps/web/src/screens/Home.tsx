import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, FlaskConical, GitBranch } from "lucide-react";
import { useState } from "react";
import { refreshAfterMutation, useMe, useRemovedWorkspaces, useWorkspaces } from "../api/queries";
import { useSession } from "../api/session";
import { ApiError } from "../lib/problem";
import { useIdempotentAction } from "../lib/idempotency";
import { Link, navigate } from "../lib/router";
import { Button, buttonClass } from "../components/ui/Button";
import { EmptyState } from "../components/ui/EmptyState";
import { Field, Input, Textarea } from "../components/ui/Input";
import { ProblemNotice } from "../components/ui/Notice";
import { SkeletonRows } from "../components/ui/Skeleton";
import { ResearchScopePicker } from "./research/ResearchScopePicker";
import { researchPath, type ResearchDraft } from "../lib/research";
import type { ProjectScope } from "../lib/types";

/**
 * Home. First-run (no accessible workspace) explains the value, offers
 * the read-only sample, and gives one achievable first action: create a
 * workspace (handoff §5). Returning users get their workspaces.
 *
 */
export function Home({ projectsOnly = false, onContinue }: {
  projectsOnly?: boolean; onContinue?: (draft: ResearchDraft) => void;
}) {
  const { client } = useSession();
  const me = useMe();
  const queryClient = useQueryClient();
  const catalog = useWorkspaces();
  const action = useIdempotentAction();
  const [name, setName] = useState("");
  const [createError, setCreateError] = useState<unknown>(null);
  const [scope, setScope] = useState<ProjectScope>({ workspaceId: "", projectId: "" });
  const [objective, setObjective] = useState("");
  const [showRemoved, setShowRemoved] = useState(false);
  const removed = useRemovedWorkspaces(projectsOnly && showRemoved);
  const restore = useMutation({
    mutationFn: (workspaceId: string) => client.changeWorkspaceLifecycle(workspaceId, "restore"),
    onSuccess: async (_, workspaceId) => {
      queryClient.removeQueries({ queryKey: ["workspace", workspaceId] });
      await Promise.all([refreshAfterMutation(queryClient, ["workspaces"]), refreshAfterMutation(queryClient, ["me"])]);
    },
  });

  const workspaces = catalog.data?.items ?? [];
  const writable = workspaces.filter(workspace => {
    const role = me.data?.workspace_roles?.[workspace.id];
    return role === "owner" || role === "developer";
  });

  const createWorkspace = useMutation({
    mutationFn: () =>
      action.run(`create-workspace:${name.trim()}`, (key) => client.createWorkspace(name.trim(), key)),
    onSuccess: (workspace) => {
      void refreshAfterMutation(queryClient, ["workspaces"]);
      void refreshAfterMutation(queryClient, ["me"]);
      queryClient.setQueryData(["workspace", workspace.id], workspace);
      setName("");
      setCreateError(null);
      navigate(`/w/${workspace.id}`);
    },
    onError: (err) => setCreateError(err instanceof ApiError && err.status === 403 && err.code === "LAB_ACTION_DISABLED"
      ? new ApiError({
        ...err.problem,
        title: "Workspace creation is disabled in this local setup",
        detail: "Use an existing workspace where you have permission to create projects. Your data was not changed.",
      })
      : err),
  });

  const fieldErrors = createError instanceof ApiError ? createError.fieldErrors() : {};

  return (
    <div className="mx-auto grid max-w-5xl gap-7">
      {projectsOnly ? <h1 className="workspace-title">Projects</h1> :
        <section className="research-hero grid gap-5 rounded-xl border border-line p-5 sm:p-9">
          <div className="space-y-3">
            <h1 className="text-3xl font-semibold tracking-tight sm:text-5xl">What do you want to discover?</h1>
            <p className="max-w-2xl text-muted">Describe an improvement or question. Recursion helps you scope the work, compare experiments and inspect the evidence.</p>
          </div>
          <form className="grid gap-4 rounded-lg border border-control bg-bg/80 p-4 sm:p-5" onSubmit={event => {
            event.preventDefault();
            if (!objective.trim() || !scope.projectId || !writable.some(workspace => workspace.id === scope.workspaceId)) return;
            onContinue?.({ ...scope, objective: objective.trim() });
            navigate(researchPath(scope));
          }}>
            <Field label="Research objective" htmlFor="home-objective">
              <Textarea id="home-objective" required rows={3} maxLength={1000} value={objective}
                placeholder="For example, reduce inventory export latency while preserving row order."
                onChange={event => setObjective(event.target.value)} />
            </Field>
            <ResearchScopePicker scope={scope} onChange={setScope} workspaces={writable} writeable />
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="flex items-center gap-2 text-sm text-muted"><GitBranch size={16} aria-hidden /> Attach repository source during setup.</p>
              <Button type="submit" variant="primary" className="min-h-11" disabled={!objective.trim() || !scope.projectId}>
                Continue to setup <ArrowRight size={16} aria-hidden />
              </Button>
            </div>
            {catalog.data && !writable.length && <p className="text-sm text-muted">
              Create a project in a workspace you can edit to prepare a research plan.
            </p>}
          </form>
        </section>}

      {me.isError ? <ProblemNotice error={me.error} /> : null}

      {catalog.isPending ? (
        <SkeletonRows rows={3} />
      ) : catalog.isError ? (
        <ProblemNotice error={catalog.error} />
      ) : workspaces.length > 0 ? (
        <section aria-label="Your workspaces" className="grid gap-3">
          <h2 className="text-[15px] font-semibold">Your workspaces</h2>
          {workspaces.map((workspace) => (
            <div
              key={workspace.id}
              className="flex flex-wrap items-center gap-3 rounded-lg border border-line bg-panel px-4 py-3.5"
            >
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium">{workspace.name}</p>
                <p className="tnum truncate font-mono text-[11px] text-subtle">{workspace.id}</p>
              </div>
              <Link to={`/w/${workspace.id}`} className={buttonClass()}>Open <ArrowRight size={15} aria-hidden /></Link>
            </div>
          ))}
        </section>
      ) : (
        <EmptyState
          title="Start with a workspace"
          description="Create a workspace to organize projects, research plans and evidence."
          action={
            <Link to="/sample" className={buttonClass()}><FlaskConical size={15} aria-hidden /> Explore the sample</Link>
          }
        />
      )}

      {projectsOnly && <details onToggle={event => setShowRemoved(event.currentTarget.open)} className="rounded-lg border border-line p-4">
        <summary className="cursor-pointer text-sm font-semibold">Removed workspaces</summary>
        {showRemoved && <div className="mt-3 grid gap-2">
          {removed.isPending ? <SkeletonRows rows={1} /> : removed.isError ? <ProblemNotice error={removed.error} /> : (
            removed.data.items.length ? removed.data.items.map(workspace => <div key={workspace.id} className="flex flex-wrap items-center justify-between gap-2 text-sm">
              <span>{workspace.name}</span><Button disabled={restore.isPending} onClick={() => restore.mutate(workspace.id)} aria-label={`Restore ${workspace.name}`}>Restore</Button>
            </div>) : <p className="text-sm text-muted">No removed workspaces.</p>
          )}
          {restore.error && <ProblemNotice error={restore.error} />}
        </div>}
      </details>}
      <section aria-label="Create workspace" className="rounded-lg border border-line bg-panel p-5">
        <h2 className="text-[15px] font-semibold">Create a workspace</h2>
        <form
          className="mt-3 grid gap-3 sm:grid-cols-[1fr_auto] sm:items-end"
          onSubmit={(event) => {
            event.preventDefault();
            setCreateError(null);
            createWorkspace.mutate();
          }}
        >
          <Field label="Workspace name" htmlFor="workspace-name" error={fieldErrors.name}>
            <Input
              id="workspace-name"
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="e.g. Product research"
              maxLength={120}
            />
          </Field>
          <Button type="submit" variant="primary" disabled={createWorkspace.isPending || !name.trim()}>
            {createWorkspace.isPending ? "Creating…" : "Create workspace"}
          </Button>
        </form>
        {createError ? (
          <div className="mt-3">
            <ProblemNotice error={createError} />
          </div>
        ) : null}
      </section>
    </div>
  );
}
