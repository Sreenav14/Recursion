import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { refreshAfterMutation, useMe, useProject } from "../api/queries";
import { useSession } from "../api/session";
import type { ProjectScope } from "../lib/types";
import { Link, navigate } from "../lib/router";
import { researchPath } from "../lib/research";
import { ApiError } from "../lib/problem";
import { ProblemNotice } from "../components/ui/Notice";
import { SkeletonRows } from "../components/ui/Skeleton";
import { Chip } from "../components/ui/Status";
import { Tabs } from "../components/ui/Tabs";
import { Button, buttonClass } from "../components/ui/Button";
import { Dialog } from "../components/ui/Dialog";
import { Field, Input } from "../components/ui/Input";
import { BenchmarksTab } from "./project/BenchmarksTab";
import { CampaignsTab } from "./project/CampaignsTab";
import { ReportsTab } from "./project/ReportsTab";
import { SourcesTab } from "./project/SourcesTab";
import { DurableKnowledgeTab } from "./project/DurableKnowledgeTab";

type TabId = "knowledge" | "benchmarks" | "campaigns" | "reports";

function projectTab(): TabId {
  const tab = new URLSearchParams(window.location.search).get("tab");
  return tab === "knowledge" || tab === "benchmarks" || tab === "reports" ? tab : "campaigns";
}
/**
 * Project home (handoff §5): Knowledge / Benchmarks / Campaigns /
 * Reports. Knowledge is the project's source corpus (the API's sources
 * surface); Reports carries published campaign reports plus the
 * evidence-artifact registry.
 */
export function ProjectScreen({ scope }: { scope: ProjectScope }) {
  const project = useProject(scope);
  const role = useMe().data?.workspace_roles?.[scope.workspaceId];
  const { client } = useSession();
  const cache = useQueryClient();
  const workers = useQuery({
    queryKey: ["workers", scope.workspaceId, scope.projectId],
    queryFn: () => client.getWorkerCapabilities(scope),
    enabled: project.data?.durable === true,
    refetchInterval: 15_000,
  });
  const [rename, setRename] = useState("");
  const [archiving, setArchiving] = useState(false);
  const update = useMutation({
    mutationFn: (change: { name?: string; status?: "archived" | "active" }) => client.patchProject(scope, change),
    onSuccess: (view) => {
      cache.setQueryData(["project", scope.workspaceId, scope.projectId], view);
      setRename("");
      setArchiving(false);
      return refreshAfterMutation(cache, ["projects", scope.workspaceId]);
    },
  });
  const [tab, setTab] = useState<TabId>(projectTab);
  useEffect(() => {
    const sync = () => setTab(projectTab());
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, []);

  if (project.isPending) return <SkeletonRows rows={3} />;
  if (project.isError) {
    const missing = project.error instanceof ApiError && project.error.status === 404;
    return (
      <div className="grid gap-4">
        <h1 className="text-2xl font-semibold tracking-tight">{missing ? "Project not found" : "Could not load project"}</h1>
        <ProblemNotice error={project.error} />
        <div className="flex flex-wrap items-center gap-3">
          {!missing && <Button disabled={project.isFetching} onClick={() => void project.refetch()}>Retry project</Button>}
          <Link className="text-brand underline" to={`/w/${encodeURIComponent(scope.workspaceId)}`}>Back to workspace</Link>
        </div>
      </div>
    );
  }

  return (
    <div className="grid min-w-0 grid-cols-1 gap-6">
      <header className="border-b border-line pb-5">
        <Link to={`/w/${encodeURIComponent(scope.workspaceId)}`}
          className="text-xs font-medium text-brand underline-offset-4 hover:underline">Back to workspace</Link>
        <p className="mt-3 text-xs font-medium text-muted">Project overview</p>
        <div className="flex flex-wrap items-center gap-2.5">
          <h1 className="workspace-title">{project.data.name}</h1>
          <Chip tone={project.data.status === "active" ? "positive" : "neutral"}>
            {project.data.status === "active" ? "Active" : project.data.status === "archived" ? "Archived" : project.data.status}
          </Chip>
        </div>
        <p className="mt-1 text-sm text-muted">
          {project.data.status === "archived"
            ? "This project is archived. Its research records and files are retained."
            : "Find this project's sources, campaigns, benchmarks and reports."}
        </p>
        <div aria-label="Project actions" className="mt-3 flex flex-wrap gap-2">
          {project.data.durable && project.data.status === "active" && (role === "owner" || role === "developer") && (
            <Link className={buttonClass("primary", "min-h-11")} to={researchPath(scope)}>New research</Link>
          )}
          {role === "owner" && project.data.status === "active" && (
            <Button variant="danger" className="min-h-11" disabled={update.isPending}
              onClick={() => { update.reset(); setArchiving(true); }}>Archive project</Button>
          )}
          {role === "owner" && project.data.status === "archived" && (
            <Button className="min-h-11" disabled={update.isPending}
              onClick={() => { update.reset(); update.mutate({ status: "active" }); }}>Restore project</Button>
          )}
        </div>
        {role === "owner" && project.data.status === "archived" && update.error && <ProblemNotice error={update.error} />}
      </header>
      <Tabs
        tabs={[
          { id: "knowledge", label: "Knowledge" },
          { id: "benchmarks", label: "Benchmarks" },
          { id: "campaigns", label: "Campaigns" },
          { id: "reports", label: "Reports" },
        ]}
        active={tab}
        onChange={(next) => {
          const search = new URLSearchParams(window.location.search);
          if (next === "campaigns") search.delete("tab");
          else search.set("tab", next);
          navigate(window.location.pathname + (search.size ? `?${search}` : ""));
        }}
        label="Project sections"
        appearance="studio"
        manualActivation
      >
        {tab === "knowledge" && (project.data.durable
          ? <SourcesTab key={scope.projectId} scope={scope} archived={project.data.status === "archived"}
              semanticSearch={<DurableKnowledgeTab scope={scope} archived={project.data.status === "archived"} />} />
          : <SourcesTab scope={scope} archived={project.data.status === "archived"} />)}
        {tab === "benchmarks" && <BenchmarksTab scope={scope} durable={project.data.durable} archived={project.data.status === "archived"} />}
        {tab === "campaigns" && <CampaignsTab scope={scope} archived={project.data.status === "archived"} durable={project.data.durable} />}
        {tab === "reports" && <ReportsTab scope={scope} durable={project.data.durable}
          archived={project.data.status === "archived"} />}
      </Tabs>
      {(project.data.durable || (project.data.status === "active" && (role === "owner" || role === "developer"))) && (
        <section aria-label="Project management" className="studio-panel grid gap-4 p-4 sm:p-5">
          <h2 className="studio-heading">Project management</h2>
          {project.data.durable && <details className="text-sm">
            <summary className="w-fit cursor-pointer font-medium">Campaign and indexing workers</summary>
            <p className="mt-1 text-muted">Objective research and experiment readiness are shown on the research plan.</p>
            {workers.isError && <ProblemNotice error={workers.error} />}
            {workers.isPending && <p role="status">Checking workers…</p>}
            <ul className="mt-2 grid gap-1 sm:grid-cols-2">
              {workers.data?.map(worker => <li key={worker.capability} className="flex gap-2">
                <span>{worker.capability}</span><Chip tone={worker.state === "ready" ? "positive" : "neutral"}>{worker.state}</Chip>
                {worker.pending > 0 && <span className="text-muted">{worker.pending} pending</span>}
              </li>)}
            </ul>
          </details>}
          {project.data.status === "active" && (role === "owner" || role === "developer") && (
            <details className="text-sm">
              <summary className="w-fit cursor-pointer font-medium">Rename project</summary>
              <form className="mt-2 flex flex-wrap items-end gap-2" onSubmit={event => {
                event.preventDefault();
                if (rename.trim() && !update.isPending) update.mutate({ name: rename.trim() });
              }}>
                <Field label="Project name" htmlFor="rename-project">
                  <Input id="rename-project" value={rename} placeholder={project.data.name} maxLength={120}
                    onChange={event => setRename(event.target.value)} />
                </Field>
                <Button type="submit" disabled={!rename.trim() || update.isPending}>Rename</Button>
              </form>
              {!archiving && update.error && <ProblemNotice error={update.error} />}
            </details>
          )}
        </section>
      )}
      {role === "owner" && project.data.status === "active" && (
        <Dialog open={archiving} title="Archive project?" onClose={() => setArchiving(false)}
          footer={<><Button disabled={update.isPending} onClick={() => setArchiving(false)}>No, keep project</Button>
            <Button variant="danger" disabled={update.isPending}
              onClick={() => update.mutate({ status: "archived" })}>Yes, archive</Button></>}>
          <p className="break-words text-sm">This archives {project.data.name}. Its research and files are kept, and an owner can restore it.</p>
          {update.error && <ProblemNotice error={update.error} />}
        </Dialog>
      )}
      <details className="border-t border-line pt-3 text-xs text-muted">
        <summary className="w-fit cursor-pointer">Project identifiers</summary>
        <dl className="mt-2 grid gap-x-3 gap-y-1 sm:grid-cols-[max-content_minmax(0,1fr)]">
          <dt>Project ID</dt><dd className="break-all font-mono">{project.data.id}</dd>
          <dt>Workspace ID</dt><dd className="break-all font-mono">{scope.workspaceId}</dd>
          {project.data.domain && <><dt>Domain</dt><dd className="break-words">{project.data.domain}</dd></>}
        </dl>
      </details>
    </div>
  );
}
