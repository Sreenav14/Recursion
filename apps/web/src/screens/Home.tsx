import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, FlaskConical, GitBranch, Layers3, Plus, Sparkles } from "lucide-react";
import "./dashboard.css";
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

  const canContinue = Boolean(objective.trim() && scope.projectId && writable.some(workspace => workspace.id === scope.workspaceId));
  const fieldErrors = createError instanceof ApiError ? createError.fieldErrors() : {};

  return (
    <div className="mx-auto grid w-full max-w-5xl grid-cols-1 gap-6">
      {projectsOnly ? <header className="directory-banner surface-card">
        <span className="icon-tile"><Layers3 size={21} aria-hidden /></span>
        <div>
          <h1 className="workspace-title">Projects</h1>
          <p className="mt-1 text-sm text-muted">Open a workspace to find a project or start a new one.</p>
        </div>
      </header> :
        <section className="discovery-composer">
          <header className="discovery-banner">
            <div className="min-w-0">
              <p className="eyebrow flex items-center gap-2"><Sparkles size={16} aria-hidden /> Research assistant</p>
              <h1 className="workspace-title">What would you like to research?</h1>
              <p className="max-w-lg text-sm leading-relaxed">Describe your goal. Review a proposed plan and any available cost estimates before your agents start work.</p>
            </div>
          </header>
          {(!catalog.data || !me.data || writable.length > 0) && <form className="grid gap-4 p-5 sm:px-7 sm:py-6" onSubmit={event => {
            event.preventDefault();
            if (!canContinue) return;
            onContinue?.({ ...scope, objective: objective.trim() });
            navigate(researchPath(scope));
          }}>
            <Field label="Research objective" htmlFor="home-objective">
              <Textarea id="home-objective" required rows={3} maxLength={1000} value={objective}
                placeholder="What would you like to investigate, build, or improve?"
                aria-describedby="home-objective-help"
                onKeyDown={event => {
                  if (event.key !== "Enter" || !(event.ctrlKey || event.metaKey) || event.nativeEvent.isComposing) return;
                  event.preventDefault();
                  if (canContinue) event.currentTarget.form?.requestSubmit();
                }}
                onChange={event => setObjective(event.target.value)} />
            </Field>
            <p id="home-objective-help" className="text-xs text-muted">Refreshing clears this unsaved objective. Ctrl or Command + Enter continues to setup without starting research.</p>
            <div className="discovery-scope">
              <ResearchScopePicker scope={scope} onChange={setScope} workspaces={writable} writeable />
              <Button type="submit" variant="primary" className="discovery-continue min-h-11" disabled={!canContinue}>
                Continue to plan setup <ArrowRight size={16} aria-hidden />
              </Button>
            </div>
            <p className="flex items-center gap-2 text-xs text-muted"><GitBranch size={14} aria-hidden /> You can attach a repository during setup.</p>
          </form>}
          {catalog.data && me.data && !writable.length && <p id="home-research-access" tabIndex={-1} className="p-5 text-sm text-muted">
            {workspaces.length ? "You have read-only access. Ask an owner for permission to create research plans."
              : "Create a workspace and a project to prepare your first research plan."}
          </p>}
        </section>}

      {me.isError ? <ProblemNotice error={me.error} /> : null}

      {catalog.isPending ? (
        <SkeletonRows rows={3} />
      ) : catalog.isError ? (
        <ProblemNotice error={catalog.error} />
      ) : workspaces.length > 0 ? (
        <section aria-label="Your workspaces" className="grid gap-3">
          <h2 className="studio-heading">Your workspaces <span className="directory-count">{workspaces.length}</span></h2>
          <div className="directory-tiles">
          {workspaces.map((workspace, index) => (
            <Link key={workspace.id} to={`/w/${workspace.id}`} className="directory-tile surface-card" aria-label={`Open ${workspace.name}`}>
              <span className={`icon-tile ${["teal", "", "coral"][index % 3]}`} aria-hidden><Layers3 size={19} /></span>
              <div className="min-w-0 flex-1">
                <p className="truncate font-semibold" title={workspace.name}>{workspace.name}</p>
                <p className="text-xs capitalize text-muted" title={workspace.id}>{me.data?.workspace_roles?.[workspace.id] ?? "Workspace"}</p>
              </div>
              <span className="flex items-center gap-2 text-sm font-medium text-brand">Open <ArrowRight size={15} aria-hidden /></span>
            </Link>
          ))}
          </div>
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
      <section aria-label="Create workspace" className="surface-card p-5">
        <h2 className="studio-heading flex items-center gap-2"><Plus size={18} className="text-brand" aria-hidden />Create a workspace</h2>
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
          <Button type="submit" variant={projectsOnly || !workspaces.length ? "primary" : "default"} disabled={createWorkspace.isPending || !name.trim()}>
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
