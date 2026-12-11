import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowRight } from "lucide-react";
import { useState } from "react";
import { refreshAfterMutation, useMe, useProjects, useWorkspace } from "../api/queries";
import { useSession } from "../api/session";
import { ApiError } from "../lib/problem";
import { useIdempotentAction } from "../lib/idempotency";
import { Link, navigate } from "../lib/router";
import { Button, buttonClass } from "../components/ui/Button";
import { Dialog } from "../components/ui/Dialog";
import { EmptyState } from "../components/ui/EmptyState";
import { Field, Input } from "../components/ui/Input";
import { ProblemNotice } from "../components/ui/Notice";
import { SkeletonRows } from "../components/ui/Skeleton";
import { Chip } from "../components/ui/Status";
import { WorkspaceMembers } from "../components/WorkspaceMembers";
import { researchPath } from "../lib/research";

/** Projects within one workspace: list, create, open (handoff §5). */
export function WorkspaceScreen({ workspaceId }: { workspaceId: string }) {
  const { client } = useSession();
  const queryClient = useQueryClient();
  const workspace = useWorkspace(workspaceId);
  const projects = useProjects(workspaceId);
  const role = useMe().data?.workspace_roles?.[workspaceId];
  const action = useIdempotentAction();
  const [name, setName] = useState("");
  const [createError, setCreateError] = useState<unknown>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const removeWorkspace = useMutation({
    mutationFn: () => client.changeWorkspaceLifecycle(workspaceId, "remove"),
    onSuccess: async () => {
      setConfirmDelete(false);
      navigate("/projects");
      await Promise.all([refreshAfterMutation(queryClient, ["workspaces"]), refreshAfterMutation(queryClient, ["me"])]);
      queryClient.removeQueries({ queryKey: ["workspace", workspaceId] });
    },
  });

  const createProject = useMutation({
    mutationFn: () =>
      action.run(`create-project:${workspaceId}:${name.trim()}`,
        (key) => client.createProject(workspaceId, name.trim(), key)),
    onSuccess: () => {
      setName("");
      setCreateError(null);
      return refreshAfterMutation(queryClient, ["projects", workspaceId]);
    },
    onError: (err) => setCreateError(err),
  });

  if (workspace.isPending) return <SkeletonRows rows={3} />;
  if (workspace.isError) {
    const missing = workspace.error instanceof ApiError && workspace.error.status === 404;
    return (
      <div className="grid gap-4">
        <h1 className="text-2xl font-semibold tracking-tight">{missing ? "Workspace not found" : "Could not load workspace"}</h1>
        <ProblemNotice error={workspace.error} />
        <div className="flex flex-wrap items-center gap-3">
          {!missing && <Button disabled={workspace.isFetching} onClick={() => void workspace.refetch()}>Retry workspace</Button>}
          <Link className="text-brand underline" to="/projects">All workspaces</Link>
        </div>
      </div>
    );
  }

  const fieldErrors = createError instanceof ApiError ? createError.fieldErrors() : {};

  return (
    <div className="grid gap-8">
      <header className="border-b border-line pb-5">
        <Link to="/projects" className="text-xs font-medium text-brand underline-offset-4 hover:underline">All workspaces</Link>
        <p className="mt-3 text-xs font-medium text-muted">Workspace</p>
        <h1 className="workspace-title">{workspace.data.name}</h1>
        <p className="mt-1 text-sm text-muted">Projects and research records in this workspace.</p>
      </header>

      <section aria-label="Projects" className="grid gap-3">
        <h2 className="text-[15px] font-semibold">Projects</h2>
        {projects.isPending ? (
          <SkeletonRows rows={2} />
        ) : projects.isError ? (
          <div className="grid justify-items-start gap-3">
            <ProblemNotice error={projects.error} />
            <Button disabled={projects.isFetching} onClick={() => void projects.refetch()}>Retry projects</Button>
          </div>
        ) : projects.data.items.length === 0 ? (
          <EmptyState
            title="No projects yet"
            description="A project keeps objectives, sources, experiments and evidence together. Create a project to begin."
          />
        ) : (
          <ul className="divide-y divide-line border-y border-line">
            {projects.data.items.map((project) => (
              <li key={project.id} className="grid gap-1 py-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <Link to={`/w/${encodeURIComponent(workspaceId)}/p/${encodeURIComponent(project.id)}`}
                      className="break-words text-sm font-medium text-brand underline-offset-4 hover:underline">{project.name}</Link>
                    <Chip tone={project.status === "active" ? "positive" : "neutral"}>
                      {project.status === "active" ? "Active" : project.status === "archived" ? "Archived" : project.status}
                    </Chip>
                  </div>
                  <p className="text-xs text-muted">{project.durable ? "Research, sources and reports" : "Project resources"}</p>
                </div>
                {project.durable && <Link to={researchPath({ workspaceId, projectId: project.id })} className={buttonClass("ghost", "min-h-11 justify-self-start")}
                  aria-label={`Open research for ${project.name}`}>
                  Open research <ArrowRight size={15} aria-hidden />
                </Link>}
              </li>
            ))}
          </ul>
        )}
      </section>

      {(role === "owner" || role === "developer") && <section aria-label="Create project" className="border-t border-line pt-4">
        <h2 className="text-[15px] font-semibold">Create a project</h2>
        <form
          className="mt-3 grid gap-3 sm:grid-cols-[1fr_auto] sm:items-end"
          onSubmit={(event) => {
            event.preventDefault();
            setCreateError(null);
            createProject.mutate();
          }}
        >
          <Field label="Project name" htmlFor="project-name" error={fieldErrors.name}>
            <Input
              id="project-name"
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="e.g. Help-center search"
              maxLength={120}
            />
          </Field>
          <Button type="submit" variant="primary" disabled={createProject.isPending || !name.trim()}>
            {createProject.isPending ? "Creating…" : "Create project"}
          </Button>
        </form>
        {createError ? (
          <div className="mt-3">
            <ProblemNotice error={createError} />
          </div>
        ) : null}
      </section>}
      {role === "owner" && <WorkspaceMembers workspace={workspaceId} />}
      {role === "owner" && workspace.data.durable && <section aria-label="Workspace management" className="grid justify-items-start gap-2 border-t border-line pt-4">
        <h2 className="text-[15px] font-semibold">Workspace management</h2>
        <p className="text-sm text-muted">Deleting from the workspace list hides it from members. It does not erase its projects or files.</p>
        <Button onClick={() => { removeWorkspace.reset(); setConfirmDelete(true); }}>Delete workspace</Button>
        <Dialog open={confirmDelete} title="Delete workspace?" onClose={() => setConfirmDelete(false)} footer={
          <Button disabled={removeWorkspace.isPending} onClick={() => removeWorkspace.mutate()}>
            {removeWorkspace.isPending ? "Removing…" : "Remove workspace"}
          </Button>
        }>
          <p className="text-sm">This hides {workspace.data.name} and its projects from all members. Owners can restore it from Projects. Research and files are retained.</p>
          {removeWorkspace.error && <ProblemNotice error={removeWorkspace.error} />}
        </Dialog>
      </section>}
      <details className="border-t border-line pt-3 text-xs text-muted">
        <summary className="w-fit cursor-pointer">Workspace identifier</summary>
        <code className="mt-2 block break-all">{workspace.data.id}</code>
      </details>
    </div>
  );
}
