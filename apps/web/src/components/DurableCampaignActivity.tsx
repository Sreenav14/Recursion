import { useQuery } from "@tanstack/react-query";
import { useSession } from "../api/session";
import type { CampaignScope } from "../lib/types";
import { ProblemNotice } from "./ui/Notice";

type Agent = { id: string; role: string; objective: string; status: string };
type Task = { id: string; agent_id: string; objective: string; status: string; summary: string | null };
type Finding = { id: string; title: string; body: string; kind: string };

export function DurableCampaignActivity({ scope, live }: { scope: CampaignScope; live: boolean }) {
  const { client } = useSession();
  const query = useQuery({
    queryKey: ["research-activity", scope.workspaceId, scope.projectId, scope.campaignId],
    queryFn: async () => {
      const [agents, tasks, findings] = await Promise.all([
        client.campaignActivity<Agent>(scope, "agents"),
        client.campaignActivity<Task>(scope, "tasks"),
        client.campaignActivity<Finding>(scope, "findings"),
      ]);
      return { agents, tasks, findings };
    },
    refetchInterval: live ? 3000 : false,
  });
  if (query.isError) return <ProblemNotice error={query.error} />;
  if (query.isPending) return <p role="status" className="text-sm">Loading research activity…</p>;
  const { agents, tasks, findings } = query.data;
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
    </details>
  );
}
