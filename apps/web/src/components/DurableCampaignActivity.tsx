import { useInfiniteQuery } from "@tanstack/react-query";
import { useSession } from "../api/session";
import type { CampaignScope } from "../lib/types";
import { ProblemNotice } from "./ui/Notice";
import { Button } from "./ui/Button";

type Agent = { id: string; role: string; objective: string; status: string };
type Task = { id: string; agent_id: string; objective: string; status: string; summary: string | null };
type Finding = { id: string; title: string; body: string; kind: string };

export function DurableCampaignActivity({ scope, live }: { scope: CampaignScope; live: boolean }) {
  const { client } = useSession();
  const query = useInfiniteQuery({
    queryKey: ["research-activity", scope.workspaceId, scope.projectId, scope.campaignId],
    initialPageParam: { agents: null, tasks: null, findings: null } as {
      agents: string | null; tasks: string | null; findings: string | null;
    },
    queryFn: async ({ pageParam, signal }) => {
      const firstPage = !pageParam.agents && !pageParam.tasks && !pageParam.findings;
      const [agents, tasks, findings] = await Promise.all([
        firstPage || pageParam.agents
          ? client.campaignActivity<Agent>(scope, "agents", pageParam.agents ?? undefined, signal) : null,
        firstPage || pageParam.tasks
          ? client.campaignActivity<Task>(scope, "tasks", pageParam.tasks ?? undefined, signal) : null,
        firstPage || pageParam.findings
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
  if (query.isError) return <ProblemNotice error={query.error} />;
  if (query.isPending) return <p role="status" className="text-sm">Loading research activity…</p>;
  const agents = query.data.pages.flatMap(page => page.agents?.items ?? []);
  const tasks = query.data.pages.flatMap(page => page.tasks?.items ?? []);
  const findings = query.data.pages.flatMap(page => page.findings?.items ?? []);
  if (!agents.length && !findings.length) return null;
  return (
    <details className="grid gap-2 rounded-lg border border-line bg-panel p-4 text-sm">
      <summary>Agents and findings</summary>
      {agents.map(agent => <section key={agent.id} className="mt-3">
        <h3 className="font-semibold">{agent.role} · {agent.status}</h3>
        <p>{agent.objective}</p>
        <ul className="mt-1 list-disc pl-5">{tasks.filter(task => task.agent_id === agent.id).map(task =>
          <li key={task.id}>{task.status} · {task.summary ?? task.objective}</li>)}</ul>
      </section>)}
      {!!findings.length && <section className="mt-4">
        <h3 className="font-semibold">Findings</h3>
        <ul className="mt-1 list-disc pl-5">{findings.map(finding =>
          <li key={finding.id}>{finding.title} · {finding.body}</li>)}</ul>
      </section>}
      {query.hasNextPage && <Button disabled={query.isFetching} onClick={() => void query.fetchNextPage()}>
        {query.isFetchingNextPage ? "Loading more activity…" : "Load more activity"}
      </Button>}
    </details>
  );
}
