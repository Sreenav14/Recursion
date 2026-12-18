import { useState, type ReactNode } from "react";
import { ArrowRight, Bot, Box, ClipboardCheck, Code2, FileText, FlaskConical, Workflow } from "lucide-react";
import type { ResearchExperimentIteration, ResearchRun } from "../../lib/research";
import { Link } from "../../lib/router";
import "./research.css";
import { ResearchDocument } from "./ResearchDocument";
import {
  ExperimentalCode, independentlyMeasured, independentlyScoredVersions, ObjectiveAgents, objectiveAgents, objectiveSources, record, records, text,
} from "./ObjectiveRunViews";
import { studyApproaches } from "./ResearchExperimentStudio";

type Study = Record<string, unknown> | null;
type WorkPanelProps = { study: Study; run?: ResearchRun | null; recordId?: string; path?: string };
type StageTone = "ready" | "active" | "quiet" | "attention";
type Stage = { title: string; state: string; detail?: string; icon: typeof Bot; tone?: StageTone };

const stageTone: Record<StageTone, string> = {
  ready: "text-positive", active: "text-brand", quiet: "text-muted", attention: "text-failure",
};
const hash = (value: unknown): value is string => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
const active = new Set(["dispatching", "queued", "running", "reconciling"]);
const attention = new Set(["failed", "rejected", "skipped", "unsettled", "cancelled"]);
const submitted = new Set(["investigated", "succeeded"]);

function WorkLedger({ stages, label }: { stages: readonly Stage[]; label: string }) {
  return <dl aria-label={label} className="work-ledger">
    {stages.map(({ title, state, detail, tone = "quiet", icon: Icon }) =>
      <div key={title}>
        <dt className="flex items-center gap-2 text-sm font-semibold text-ink">
          <span className={"icon-tile " + (tone === "ready" ? "teal" : tone === "attention" ? "coral" : "")}>
            <Icon size={18} aria-hidden />
          </span>{title}
        </dt>
        <dd className="grid min-w-0 gap-1">
          <strong className={"break-words text-sm " + stageTone[tone]}>{state}</strong>
          {detail && <p className="break-words text-xs text-muted">{detail}</p>}
        </dd>
      </div>,
    )}
  </dl>;
}

function NextStep({ message, to, label }: { message: string; to: string; label: string }) {
  return <div className="work-next">
    <p>{message}</p>
    <Link to={to}>{label} <ArrowRight size={15} aria-hidden /></Link>
  </div>;
}

const outputIndexLimit = 6;
const recordHref = (path: string, view: string, id: string) => path + "?" + new URLSearchParams({ view, record: id });

function AssignmentQuestion({ question }: { question: string }) {
  const [open, setOpen] = useState(false);
  return <div className="work-detail">
    <button type="button" className="py-1 text-xs font-medium text-brand" aria-expanded={open}
      onClick={() => setOpen(value => !value)}>Assignment question <span aria-hidden>{open ? "−" : "+"}</span></button>
    {open && <p>{question}</p>}
  </div>;
}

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
        const question = text(agent.question);
        const resources = textsFromReceipt(agent.assigned_resources);
        const state = accepted ? "Findings returned" : attention.has(status) ? "No accepted result"
          : active.has(status) ? interrupted ? "Last recorded: assignment open" : "Assignment open" : "State not recorded";
        return <li key={id} className="flex min-w-0 items-start gap-3 rounded-xl bg-bg p-3">
          <span aria-hidden className="assignment-number">{String(index + 1).padStart(2, "0")}</span>
          <div className="min-w-0 break-words">
            {path && id ? <Link className="inline-flex min-h-6 items-center text-sm font-semibold text-brand hover:underline"
              to={recordHref(path, "agents", id)}>{role}<span className="sr-only"> · {id}</span></Link>
              : <p className="text-sm font-semibold">{role}</p>}
            <p className={"text-xs font-medium " + (accepted ? "text-positive" : attention.has(status) ? "text-failure" : "text-muted")}>{state}</p>
            {(sources > 0 || retained > 0) && <div className="mt-1 flex flex-wrap gap-x-3 text-xs text-muted">
              {sources > 0 && <p>{sources} evidence {sources === 1 ? "reference" : "references"}</p>}
              {retained > 0 && <p>{retained} retained {retained === 1 ? "version" : "versions"}</p>}
            </div>}
            {resources.length > 0 && <details className="work-detail text-sm">
              <summary>Research focus · {resources.length} {resources.length === 1 ? "input" : "inputs"}</summary>
              <ul className="list-disc space-y-1 pl-5">{resources.map((resource, i) => <li key={i}>{resource}</li>)}</ul>
            </details>}
            {question && <AssignmentQuestion question={question} />}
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
  const investigationPublished = run?.investigation.status === "succeeded" && study?.review_kind === "live_objective_study";
  const planningIssue = planner?.status === "rejected" || planner?.status === "unsettled";
  const problem = run?.investigation.status === "failed" || (planningIssue && !investigationPublished);
  const firstIssue = agents.find(agent => attention.has(text(agent.status) ?? ""));
  const issueId = text(firstIssue?.id);
  const stages: Stage[] = [
    { title: "Coordinate", icon: Workflow,
      state: goalReviewed ? "Plan recorded" : stopped ? "Canceled" : paused ? "Paused" : problem ? "No accepted plan" : running ? "Preparing plan" : "No plan recorded",
      tone: goalReviewed ? "ready" : problem ? "attention" : running ? "active" : "quiet" },
    { title: "Investigate", icon: Bot,
      state: agents.length ? `${completions} of ${agents.length} returned findings` : "No assignments recorded",
      detail: working && !paused && !stopped ? `${working} active${issues ? ` · ${issues} without an accepted result` : ""}`
        : issues ? `${issues} without an accepted result` : "",
      tone: working && !paused && !stopped ? "active" : issues ? "attention" : completions ? "ready" : "quiet" },
    { title: "Synthesize", icon: FileText,
      state: investigationPublished ? "Investigation findings recorded" : problem ? "No findings published" : "No synthesis recorded",
      tone: investigationPublished ? "ready" : problem ? "attention" : "quiet" },
  ];
  return <div className="grid min-w-0 gap-3">
    <section className="studio-panel studio-content work-summary" aria-label="Agent activity summary">
      <h2 className="studio-heading">Agent activity</h2>
      <WorkLedger stages={stages} label="Agent activity stages" />
      {path && (paused || stopped || problem
        ? <NextStep message={paused ? "Research is paused. Review the last recorded assignments." :
            stopped ? "This run was canceled. Its recorded work is still available." : "The investigation needs attention."}
          to={path + "?view=activity"} label="Review run status" />
        : issueId && issueId !== recordId
          ? <NextStep message={`${text(firstIssue?.role) || "A specialist"} returned no accepted result.`}
            to={recordHref(path, "agents", issueId)} label="Inspect assignment" />
          : investigationPublished && completions > 0
            ? <NextStep message="Review the proposed approaches and their supporting evidence."
              to={path + "?view=findings"} label="Open findings" />
            : null)}
      {investigationPublished && planningIssue && <details className="work-detail text-sm">
        <summary>Planning record</summary>
        <p>One planning step was {planner.status}. The investigation still returned findings.</p>
      </details>}
      <AgentContributions agents={agents} workspaces={records(study?.experimental_workspaces)} path={path} interrupted={paused || stopped} />
    </section>
    <ObjectiveAgents key={recordId ?? "agents"} study={study} run={run} recordId={recordId} path={path} />
  </div>;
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
  return <section aria-label="Shared findings" className="work-section grid min-w-0 gap-2 break-words text-sm">
    <h3 className="studio-kicker">Shared findings</h3>
    <p>{entries.size} {entries.size === 1 ? "hypothesis" : "hypotheses"} recorded
      {recipients.size > 0 && ` · Shared with ${recipients.size} ${recipients.size === 1 ? "specialist" : "specialists"}`}</p>
    {!pending.length && entries.size > 0 && <details className="work-detail">
      <summary>Read specialist hypotheses</summary>
      <ol className="grid gap-3">
        {[...entries].map(([id, entry]) => <li key={id}>
          <strong>{roles.get(entry.author) ?? entry.author.slice(0, 8)}{entry.title && ` · ${entry.title}`}</strong>
          <p>{entry.hypothesis}</p>
        </li>)}
      </ol>
    </details>}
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
  const undelivered = new Set<string>();
  for (const match of records(study?.resource_matches)) {
    const resource = text(match.resource)?.trim();
    if (!resource || match.required !== true || match.status === "evaluator_input") continue;
    if (!Array.isArray(match.source_ids) || !match.source_ids.some(id => sourceIds.has(id))) missing.add(resource);
    else if (Array.isArray(match.reviewed_by) && !match.reviewed_by.length) undelivered.add(resource);
  }
  const claims = records(study?.citation_audit).flatMap(audit => records(audit.claims));
  const unchecked = claims.filter(claim =>
    claim.quote_matched !== true || !sourceIds.has(text(claim.evidence_id))).length;
  if (!missing.size && !undelivered.size && !unchecked) return null;
  return <section aria-label="Evidence to review" className="work-review grid min-w-0 gap-2 text-sm">
    <h3 className="studio-kicker">Evidence to review</h3>
    {missing.size > 0 && <>
      <p>These required resources have no linked source passage. Check the evidence before relying on related claims.</p>
      <ul className="list-disc break-words pl-5">
        {[...missing].map(resource => <li key={resource}>{resource}</li>)}
      </ul>
    </>}
    {undelivered.size > 0 && <p className="break-words">Matching sources were found for {Array.from(undelivered).join(", ")},
      but no completed assignment received them. Review these sources before drawing conclusions.</p>}
    {unchecked > 0 && <p>Review {unchecked} of {claims.length} {claims.length === 1 ? "quotation" : "quotations"}.
      {" "}Check the original passages before relying on these claims.</p>}
    {path && <Link className="w-fit font-semibold underline underline-offset-2" to={path + "?view=resources"}>
      Review resources and citations
    </Link>}
  </section>;
}

export function ExperimentActivitySummary({ study, run }: WorkPanelProps) {
  const proposals = studyApproaches(study).length;
  const attempts = run?.sandbox_attempts ?? [];
  const receipts = attempts.filter(attempt => attempt.receipt).length;
  const measured = independentlyScoredVersions(run).size;

  return <section className="studio-panel studio-content work-summary" aria-label="Experiment activity summary">
    <h2 className="studio-heading">What ran</h2>
    <WorkLedger label="Experiment activity" stages={[
      { title: "Proposed approaches", icon: FileText, state: String(proposals),
        detail: "Ideas and their suggested tests." },
      { title: "Sandbox fixture attempts", icon: Box, state: String(attempts.length),
        detail: `${receipts} with an execution receipt. Fixture checks are separate from generated-code experiments.` },
      { title: "Independently scored candidate versions", icon: FlaskConical, state: String(measured),
        detail: "Verified comparisons with a baseline.", tone: measured ? "ready" : "quiet" },
    ]} />
  </section>;
}

const criterionVerdict = { met: "Met", unmet: "Unmet", uncertain: "Uncertain" } as const;

export function ResearchSynthesis({ study }: Pick<WorkPanelProps, "study">) {
  const synthesis = record(study?.synthesis);
  const answer = text(synthesis?.answer);
  if (!answer?.trim() || synthesis?.assessment !== "model_self_check") return null;
  const reasoning = textsFromReceipt(synthesis.reasoning);
  const limitations = textsFromReceipt(synthesis.limitations);
  const criteria = records(synthesis.criterion_verdicts);
  const symbolic = records(study?.citation_audit).flatMap(audit => {
    const check = record(audit.symbolic_identity);
    return check ? [check] : [];
  });

  return <section className="studio-panel studio-content study-answer grid min-w-0 gap-3" aria-label="Research answer">
    <div className="flex flex-wrap items-baseline justify-between gap-2">
      <h2 className="studio-heading">Research answer</h2>
      <p className="text-xs text-muted">Model self-check, not an independent verdict</p>
    </div>
    <ResearchDocument content={answer} />
    {reasoning.length > 0 && <details className="study-disclosure border-t border-line pt-2 text-sm">
      <summary>Supporting argument</summary>
      <ul className="ml-4 grid list-disc gap-1 break-words text-sm">{reasoning.map((item, index) => <li key={index}>{item}</li>)}</ul>
    </details>}
    {limitations.length > 0 && <div className="grid gap-1">
      <h3 className="font-semibold">Limitations</h3>
      <ul className="ml-4 grid list-disc gap-1 break-words text-sm text-muted">{limitations.map((item, index) => <li key={index}>{item}</li>)}</ul>
    </div>}
    {symbolic.length > 0 && <section className="grid gap-2 text-sm" aria-label="Symbolic verification">
      <h3 className="font-semibold">Deterministic symbolic checks</h3>
      <p className="text-muted">Each result applies only to the submitted rational polynomial identity, not the whole proof.</p>
      {symbolic.map((check, index) => <div className="studio-inset grid gap-1" key={index}>
        <strong>{check.status === "verified_identity" ? "Verified identity" :
          check.status === "nonidentity" ? "Not an identity" : "Unsupported expression"}</strong>
        <code className="break-all">{text(check.left)} = {text(check.right)}</code>
      </div>)}
    </section>}
    {criteria.length > 0 && <details className="study-disclosure border-t border-line pt-2 text-sm">
      <summary>Success criteria · Model self-check</summary>
      <ul className="grid gap-2 break-words pt-2">{criteria.map((item, index) => {
        const verdict = item.verdict === "met" || item.verdict === "unmet" ? item.verdict : "uncertain";
        return <li key={index}><strong>{criterionVerdict[verdict]} · {text(item.criterion)}</strong>
          <p className="text-muted">{text(item.reason)}</p></li>;
      })}</ul>
    </details>}
  </section>;
}

function textsFromReceipt(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string" && item.trim() !== "") : [];
}

export function ResearchOutputs({ study, run, recordId, path, children, reportAvailable = false, researchOnly = false }: WorkPanelProps & {
  reportAvailable?: boolean;
  researchOnly?: boolean;
  children?: ReactNode;
}) {
  const retained = new Map<string, string>();
  for (const workspace of records(study?.experimental_workspaces)) {
    if (hash(workspace.version_sha256))
      retained.set(workspace.version_sha256, text(workspace.title) || "Untitled workspace");
  }
  const execution = run?.restricted_execution;
  const measured = independentlyScoredVersions(run);
  const rounds = run?.experiment_history?.iterations ?? [];
  const latest = rounds.reduce<ResearchExperimentIteration | undefined>((max, item) =>
    !max || item.iteration > max.iteration ? item : max, undefined);
  const reportScoreCount = new Set(rounds.filter(round =>
    hash(round.candidate_version_sha256) && independentlyMeasured(round)).map(round => round.candidate_version_sha256)).size;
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
      tone: retained.size ? "ready" : "quiet" },
    { title: "Measure", icon: FlaskConical,
      state: measured.size ? `${measured.size} independently measured` : interrupted ? interruption : evaluating ? "Scoring in progress"
        : inProgress ? "Execution pending" : unverified ? "No verified score" : "Not independently measured",
      detail: interrupted ? interruption + ". The latest round has no verified score."
         : measured.size && inProgress ? "The current round is still in progress."
        : measured.size && unverified ? "The latest round has no verified score."
        : "",
      tone: inProgress ? "active" : measured.size ? "ready" : unverified ? "attention" : "quiet" },
    { title: "Report", icon: ClipboardCheck,
      state: !reportAvailable ? "No research report ready" : reportScoreCount ? "Research report includes verified scores" : "Investigation report ready",
      detail: reportAvailable && reportScoreCount ? `${reportScoreCount} scored candidate ${reportScoreCount === 1 ? "version" : "versions"} included.` : undefined,
      tone: reportAvailable ? "ready" : "quiet" },
  ];
  return <div className="grid min-w-0 gap-3">
    <section className="studio-panel studio-content work-summary" aria-label="Output evidence summary">
      <h2 className="studio-heading">Outputs and verification</h2>
      <WorkLedger stages={researchOnly ? outputStages.slice(-1) : outputStages} label="Output verification stages" />
      <EvidenceReview study={study} path={path} />
      {path && (interrupted || unverified
        ? <NextStep message={interrupted ? "Check the run status before interpreting this round." :
            "Review the latest experiment and its execution requirements."}
          to={path + (interrupted ? "?view=activity" : "?view=experiments")}
          label={interrupted ? "Review run status" : "Inspect experiment"} />
        : measured.size > 0 || inProgress
          ? <NextStep message={inProgress ? "Follow the latest round as it runs." : "Compare the measured results with the baseline."}
            to={path + "?view=experiments"} label="View independent evaluation" />
          : reportAvailable
            ? <NextStep message="Review the conclusions and limitations alongside the report."
              to={path + "?view=findings"} label="Open findings" />
            : null)}
      {path && measured.size > 0 && (interrupted || unverified) &&
        <Link className="w-fit text-sm text-brand underline" to={path + "?view=experiments"}>
          View independent evaluation
        </Link>}
      <SharedFindings study={study} />
      {retained.size > 0 && <section aria-label="Retained workspace versions" className="work-section grid min-w-0 gap-2">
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
    </section>
    {children}
    {(!researchOnly || recordId || retained.size > 0) && <ExperimentalCode key={recordId ?? "versions"} study={study} recordId={recordId} />}
  </div>;
}
