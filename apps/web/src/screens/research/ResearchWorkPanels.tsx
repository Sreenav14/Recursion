import type { ReactNode } from "react";
import { Bot, ClipboardCheck, Code2, FileText, FlaskConical, Workflow } from "lucide-react";
import type { ResearchExperimentIteration, ResearchRun } from "../../lib/research";
import { Link } from "../../lib/router";
import {
  ExperimentalCode, hasIndependentExperimentResult, ObjectiveAgents, objectiveAgents, objectiveSources, records, text,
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
  return <dl aria-label={label} className="min-w-0 divide-y divide-line border-y border-line">
    {stages.map(({ title, state, detail, tone = "quiet", icon: Icon }) =>
      <div key={title} className="grid min-w-0 gap-1 py-3 sm:grid-cols-[9rem_minmax(0,1fr)] sm:gap-4">
        <dt className="flex items-start gap-2 text-sm font-semibold text-ink"><Icon size={15} className="mt-0.5 shrink-0" aria-hidden />{title}</dt>
        <dd className="grid min-w-0 gap-0.5 pl-6 sm:pl-0">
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
    <ol className="min-w-0 divide-y divide-line border-y border-line">
      {agents.slice(0, outputIndexLimit).map(agent => {
        const id = text(agent.id);
        const role = text(agent.role) || "Specialist";
        const status = text(agent.status) ?? "";
        const sources = new Set(records(agent.evidence).map(source => text(source.id)).filter(Boolean)).size;
        const retained = new Set(workspaces.filter(item => item.specialist_id === id)
          .map(item => item.version_sha256).filter(hash)).size;
        const accepted = submitted.has(status);
        const state = accepted ? "Findings returned" : attention.has(status) ? "No accepted result"
          : active.has(status) ? interrupted ? "Last recorded: assignment open" : "Assignment open" : "State not recorded";
        return <li key={id} className="grid min-w-0 gap-1 py-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,12rem)]">
          <div className="min-w-0 break-words">
            {path && id ? <Link className="inline-flex min-h-6 items-center text-sm font-semibold underline underline-offset-2"
              to={recordHref(path, "agents", id)}>{role}<span className="sr-only"> · {id}</span></Link>
              : <p className="text-sm font-semibold">{role}</p>}
          </div>
          <div className="min-w-0 text-xs sm:text-right">
            <p className="font-medium text-ink">{state}</p>
            {sources > 0 && <p className="text-muted">{sources} evidence {sources === 1 ? "reference" : "references"}</p>}
            {retained > 0 && <p className="text-muted">{retained} retained {retained === 1 ? "version" : "versions"}</p>}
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
      detail: "Investigated findings are not independently measured experiments.",
      tone: investigationPublished ? "ready" : problem ? "attention" : "quiet" },
  ];
  return <div className="grid min-w-0 gap-3">
    <section className="studio-panel studio-content" aria-label="Agent activity summary">
      <p className="studio-kicker">Research notebook · Agents</p>
      <h2 className="studio-heading">Agent activity</h2>
      <p className="text-sm text-muted">See what was assigned, what came back, and which outputs are on record.</p>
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
      detail: retained.size ? "Inspect the retained source. Generated code is not proof of execution." : "A workspace appears here only after its version is saved.",
      tone: retained.size ? "ready" : "quiet" },
    { title: "Measure", icon: FlaskConical,
      state: measured.size ? `${measured.size} independently measured` : interrupted ? interruption : evaluating ? "Scoring in progress"
        : inProgress ? "Execution pending" : unverified ? "No verified score" : "Not independently measured",
      detail: interrupted ? interruption + ". The latest round has no verified score."
         : measured.size && inProgress ? "The current round is still in progress."
        : measured.size && unverified ? "The latest round has no verified score."
        : "A result counts only when it is bound to an exact version and verified receipts.",
      tone: inProgress ? "active" : measured.size ? "ready" : unverified ? "attention" : "quiet" },
    { title: "Report", icon: ClipboardCheck,
      state: reportAvailable ? "Investigation report ready" : "No investigation report ready",
      detail: "Experiment results and stopping decisions belong to the Experiments tab.",
      tone: reportAvailable ? "ready" : "quiet" },
  ];
  return <div className="grid min-w-0 gap-3">
    <section className="studio-panel studio-content" aria-label="Output evidence summary">
      <p className="studio-kicker">Research notebook · Outputs</p>
      <h2 className="studio-heading">Outputs and verification</h2>
      <p className="text-sm text-muted">Retained source, independent measurements, and the investigation report are separate records.</p>
      <WorkLedger stages={outputStages} label="Output verification stages" />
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
              <p className="text-xs text-muted">SHA-256 <code>{digest.slice(0, 12)}</code></p>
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
