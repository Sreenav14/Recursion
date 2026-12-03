import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { refreshAfterMutation, useMe, useProject } from "../api/queries";
import { useSession } from "../api/session";
import type { ProjectScope } from "../lib/types";
import { navigate } from "../lib/router";
import { ApiError } from "../lib/problem";
import { ProblemNotice } from "../components/ui/Notice";
import { SkeletonRows } from "../components/ui/Skeleton";
import { Chip } from "../components/ui/Status";
import { Tabs } from "../components/ui/Tabs";
import { Button } from "../components/ui/Button";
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
    mutationFn: (change: { name?: string; status?: "archived" }) => client.patchProject(scope, change),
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
      </div>
    );
  }

  return (
    <div className="grid min-w-0 grid-cols-1 gap-6">
      <div>
        <div className="flex flex-wrap items-center gap-2.5">
          <h1 className="text-[29px] font-semibold tracking-tight">{project.data.name}</h1>
          <Chip>{project.data.domain}</Chip>
          <Chip tone={project.data.status === "archived" ? "neutral" : "positive"}>{project.data.status}</Chip>
        </div>
        <p className="tnum mt-1 font-mono text-[11px] text-subtle">{project.data.id}</p>
      </div>
      {project.data.durable && <details className="text-sm">
        <summary>Worker status</summary>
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
          <summary>Project settings</summary>
          <form className="mt-2 flex flex-wrap items-end gap-2" onSubmit={event => {
            event.preventDefault();
            if (rename.trim() && !update.isPending) update.mutate({ name: rename.trim() });
          }}>
            <Field label="Project name" htmlFor="rename-project">
              <Input id="rename-project" value={rename} placeholder={project.data.name} maxLength={120}
                onChange={event => setRename(event.target.value)} />
            </Field>
            <Button type="submit" disabled={!rename.trim() || update.isPending}>Rename</Button>
            {role === "owner" && <Button onClick={() => { update.reset(); setArchiving(true); }}>Archive project</Button>}
          </form>
          {!archiving && update.error && <ProblemNotice error={update.error} />}
        </details>
      )}
      <Dialog open={archiving} title="Archive this project?" onClose={() => setArchiving(false)}
        footer={<><Button disabled={update.isPending} onClick={() => setArchiving(false)}>Keep project</Button>
          <Button variant="danger" disabled={update.isPending}
            onClick={() => update.mutate({ status: "archived" })}>Archive project</Button></>}>
        <p className="text-sm">The project becomes read-only.</p>
        {update.error && <ProblemNotice error={update.error} />}
      </Dialog>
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
    </div>
  );
}
