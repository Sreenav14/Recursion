import { ArrowRight, ArrowUpRight, BookOpen, Lightbulb, MessagesSquare } from "lucide-react";
import type { ResearchRun } from "../../lib/research";
import { Link } from "../../lib/router";
import { objectiveAgents, objectiveSources, records, record, text } from "./ObjectiveRunViews";
import { researchRecordPath } from "./ResearchExperimentStudio";

const needsAttention = new Set(["blocked", "failed", "rejected", "skipped", "cancelled", "unsettled"]);
const completed = new Set(["investigated", "succeeded", "completed"]);

export function AgentBrief({ study, run, path }: {
  study: Record<string, unknown> | null; run: ResearchRun; path: string;
}) {
  const people = objectiveAgents(study, run);
  const memory = record(study?.shared_memory);
  const conflicts = records(memory?.conflicts).filter(c => c.status === "unresolved");
  const entries = records(memory?.entries);
  const disputedIds = new Set(conflicts.flatMap(c => Array.isArray(c.entry_ids) ? c.entry_ids : []));
  const disputed = entries.find(item => disputedIds.has(item.id));
  const lead = records(study?.hypotheses)[0];
  const author = people.find(person => person.id === lead?.agent_id);
  const sources = objectiveSources(study);
  const ids = new Set(sources.map(source => source.id));
  const matches = records(study?.resource_matches);
  const missing = matches.filter(match => match.required === true && match.status !== "evaluator_input" &&
    (!Array.isArray(match.source_ids) || !match.source_ids.some(id => ids.has(id))));
  const claims = records(study?.citation_audit).flatMap(audit => records(audit.claims));
  const unverified = claims.filter(claim => claim.quote_matched !== true || !ids.has(claim.evidence_id));
  const missingName = text(missing[0]?.resource);
  const source = sources.find(item => item.id === unverified[0]?.evidence_id);
  const idea = text(lead?.hypothesis);
  const test = text(lead?.proposed_test);
  // Keep each avatar tied to its assignment as priorities change.
  const assignments = people.map((person, index) => {
    const status = text(person.status) ?? "";
    const priority = needsAttention.has(status) ? 0 : completed.has(status) ? 2 : 1;
    return { person, index, status, priority };
  }).sort((a, b) => a.priority - b.priority || a.index - b.index);
  const returned = assignments.filter(item => completed.has(item.status)).length;
  const offline = !study && !people.length && run.investigation.status === "succeeded" && !run.model_steps?.length;
  const developmentInput = matches.some(match => match.status === "evaluator_input" && text(match.dataset_version_id));
  const evaluatorOnly = !sources.length && !missing.length && !claims.length &&
    matches.some(match => match.status === "evaluator_input");
  const review = idea || sources.length || missing.length || claims.length || evaluatorOnly;
  const evidenceCheck = missingName ? `Find a source for “${missingName}”.`
    : unverified.length ? `Check ${unverified.length} unmatched ${unverified.length === 1 ? "quotation" : "quotations"} against the original text.`
    : claims.length ? `${claims.length === 1 ? "One quotation matched" : "All " + claims.length + " quotations matched"}. Check the claims in context.`
    : sources.length ? "Check which statements these sources support."
    : evaluatorOnly && developmentInput ? "Development inputs are linked. Check Experiments for measured results."
    : evaluatorOnly ? "The supplied cases are reserved for the evaluator. Check Experiments for measured results."
    : "Add a reference before relying on this hypothesis.";
  return <section className="agent-brief surface-card" aria-label="Team overview">
    <div className="team-directory">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="studio-heading">{offline ? "Project history" : "Your research team"}</h2>
        {!!people.length && <Link className="inline-flex items-center gap-1 text-xs font-semibold text-brand hover:underline"
          to={researchRecordPath(path, "agents")}>View assignments <ArrowRight size={14} aria-hidden /></Link>}
      </header>
      {!!conflicts.length && <Link className="team-conflict" to={researchRecordPath(path, "code")}>
        <MessagesSquare aria-hidden size={18}/>
        <span><strong>Review disagreements · {conflicts.length}</strong>
          <span className="line-clamp-2">{text(disputed?.title) ?? "Review the conflicting evidence before choosing an approach."}</span>
        </span>
        <ArrowUpRight size={16} aria-hidden />
      </Link>}
      {people.length > 1 && <div className="team-progress">
        <span>{returned} of {people.length} returned findings</span>
        <progress value={returned} max={people.length} aria-label="Specialists who returned findings" />
      </div>}
      <div className="agent-grid">
      {assignments.slice(0, 3).map(({ person, index, status }) => {
        const result = records(person.approaches)[0];
        const state = completed.has(status) ? "Returned findings"
          : needsAttention.has(status) ? status
          : run.control_state === "paused" ? "Paused" : run.control_state === "cancelled" ? "Canceled"
          : status.replaceAll("_", " ") || "Assigned";
        const tone = needsAttention.has(status) ? "text-failure" : completed.has(status) ? "text-positive" : "text-muted";
        const contribution = text(result?.title) ?? text(person.question);
        return <Link key={text(person.id)} className="agent-tile"
          to={researchRecordPath(path, "agents", text(person.id))}>
          <span aria-hidden className="assignment-number">{String(index + 1).padStart(2, "0")}</span>
          <div className="min-w-0">
            <strong className="block break-words">{text(person.role) ?? "Specialist"}</strong>
            <p className={"team-status " + tone}>{state}</p>
            {contribution && <p className="mt-1 line-clamp-2 text-sm text-muted">{contribution}</p>}
          </div>
          <ArrowUpRight size={16} aria-hidden/>
        </Link>;
      })}
      {people.length > 3 && <Link to={researchRecordPath(path, "agents")} className="text-sm font-medium text-brand">
        See all {people.length} specialists
      </Link>}
      {!people.length && <div className="agent-tile">
        {offline && <BookOpen size={20} aria-hidden/>}
        <p className="text-sm">{offline ? "This review only used saved project records. No specialists ran." :
          "No specialist assignments recorded."}</p>
      </div>}
      </div>
    </div>
    {Boolean(review) && <div className="brief-actions">
      {idea && <Link className="brief-hypothesis" to={researchRecordPath(path, "findings")}><Lightbulb aria-hidden size={20}/>
        <span><strong>Leading hypothesis{author && text(author.role) ? " · " + text(author.role) : ""}</strong>
        <span className="line-clamp-3">{idea}</span>
        {test && <span className="mt-1 line-clamp-2 text-xs text-muted"><b>Proposed test</b> · {test}</span>}</span>
        <ArrowUpRight size={16} aria-hidden /></Link>}
      <Link className="brief-source" to={evaluatorOnly ? researchRecordPath(path, "experiments") :
        researchRecordPath(path, "resources", missingName ? undefined : text(source?.id))}><BookOpen aria-hidden size={20}/>
        <span><strong>{evaluatorOnly ? "Evaluator inputs supplied" : `${sources.length} ${sources.length === 1 ? "source receipt" : "source receipts"} recorded`}
          {!!missing.length && ` · ${missing.length} required ${missing.length === 1 ? "resource" : "resources"} missing`}</strong>
          <span className="line-clamp-2">{evidenceCheck}</span></span>
        <ArrowUpRight size={16} aria-hidden /></Link>
    </div>}
  </section>;
}
