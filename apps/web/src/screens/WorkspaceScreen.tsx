import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowRight } from "lucide-react";
import { useState } from "react";
import { refreshAfterMutation, useMe, useProjects, useWorkspace } from "../api/queries";
import { useSession } from "../api/session";
import { ApiError } from "../lib/problem";
import { useIdempotentAction } from "../lib/idempotency";
import { Link } from "../lib/router";
import { Button, buttonClass } from "../components/ui/Button";
import { EmptyState } from "../components/ui/EmptyState";
import { Field, Input } from "../components/ui/Input";
import { ProblemNotice } from "../components/ui/Notice";
import { SkeletonRows } from "../components/ui/Skeleton";
import { Chip } from "../components/ui/Status";
import { WorkspaceMembers } from "../components/WorkspaceMembers";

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
      </div>
    );
  }

  const fieldErrors = createError instanceof ApiError ? createError.fieldErrors() : {};

  return (
    <div className="grid gap-8">
      <div>
        <h1 className="text-[29px] font-semibold tracking-tight">{workspace.data.name}</h1>
        <p className="tnum mt-1 font-mono text-[11px] text-subtle">{workspace.data.id}</p>
      </div>

      <section aria-label="Projects" className="grid gap-3">
        <h2 className="text-[15px] font-semibold">Projects</h2>
        {projects.isPending ? (
          <SkeletonRows rows={2} />
        ) : projects.isError ? (
          <ProblemNotice error={projects.error} />
        ) : projects.data.items.length === 0 ? (
          <EmptyState
            title="No projects yet"
            description="A project scopes one retrieval system: its sources, benchmarks and campaigns all live inside it. Create the first project to continue."
          />
        ) : (
          projects.data.items.map((project) => (
            <div
              key={project.id}
              className="flex flex-wrap items-center gap-3 rounded-lg border border-line bg-panel px-4 py-3.5"
            >
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium">{project.name}</p>
                <p className="tnum truncate font-mono text-[11px] text-subtle">{project.id}</p>
              </div>
              <Chip>{project.domain}</Chip>
              <Chip tone={project.status === "active" ? "positive" : "neutral"}>{project.status}</Chip>
              <Link to={`/w/${workspaceId}/p/${project.id}`} className={buttonClass()}>Open <ArrowRight size={15} aria-hidden /></Link>
            </div>
          ))
        )}
      </section>

      {(role === "owner" || role === "developer") && <section aria-label="Create project" className="rounded-lg border border-line bg-panel p-5">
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
    </div>
  );
}
