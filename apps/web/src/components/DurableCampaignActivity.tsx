import { useInfiniteQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useSession } from "../api/session";
import type { CampaignScope } from "../lib/types";
import { ApiError } from "../lib/problem";
import { ProblemNotice } from "./ui/Notice";
import { Button } from "./ui/Button";
import { Dialog } from "./ui/Dialog";

type Agent = { id: string; role: string; objective: string; status: string };
type Task = { id: string; agent_id: string; objective: string; status: string; summary: string | null };
type Finding = { id: string; title: string; body: string; kind: string };

export function DurableCampaignActivity({ scope, live, section }: {
  scope: CampaignScope; live: boolean; section: "agents" | "findings";
}) {
  const { client } = useSession();
  const [selected, setSelected] = useState<string>();
  const inspectorTrigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (selected === undefined && inspectorTrigger.current) {
      inspectorTrigger.current.focus();
      inspectorTrigger.current = null;
    }
  }, [selected]);
  const query = useInfiniteQuery({
    queryKey: ["research-activity", scope.workspaceId, scope.projectId, scope.campaignId, section],
    initialPageParam: { agents: null, tasks: null, findings: null } as {
      agents: string | null; tasks: string | null; findings: string | null;
    },
    queryFn: async ({ pageParam, signal }) => {
      const firstPage = !pageParam.agents && !pageParam.tasks && !pageParam.findings;
      const [agents, tasks, findings] = await Promise.all([
        section === "agents" && (firstPage || pageParam.agents)
          ? client.campaignActivity<Agent>(scope, "agents", pageParam.agents ?? undefined, signal) : null,
        section === "agents" && (firstPage || pageParam.tasks)
          ? client.campaignActivity<Task>(scope, "tasks", pageParam.tasks ?? undefined, signal) : null,
        section === "findings" && (firstPage || pageParam.findings)
          ? client.campaignActivity<Finding>(scope, "findings", pageParam.findings ?? undefined, signal) : null,
      ]);
      return { agents, tasks, findings };
    },
    getNextPageParam: ({ agents, tasks, findings }) => {
      const next = {
        agents: agents?.next_cursor ?? null, tasks: tasks?.next_cursor ?? null, findings: findings?.next_cursor ?? null,
      };
      return next.agents || next.tasks || next.findings ? next : undefined;
    },
    refetchInterval: ({ state }) => live && (state.data?.pages.length ?? 0) <= 1 ? 3000 : false,
  });
  const inaccessible = query.error instanceof ApiError && [401, 403, 404].includes(query.error.status);
  if (query.isError && (!query.data || inaccessible)) return <ProblemNotice error={query.error} />;
  if (query.isPending) return <p role="status" className="text-sm">Loading research activity…</p>;
  const pages = query.data?.pages ?? [];
  const agents = pages.flatMap(page => page.agents?.items ?? []);
  const tasks = pages.flatMap(page => page.tasks?.items ?? []);
  const findings = pages.flatMap(page => page.findings?.items ?? []);
  const inspecting = agents.find(agent => agent.id === selected);
  return (
    <section className="grid gap-3 rounded-xl border border-line bg-panel p-4 text-sm sm:p-5">
      <h2 className="text-lg font-semibold">{section === "agents" ? "Research specialists" : "Research findings"}</h2>
      {query.error && !inspecting && <ProblemNotice error={query.error} />}
      {section === "agents" && (agents.length ? <ul className="grid gap-2">
        {agents.map(agent => <li key={agent.id} className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-line p-3">
          <div className="min-w-0"><h3 className="break-words font-semibold">{agent.role}</h3>
            <p className="break-words text-muted">{agent.objective}</p>
            <p className="break-words text-xs text-muted">Status: {agent.status.replaceAll("_", " ")}</p></div>
          <Button onClick={event => {
            inspectorTrigger.current = event.currentTarget;
            setSelected(agent.id);
          }} aria-label={`Inspect ${agent.role}`}>Inspect</Button>
        </li>)}
      </ul> : <p className="text-muted">No specialists have been recorded.</p>)}
      {section === "findings" && (findings.length ? <ul className="divide-y divide-line">
        {findings.map(finding => <li key={finding.id} className="grid gap-1 py-3">
          <h3 className="break-words font-semibold">{finding.title}</h3>
          <p className="break-words text-xs text-muted">{finding.kind.replaceAll("_", " ")}</p>
          <p className="whitespace-pre-wrap break-words">{finding.body}</p>
        </li>)}
      </ul> : <p className="text-muted">No findings have been published.</p>)}
      {inspecting && <Dialog open title={inspecting.role} onClose={() => setSelected(undefined)}>
        <p className="break-words">{inspecting.objective}</p>
        <p className="mt-1 text-sm text-muted">Status · {inspecting.status}</p>
        <ul className="mt-3 space-y-3">{tasks.filter(task => task.agent_id === inspecting.id).map(task =>
          <li key={task.id} className="break-words border-t border-line pt-2">{task.status} · {task.summary ?? task.objective}</li>)}</ul>
        {!tasks.some(task => task.agent_id === inspecting.id) && <p className="mt-2 text-sm text-muted">There are no loaded tasks for this specialist.</p>}
        {query.error && <ProblemNotice error={query.error} />}
        {query.hasNextPage && <Button className="mt-3" disabled={query.isFetching} onClick={() => void query.fetchNextPage()}>Load more activity</Button>}
      </Dialog>}
      {query.hasNextPage && <Button disabled={query.isFetching} onClick={() => void query.fetchNextPage()}>
        {query.isFetchingNextPage ? "Loading more activity…" : "Load more activity"}
      </Button>}
    </section>
  );
}
