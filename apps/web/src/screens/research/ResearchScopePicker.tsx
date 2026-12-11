import { useProjects, useWorkspaces } from "../../api/queries";
import { Field } from "../../components/ui/Input";
import { ProblemNotice } from "../../components/ui/Notice";
import { Select } from "../../components/ui/Select";
import { Link } from "../../lib/router";
import type { ProjectScope, WorkspaceView } from "../../lib/types";

function Projects({ workspaceId, projectId, onChange, writeable }: {
  workspaceId: string; projectId: string; onChange: (scope: ProjectScope) => void; writeable: boolean;
}) {
  const projects = useProjects(workspaceId);
  const available = projects.data?.items.filter(project => project.durable && (!writeable || project.status === "active")) ?? [];
  return <div className="min-w-0 space-y-2">
    <Field label="Project" htmlFor="research-project">
      <Select id="research-project" required value={projectId} disabled={projects.isPending}
        onChange={event => onChange({ workspaceId, projectId: event.target.value })}>
        <option value="">{projects.isPending ? "Loading projects…" : "Choose a project"}</option>
        {available.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}
      </Select>
    </Field>
    {projects.isError && <ProblemNotice error={projects.error} />}
    {projects.data && !available.length && <p className="text-sm text-muted">
      No eligible projects. <Link className="text-brand underline" to={`/w/${workspaceId}`}>Open workspace</Link>
    </p>}
  </div>;
}

export function ResearchScopePicker({ scope, onChange, workspaces, writeable = false }: {
  scope: ProjectScope; onChange: (scope: ProjectScope) => void; workspaces?: WorkspaceView[]; writeable?: boolean;
}) {
  const catalog = useWorkspaces();
  const available = workspaces ?? catalog.data?.items ?? [];
  return <div className="grid gap-3 sm:grid-cols-2">
    <Field label="Workspace" htmlFor="research-workspace">
      <Select id="research-workspace" required value={scope.workspaceId} disabled={catalog.isPending}
        onChange={event => onChange({ workspaceId: event.target.value, projectId: "" })}>
        <option value="">{catalog.isPending ? "Loading workspaces…" : "Choose a workspace"}</option>
        {available.map(workspace => <option key={workspace.id} value={workspace.id}>{workspace.name}</option>)}
      </Select>
    </Field>
    {scope.workspaceId && available.some(workspace => workspace.id === scope.workspaceId) &&
      <Projects key={scope.workspaceId} {...scope} onChange={onChange} writeable={writeable} />}
    {!workspaces && catalog.isError && <ProblemNotice error={catalog.error} />}
  </div>;
}
