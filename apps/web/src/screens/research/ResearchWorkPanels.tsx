import type { ReactNode } from "react";
import { Bot, ClipboardCheck, Code2, FileText, FlaskConical, Workflow } from "lucide-react";
import { AgentFace } from "../../components/ui/AgentFace";
import type { ResearchExperimentIteration, ResearchRun } from "../../lib/research";
import { Link } from "../../lib/router";
import {
  ExperimentalCode, hasIndependentExperimentResult, ObjectiveAgents, objectiveAgents, objectiveSources, record, records, text,
} from "./ObjectiveRunViews";

type Study = Record<string, unknown> | null;
type WorkPanelProps = { study: Study; run?: ResearchRun | null; recordId?: string; path?: string };
type StageTone = "ready" | "active" | "quiet" | "attention";
type Stage = { title: string; state: string; detail: string; icon: typeof Bot; tone?: StageTone };

const stageTone: Record<StageTone, string> = {
  ready: "text-positive", active: "text-brand", quiet: "text-muted", attention: "text-failure",
};
const hash = (value: unknown): value is string => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
const active = new Set(["dispatching", "queued", "running", "reconciling"]);
const attention = new Set(["failed", "rejected", "skipped", "unsettled", "cancelled"]);
const submitted = new Set(["investigated", "succeeded"]);

function WorkLedger({ stages, label }: { stages: readonly Stage[]; label: string }) {
  return <dl aria-label={label} className="my-2 grid min-w-0 gap-3 md:grid-cols-3">
    {stages.map(({ title, state, detail, tone = "quiet", icon: Icon }) =>
      <div key={title} className="grid min-w-0 content-start gap-2 rounded-xl border border-line p-3">
        <dt className="flex items-center gap-2 text-sm font-semibold text-ink">
          <span className={"icon-tile " + (tone === "ready" ? "teal" : tone === "attention" ? "coral" : "")}>
            <Icon size={18} aria-hidden />
          </span>{title}
        </dt>
        <dd className="grid min-w-0 gap-1">
          <strong className={"break-words text-sm " + stageTone[tone]}>{state}</strong>
          <p className="break-words text-xs text-muted">{detail}</p>
        </dd>
      </div>,
    )}
  </dl>;
}

const outputIndexLimit = 6;
const recordHref = (path: string, view: string, id: string) => path + "?" + new URLSearchParams({ view, record: id });

function AgentContributions({ agents, workspaces, path, interrupted }: {
  agents: Record<string, unknown>[]; workspaces: Record<string, unknown>[]; path?: string; interrupted: boolean;
}) {
  if (!agents.length) return null;
  return <section aria-label="Recorded specialist contributions" className="grid min-w-0 gap-2">
    <h3 className="studio-kicker">Recorded specialist contributions</h3>
    <ol className="grid min-w-0 gap-2 lg:grid-cols-2">
      {agents.slice(0, outputIndexLimit).map((agent, index) => {
        const id = text(agent.id);
        const role = text(agent.role) || "Specialist";
        const status = text(agent.status) ?? "";
        const sources = new Set(records(agent.evidence).map(source => text(source.id)).filter(Boolean)).size;
        const retained = new Set(workspaces.filter(item => item.specialist_id === id)
          .map(item => item.version_sha256).filter(hash)).size;
        const accepted = submitted.has(status);
        const state = accepted ? "Findings returned" : attention.has(status) ? "No accepted result"
          : active.has(status) ? interrupted ? "Last recorded: assignment open" : "Assignment open" : "State not recorded";
        return <li key={id} className="flex min-w-0 items-start gap-3 rounded-xl bg-bg p-3">
          <span aria-hidden className="shrink-0"><AgentFace index={index} size={42} /></span>
          <div className="min-w-0 break-words">
            {path && id ? <Link className="inline-flex min-h-6 items-center text-sm font-semibold text-brand hover:underline"
              to={recordHref(path, "agents", id)}>{role}<span className="sr-only"> · {id}</span></Link>
              : <p className="text-sm font-semibold">{role}</p>}
            <p className={"text-xs font-medium " + (accepted ? "text-positive" : attention.has(status) ? "text-failure" : "text-muted")}>{state}</p>
            {(sources > 0 || retained > 0) && <div className="mt-1 flex flex-wrap gap-x-3 text-xs text-muted">
              {sources > 0 && <p>{sources} evidence {sources === 1 ? "reference" : "references"}</p>}
              {retained > 0 && <p>{retained} retained {retained === 1 ? "version" : "versions"}</p>}
            </div>}
          </div>
        </li>;
      })}
    </ol>
    {agents.length > outputIndexLimit && <p className="text-xs text-muted">
      Showing {outputIndexLimit} of {agents.length}. Browse all assignments in the agent workspace below.
    </p>}
  </section>;
}
export function ResearchAgentActivity({ study, run, recordId, path }: WorkPanelProps) {
  const agents = objectiveAgents(study, run);
  const completions = agents.filter(agent => submitted.has(text(agent.status) ?? "")).length;
  const working = agents.filter(agent => active.has(text(agent.status) ?? "")).length;
  const issues = agents.filter(agent => attention.has(text(agent.status) ?? "")).length;
  const planner = run?.model_steps?.find(step => step.id === "plan");
  const goalReviewed = Boolean(study?.proposal) || planner?.status === "succeeded";
  const stopped = run?.control_state === "cancelled";
  const paused = run?.control_state === "paused";
  const running = !stopped && !paused && (run?.investigation.status === "running" || run?.investigation.status === "reconciling");
  const problem = run?.investigation.status === "failed" || planner?.status === "rejected" || planner?.status === "unsettled";
  const investigationPublished = run?.investigation.status === "succeeded" && study?.review_kind === "live_objective_study";
  const stages: Stage[] = [
    { title: "Coordinate", icon: Workflow,
      state: goalReviewed ? "Plan recorded" : stopped ? "Canceled" : paused ? "Paused" : problem ? "No accepted plan" : running ? "Preparing plan" : "No plan recorded",
      detail: "Defines the question and assigns specialist work.",
      tone: goalReviewed ? "ready" : problem ? "attention" : running ? "active" : "quiet" },
    { title: "Investigate", icon: Bot,
      state: agents.length ? `${completions} of ${agents.length} returned findings` : "No assignments recorded",
      detail: working && !paused && !stopped ? `${working} active${issues ? ` · ${issues} without an accepted result` : ""}`
        : issues ? `${issues} without an accepted result` : "Assignments are counted once, including eligible follow-ups.",
      tone: working && !paused && !stopped ? "active" : issues ? "attention" : completions ? "ready" : "quiet" },
    { title: "Synthesize", icon: FileText,
      state: investigationPublished ? "Investigation findings recorded" : problem ? "No findings published" : "No synthesis recorded",
      detail: "Independent evaluation checks experimental claims.",
      tone: investigationPublished ? "ready" : problem ? "attention" : "quiet" },
  ];
  return <div className="grid min-w-0 gap-3">
    <section className="studio-panel studio-content" aria-label="Agent activity summary">
      <h2 className="studio-heading">Agent activity</h2>
      <WorkLedger stages={stages} label="Agent activity stages" />
      <AgentContributions agents={agents} workspaces={records(study?.experimental_workspaces)} path={path} interrupted={paused || stopped} />
    </section>
    <ObjectiveAgents key={recordId ?? "agents"} study={study} run={run} recordId={recordId} path={path} />
  </div>;
}

function independentlyMeasured(iteration: ResearchExperimentIteration) {
  return iteration.status === "completed" && hasIndependentExperimentResult({
    status: iteration.status, result: iteration.result, numeric_result: iteration.numeric_result,
  });
}

function SharedFindings({ study }: Pick<WorkPanelProps, "study">) {
  const memory = record(study?.shared_memory);
  if (!memory) return null;
  const entries = new Map<string, { author: string; title: string; hypothesis: string }>();
  for (const entry of records(memory.entries)) {
    const id = text(entry.id);
    const author = text(entry.specialist_id);
    const hypothesis = text(entry.hypothesis)?.trim();
    if (id && author && hypothesis) entries.set(id, { author, title: text(entry.title) ?? "", hypothesis });
  }
  const pending = records(memory.conflicts).filter(conflict => conflict.status === "unresolved" &&
    (conflict.kind === "opposing_statements" || conflict.kind === "source_changed"));
  if (!entries.size && !pending.length) return null;
  const recipients = new Set(records(memory.handoffs)
    .filter(item => Array.isArray(item.entry_ids) && item.entry_ids.some(id => entries.has(id)))
    .map(item => text(item.specialist_id)).filter(Boolean));
  const roles = new Map(records(study?.specialists).map(agent => [text(agent.id), text(agent.role)]));
  return <section aria-label="Shared findings" className="grid min-w-0 gap-2 break-words text-sm">
    <h3 className="studio-kicker">Shared findings</h3>
    <p>{entries.size} {entries.size === 1 ? "hypothesis" : "hypotheses"} recorded
      {recipients.size > 0 && ` · Shared with ${recipients.size} ${recipients.size === 1 ? "specialist" : "specialists"}`}</p>
    {pending.length > 0 && <>
      <p className="font-medium text-warning">Verify the source evidence before relying on these findings.</p>
      {pending.map((issue, index) => {
        const ids = new Set<string>(Array.isArray(issue.entry_ids) ? issue.entry_ids : []);
        return <div key={index} className="grid gap-1 border-l-2 border-line pl-3">
          <strong>{issue.kind === "source_changed" ? "Source change to verify" : "Unresolved disagreement"}</strong>
          {[...ids].map((id, side) => {
            const entry = entries.get(id);
            if (!entry) return null;
            const role = roles.get(entry.author);
            return <div key={id}>
              <p className="text-xs text-muted">{role ? `${role} (${entry.author.slice(0, 8)})` : entry.author.slice(0, 8)}
                {entry.title && ` · ${entry.title}`}</p>
              <p>{Array.isArray(issue.statements) ? text(issue.statements[side]) ?? entry.hypothesis : entry.hypothesis}</p>
            </div>;
          })}
        </div>;
      })}
    </>}
  </section>;
}

function EvidenceReview({ study, path }: Pick<WorkPanelProps, "study" | "path">) {
  const sourceIds = new Set(objectiveSources(study).map(source => text(source.id)).filter(Boolean));
  const missing = new Set<string>();
  for (const match of records(study?.resource_matches)) {
    const resource = text(match.resource)?.trim();
    if (!resource || match.required !== true) continue;
    if (!Array.isArray(match.source_ids) || !match.source_ids.some(id => sourceIds.has(id))) missing.add(resource);
  }
  const claims = records(study?.citation_audit).flatMap(audit => records(audit.claims));
  const unchecked = claims.filter(claim =>
    claim.quote_matched !== true || !sourceIds.has(text(claim.evidence_id))).length;
  if (!missing.size && !unchecked) return null;
  return <section aria-label="Evidence to review" className="grid min-w-0 gap-2 text-sm">
    <h3 className="studio-kicker">Evidence to review</h3>
    {missing.size > 0 && <>
      <p>Supply a matching passage for each required resource or revise the scope.</p>
      <ul className="list-disc break-words pl-5">
        {[...missing].map(resource => <li key={resource}>{resource}</li>)}
      </ul>
    </>}
    {unchecked > 0 && <p>Review {unchecked} of {claims.length} {claims.length === 1 ? "quotation" : "quotations"}.
      {" "}Check the original passages before relying on these claims.</p>}
    {path && <Link className="w-fit font-semibold underline underline-offset-2" to={path + "?view=resources"}>
      Review resources and citations
    </Link>}
  </section>;
}

export function ResearchOutputs({ study, run, recordId, path, children, reportAvailable = false }: WorkPanelProps & {
  reportAvailable?: boolean;
  children?: ReactNode;
}) {
  const retained = new Map<string, string>();
  for (const workspace of records(study?.experimental_workspaces)) {
    if (hash(workspace.version_sha256))
      retained.set(workspace.version_sha256, text(workspace.title) || "Untitled workspace");
  }
  const execution = run?.restricted_execution;
  const measured = new Set<string>();
  for (const iteration of run?.experiment_history?.iterations ?? []) {
    if (hash(iteration.candidate_version_sha256) && independentlyMeasured(iteration))
      measured.add(iteration.candidate_version_sha256);
  }
  if (hash(execution?.workspace_version_sha256) && hasIndependentExperimentResult(execution))
    measured.add(execution.workspace_version_sha256);
  const rounds = run?.experiment_history?.iterations ?? [];
  const latest = rounds.reduce<ResearchExperimentIteration | undefined>((max, item) =>
    !max || item.iteration > max.iteration ? item : max, undefined);
  const currentStatus = latest?.status ?? execution?.status;
  const evaluating = currentStatus === "scoring";
  const unfinished = evaluating || currentStatus === "running" || currentStatus === "queued" || currentStatus === "reconciling";
  const interrupted = unfinished && (run?.control_state === "paused" || run?.control_state === "cancelled");
  const inProgress = unfinished && !interrupted;
  const interruption = run?.control_state === "paused" ? "Run paused" : "Run canceled";
  const unverified = currentStatus === "failed" || currentStatus === "cancelled" || currentStatus === "blocked";
  const outputStages: Stage[] = [
    { title: "Generate", icon: Code2,
      state: retained.size ? `${retained.size} workspace ${retained.size === 1 ? "version" : "versions"}` : "No workspace retained",
      detail: retained.size ? "Select a saved version to inspect its code." : "Saved workspace versions will appear here.",
      tone: retained.size ? "ready" : "quiet" },
    { title: "Measure", icon: FlaskConical,
      state: measured.size ? `${measured.size} independently measured` : interrupted ? interruption : evaluating ? "Scoring in progress"
        : inProgress ? "Execution pending" : unverified ? "No verified score" : "Not independently measured",
      detail: interrupted ? interruption + ". The latest round has no verified score."
         : measured.size && inProgress ? "The current round is still in progress."
        : measured.size && unverified ? "The latest round has no verified score."
        : "Scores require a verified result for this exact version.",
      tone: inProgress ? "active" : measured.size ? "ready" : unverified ? "attention" : "quiet" },
    { title: "Report", icon: ClipboardCheck,
      state: reportAvailable ? "Investigation report ready" : "No investigation report ready",
      detail: "Open Experiments for scores and stopping decisions.",
      tone: reportAvailable ? "ready" : "quiet" },
  ];
  return <div className="grid min-w-0 gap-3">
    <section className="studio-panel studio-content" aria-label="Output evidence summary">
      <h2 className="studio-heading">Outputs and verification</h2>
      <WorkLedger stages={outputStages} label="Output verification stages" />
      <SharedFindings study={study} />
      <EvidenceReview study={study} path={path} />
      {retained.size > 0 && <section aria-label="Retained workspace versions" className="grid min-w-0 gap-2">
        <h3 className="studio-kicker">Retained workspace versions</h3>
        <ol className="min-w-0 divide-y divide-line border-y border-line">
          {[...retained].slice(0, outputIndexLimit).map(([digest, title]) => <li key={digest}
            className="grid min-w-0 gap-1 py-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,12rem)]">
            <div className="min-w-0 break-words">
              {path ? <Link to={recordHref(path, "code", digest)}
                className="inline-flex min-h-6 items-center text-sm font-semibold underline underline-offset-2">
                {title}<span className="sr-only"> · version {digest.slice(0, 12)}</span>
              </Link> : <p className="text-sm font-semibold">{title}</p>}
              <details className="text-xs text-muted">
                <summary className="cursor-pointer">Version {digest.slice(0, 12)}</summary>
                <p className="mt-1">SHA-256 <code className="break-all">{digest}</code></p>
              </details>
            </div>
            <p className="text-xs text-muted sm:text-right">{measured.has(digest) ? "Independent score recorded" : "No verified score for this version"}</p>
          </li>)}
        </ol>
        {retained.size > outputIndexLimit && <p className="text-xs text-muted">
          Showing {outputIndexLimit} of {retained.size}. Browse all versions in the source viewer below.
        </p>}
      </section>}
      {path && (measured.size > 0 || inProgress) && <Link className="w-fit text-sm text-brand underline" to={`${path}?view=experiments`}>
        View independent evaluation
      </Link>}
    </section>
    {children}
    <ExperimentalCode key={recordId ?? "versions"} study={study} recordId={recordId} />
  </div>;
}
