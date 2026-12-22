import { useState, type ReactNode } from "react";
import { codePreview } from "./ResearchDocument";
import { Bot, ExternalLink, FileCode2, Library, Workflow } from "lucide-react";
import { Input } from "../../components/ui/Input";
import { Button } from "../../components/ui/Button";
import { Link, navigate } from "../../lib/router";
import type { ResearchExperimentIteration, ResearchPlan, ResearchRun } from "../../lib/research";

export const record = (value: unknown): Record<string, unknown> | undefined =>
  value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : undefined;
export const records = (value: unknown): Record<string, unknown>[] => Array.isArray(value) ? value.flatMap(item => {
  const parsed = record(item);
  return parsed ? [parsed] : [];
}) : [];
export const text = (value: unknown) => typeof value === "string" ? value : undefined;

export function decisionMeasurement(receipt?: Record<string, unknown>) {
  const { case_count: size, baseline_correct: baseline, candidate_correct: candidate } = receipt ?? {};
  if (typeof size !== "number" || typeof baseline !== "number" || typeof candidate !== "number" ||
      ![size, baseline, candidate].every(Number.isSafeInteger) ||
      size <= 0 || baseline < 0 || candidate < 0 || baseline > size || candidate > size) return;
  return {
    size, baseline, candidate, difference: (candidate - baseline) * 100 / size,
    relative: baseline > 0 ? (candidate - baseline) * 100 / baseline : undefined,
    cohort: text(receipt?.cohort_sha256),
  };
}

export function decisionConfirmed(selection?: Record<string, unknown>) {
  const candidate = text(selection?.candidate_sha256);
  const development = text(selection?.cohort_sha256);
  const validation = record(selection?.validation);
  const holdout = record(selection?.holdout);
  const cohorts = [development, text(validation?.cohort_sha256), text(holdout?.cohort_sha256)];
  return selection?.status === "confirmed_decision_improvement" && Boolean(candidate) &&
    cohorts.every(Boolean) && new Set(cohorts).size === cohorts.length &&
    [validation, holdout].every(split => split?.candidate_sha256 === candidate &&
      split?.status === "development_gain" && (decisionMeasurement(split)?.difference ?? 0) > 0);
}

// The object-backed result contract supports up to 1,000 cases; legacy admission keeps its own lower bound.
const MAX_RECORDED_NUMERIC_SAMPLES = 1000;

const receiptSha = (value: unknown) => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
const activeLane = (status: string) => ["queued", "running", "reconciling"].includes(status);

export function hasIndependentExperimentResult(execution: ResearchRun["restricted_execution"]) {
  if (execution?.status !== "completed") return false;
  const verifiedReceipts = (value: { baseline_receipt_sha256?: string; candidate_receipt_sha256?: string }) =>
    receiptSha(value.baseline_receipt_sha256) && receiptSha(value.candidate_receipt_sha256) &&
    value.baseline_receipt_sha256 !== value.candidate_receipt_sha256;
  const decision = execution.result;
  if (decision && verifiedReceipts(decision) && decisionMeasurement({ ...decision, case_count: decision.cases })) return true;
  return Boolean(execution.numeric_result && hasVerifiedNumericResult(execution.numeric_result));
}

export function independentlyMeasured(iteration: ResearchExperimentIteration) {
  return iteration.status === "completed" && hasIndependentExperimentResult({
    status: iteration.status, result: iteration.result, numeric_result: iteration.numeric_result,
  });
}

export function independentlyScoredVersions(run?: ResearchRun | null) {
  const execution = run?.restricted_execution;
  const measured = new Set<string>();
  for (const iteration of run?.experiment_history?.iterations ?? []) {
    if (receiptSha(iteration.candidate_version_sha256) && independentlyMeasured(iteration))
      measured.add(iteration.candidate_version_sha256);
  }
  const version = execution?.workspace_version_sha256;
  if (version && receiptSha(version) && hasIndependentExperimentResult(execution)) measured.add(version);
  return measured;
}

export function hasVerifiedNumericResult(result: NonNullable<NonNullable<ResearchRun["restricted_execution"]>["numeric_result"]>) {
  const { metric, k, samples, baseline_score: baseline, candidate_score: candidate, direction,
    candidate_minus_baseline: delta, baseline_receipt_sha256: baselineReceipt, candidate_receipt_sha256: candidateReceipt } = result;
  const ranking = metric === "recall_at_k" || metric === "ndcg_at_k";
  const validCutoff = ranking ? typeof k === "number" && Number.isInteger(k) && k >= 1 && k <= 100 : k === null;
  if ((!ranking && metric !== "mae" && metric !== "rmse") || !validCutoff ||
      direction !== (ranking ? "maximize" : "minimize") || !Number.isInteger(samples) || samples < 1 || samples > MAX_RECORDED_NUMERIC_SAMPLES ||
      ![baseline, candidate, delta].every(Number.isFinite) || Math.min(baseline, candidate) < 0 ||
      Math.max(baseline, candidate) > (ranking ? 1 : 2e12) ||
      Math.sign(delta) !== Math.sign(candidate - baseline) ||
      Math.abs(delta - (candidate - baseline)) > 8 * Number.EPSILON * Math.max(1, baseline, candidate) ||
      typeof baselineReceipt !== "string" || typeof candidateReceipt !== "string" ||
      !receiptSha(baselineReceipt) || !receiptSha(candidateReceipt) || baselineReceipt === candidateReceipt) {
    return false;
  }
  return true;
}

export function revisionFailureDetail(reason?: string | null): string | undefined {
  switch (reason) {
    case "revision_request_not_completed":
      return "The revision did not complete. No revised candidate was scored.";
    case "revision_diagnostics_arrived_after_queue":
      return "A workspace diagnostic changed after the revision was queued. No revised candidate was scored.";
    case "revision_request_changed":
      return "The planned revision no longer matched the queued request. No revised candidate was scored.";
    case "revision_authorization_unavailable":
      return "Revision authorization was unavailable when the worker picked it up. No revised candidate was scored.";
  }
}

export function experimentExecutionLabel(execution: NonNullable<ResearchRun["restricted_execution"]>) {
  if (execution.status === "completed") {
    return hasIndependentExperimentResult(execution) ? "Independent evaluation recorded" : "Execution ended without a verified score";
  }
  return {
    eligible: "Eligible to start",
    queued: "Queued for isolated execution",
    running: "Running isolated experiments",
    scoring: "Independent evaluation in progress",
    failed: "Execution phase failed",
    cancelled: "Execution phase cancelled",
    blocked: "Execution blocked",
  }[execution.status];
}

export function pythonEvaluationProposal(run: ResearchRun) {
  const modelProposal = record(run.investigation.evidence?.proposal);
  const proposal = record(modelProposal?.python_evaluation_proposal);
  const metric = text(proposal?.metric);
  const cutoff = proposal?.k;
  const labels: Record<string, string> = { mae: "MAE", rmse: "RMSE", recall_at_k: "Recall", ndcg_at_k: "NDCG" };
  if (!metric || !Object.hasOwn(labels, metric)) return;
  const ranking = metric === "recall_at_k" || metric === "ndcg_at_k";
  if (ranking ? typeof cutoff !== "number" || !Number.isInteger(cutoff) || cutoff < 1 || cutoff > 100 : cutoff !== null) return;
  const dataset = text(proposal?.dataset);
  const baseline = text(proposal?.reference_baseline);
  const profile = text(proposal?.resource_profile);
  const workload = text(proposal?.workload);
  const improvement = proposal?.minimum_improvement;
  if (!dataset || !baseline || !profile || !workload || typeof improvement !== "number" || !Number.isFinite(improvement)) return;
  return { metric: labels[metric] + (ranking ? "@" + cutoff : ""), dataset, baseline, profile, workload, improvement };
}

export function awaitingAutomaticExperiment(plan: ResearchPlan, run: ResearchRun, now = Date.now()) {
  // Registered and Python experiment plans require explicit automatic execution approval.
  if ((!plan.restricted_contract && !(plan.python_evaluation_draft && pythonEvaluationProposal(run))) || run.investigation.status !== "succeeded" || run.experiment.status !== "succeeded" ||
      !registeredWindowOpen(run, now)) return false;
  const execution = run.restricted_execution;
  return !execution || execution.status === "eligible" ||
    (execution.status === "blocked" &&
      ["evaluator_binding_missing", "restricted_runtime_not_ready", "object_runtime_not_ready", "object_evaluation_review_required", "object_review_candidate_unapproved", "object_review_binding_pending"].includes(
        execution.reason_code ?? execution.reason ?? "",
      ));
}

function registeredWindowOpen(run: ResearchRun, now: number) {
  if (run.control_state !== "running" || run.stop_reason) return false;
  const changedAt = Math.max(...[run.investigation.changed_at, run.experiment.changed_at]
    .map(value => value ? Date.parse(value) : 0).filter(Number.isFinite));
  const deadline = run.work_deadline ? Date.parse(run.work_deadline) : changedAt + 120_000;
  return deadline > now;
}

export function awaitingRegisteredRevision(run: ResearchRun, now = Date.now()) {
  return run.registered_experiment_pending === true && registeredWindowOpen(run, now);
}

export function objectiveOutcome(plan: ResearchPlan, run?: ResearchRun | null) {
  if (!run) return "Plan review";
  if (run.control_state === "cancelled") return run.registered_experiment_cleanup_pending === true
    ? "Cancellation accepted; sandbox cleanup pending" : "Canceled";
  if (run.control_state === "paused") return "Paused";
  if (run.investigation.status === "failed") return "Investigation failed";
  if (run.investigation.status === "cancelled") return "Investigation canceled";
  if (activeLane(run.investigation.status)) return "Investigating";
  const study = run.investigation.evidence;
  if (study?.review_kind === "project_memory") {
    if (activeLane(run.experiment.status)) return "Checking saved criteria";
    if (run.experiment.status === "failed") return "Criteria review failed";
    if (run.experiment.status === "cancelled") return "Criteria review canceled";
    return "Offline review complete";
  }
  const selection = record(study?.experiment_selection);
  const execution = run.restricted_execution;
  if (awaitingAutomaticExperiment(plan, run)) return plan.python_evaluation_draft
    ? run.restricted_execution?.reason === "object_evaluation_review_required"
      ? "Investigation complete; awaiting independent evaluation review"
      : "Investigation complete; Python experiment awaiting review or admission"
    : "Investigation complete; awaiting automatic experiment admission";
  if (awaitingRegisteredRevision(run) && hasIndependentExperimentResult(execution)) {
    return "Independent evaluation recorded; adaptive research continues";
  }
  if (execution && execution.status !== "blocked") return experimentExecutionLabel(execution);
  if (decisionConfirmed(selection)) return "Confirmed on supplied cases";
  const measured = records(study?.citation_audit).some(item =>
    item.experiment_executed === true && decisionMeasurement(record(item.experiment)) !== undefined);
  if (selection?.status === "no_qualifying_candidate" && measured) return "Measured; no qualifying improvement";
  if (study?.proposal_origin === "approved_package_builder_fallback" && activeLane(run.experiment.status))
    return "Planner response recovered; reviewing criteria";
  if (study?.research_status === "awaiting_guidance") {
    const limits = records(study.model_limits);
    const reasons = limits.filter(limit => limit.stage === "planning");
    const applicable = reasons.length ? reasons : limits;
    if (applicable.some(limit => limit.reason === "invalid_structure" || limit.reason === "invalid_json"))
      return "Research stopped: invalid model response";
    if (applicable.some(limit => limit.reason === "model_budget_reached")) return "Research stopped at a model limit";
    return "Research stopped; guidance available";
  }
  if (study?.research_status === "partial") return "Partial research; guidance available";
  if (measured) return "Measured; confirmation pending";
  if (activeLane(run.experiment.status)) return "Investigation complete; reviewing criteria";
  if (run.experiment.status === "failed") return "Criteria review failed";
  if (run.experiment.status === "cancelled") return "Criteria review canceled";
  if (study?.review_kind === "live_objective_study" && !plan.generate_workspace && !plan.decision_benchmark &&
      !records(study.citation_audit).some(item => records(item.claims).some(claim => claim.quote_matched === true))) {
    const synthesis = record(study.synthesis);
    if (synthesis?.assessment === "model_self_check" && text(synthesis.answer)?.trim())
      return "Research answer · Model self-check";
    return "Hypotheses only · no verified quotations";
  }
  if (plan.domain === "exploratory_research" && !plan.generate_workspace && !plan.decision_benchmark) return "Investigation complete";
  if (execution?.status === "blocked" || study?.execution_status === "blocked" || plan.generate_workspace) {
    return "Investigation complete; execution blocked";
  }
  return "Investigation complete; no verified experiment";
}

const panel = "min-w-0 rounded-lg border border-line bg-panel p-4";

function RecordPage<T>({ items, label, children }: {
  items: T[]; label: string; children: (page: T[]) => ReactNode;
}) {
  const pageSize = 30;
  const [requested, setRequested] = useState(0);
  const page = Math.min(requested, Math.max(0, Math.ceil(items.length / pageSize) - 1));
  const start = page * pageSize;
  return <>
    {children(items.slice(start, start + pageSize))}
    {items.length > pageSize && <div className="flex flex-wrap items-center gap-2" role="group" aria-label={`${label} pages`}>
      <p role="status" className="grow text-xs text-muted">{start + 1}–{Math.min(start + pageSize, items.length)} of {items.length}</p>
      <Button aria-disabled={page === 0} className="aria-disabled:cursor-not-allowed aria-disabled:opacity-50" onClick={() => { if (page > 0) setRequested(page - 1); }}>Previous</Button>
      <Button aria-disabled={start + pageSize >= items.length} className="aria-disabled:cursor-not-allowed aria-disabled:opacity-50" onClick={() => { if (start + pageSize < items.length) setRequested(page + 1); }}>Next</Button>
    </div>}
  </>;
}
const agentState: Record<string, string> = {
  investigated: "Investigation complete", succeeded: "Response received", rejected: "Response rejected",
  dispatching: "Investigating", unsettled: "Result unknown", failed: "Failed", skipped: "Skipped",
};
export const modelLimitMessages: Record<string, string> = {
  output_truncated: "The response stopped at its output limit.", output_filtered: "The provider filtered the response.",
  empty_output: "The provider returned no content.", invalid_json: "The response was not valid JSON.",
  invalid_structure: "The response did not match the required research workspace fields.",
  provider_rate_limited: "The provider asked Recursion to wait before sending more calls.",
  model_budget_reached: "The run reached an approved model limit.",
};


export function objectiveAgents(study: Record<string, unknown> | null, run?: ResearchRun | null) {
  const byId = new Map<string, Record<string, unknown>>();
  for (const item of [...(run?.agent_activity ?? []), ...records(study?.specialists), ...records(study?.specialist_failures)]) {
    const id = text(item.id);
    if (id) byId.set(id, { ...byId.get(id), ...item });
  }
  return [...byId.values()];
}

export function ObjectiveAgents({ study, run, recordId, path }: {
  study: Record<string, unknown> | null; run?: ResearchRun | null; recordId?: string; path?: string;
}) {
  const people = objectiveAgents(study, run);
  const [selected, setSelected] = useState<string>();
  const [query, setQuery] = useState("");
  const person = people.find(item => item.id === (recordId ?? selected)) ?? (recordId ? undefined : people[0]);
  const parent = people.find(item => person?.parent_id === item.id);
  const select = (id: unknown) => {
    if (typeof id !== "string") return;
    if (path) navigate(`${path}?view=agents&record=${encodeURIComponent(id)}`);
    else setSelected(id);
  };
  const matching = people.filter(item => `${text(item.role) ?? ""} ${text(item.question) ?? ""}`.toLowerCase().includes(query.trim().toLowerCase()));
  const evidence = records(person?.evidence);
  const proposals = records(person?.approaches);
  const workspaces = records(study?.experimental_workspaces).filter(item => item.specialist_id === person?.id);
  return <section className="surface-card grid gap-4 p-4 sm:p-5">
    <header className="flex items-center gap-3">
      <span className="icon-tile"><Bot size={19} aria-hidden /></span>
      <h2 className="studio-heading">Agent workspace</h2>
      <span className="ml-auto text-sm text-muted">{people.length} {people.length === 1 ? "specialist" : "specialists"}</span>
    </header>
    {person ? <div className="grid min-w-0 gap-4 md:grid-cols-[minmax(12rem,1fr)_minmax(0,2fr)]">
      <div className="grid min-w-0 content-start gap-2" aria-label="Research specialists">
        {(study?.proposal || run?.model_steps?.some(item => item.id === "plan")) && <p className="mb-2 flex items-center gap-2 text-sm text-muted"><Workflow size={16} aria-hidden /> Objective coordinator</p>}
        <Input aria-label="Find specialists" placeholder="Find specialists…" value={query} onChange={event => setQuery(event.target.value)} />
        {matching.length === 0 && <p className="text-sm text-muted">No specialists match.</p>}
        <RecordPage items={matching} label="Specialist" key={query}>{page => page.map(item => <button type="button" key={text(item.id)} aria-pressed={item.id === person.id}
          onClick={() => select(item.id)} className={`flex min-w-0 items-start gap-2 rounded-lg border border-transparent px-3 py-2 text-left text-sm hover:bg-hover aria-pressed:bg-select aria-pressed:text-brand ${item.parent_id ? "ml-4 border-l-2" : ""}`}>
          <Bot size={16} className="mt-0.5 shrink-0" aria-hidden />
          <span className="min-w-0 break-words"><strong>{text(item.role)}</strong><br />
            <span className="text-muted">{item.parent_id ? `Follow-up ${String(item.iteration ?? "")}` : `Specialist · ${text(item.id)?.slice(0, 8)}`}</span></span>
        </button>)}</RecordPage>
      </div>
      <div key={text(person.id)} className="grid min-w-0 content-start gap-4 border-t border-line pt-4 md:border-l md:border-t-0 md:pl-5 md:pt-0">
        <div className="grid gap-1">
          <h3 className="text-lg font-semibold tracking-tight">{text(person.role)}</h3>
          <p className="text-xs text-muted">{agentState[text(person.status) ?? ""] ?? "Investigation recorded"}</p>
          <p className="mt-1 max-w-prose text-sm leading-relaxed">{text(person.question)}</p>
          {parent && <p className="text-sm">Follows <button type="button" className="text-brand underline" onClick={() => select(parent.id)}>{text(parent.role)}</button></p>}
        </div>
        {(["failed", "rejected", "skipped"].includes(text(person.status) ?? "") || text(person.error)) &&
          <p className="rounded-lg bg-raised p-3 text-sm text-warning">
            {modelLimitMessages[text(person.failure_reason) ?? ""] ?? "This assignment did not publish an accepted result."}</p>}
        {proposals.length + workspaces.length > 0 && <div className="grid gap-2">
          <h4 className="eyebrow">Outputs</h4>
          {proposals.map((item, index) => <div key={index} className="grid gap-1 text-sm">
            {path ? <Link className="w-fit font-medium text-brand hover:underline" to={`${path}?view=experiments&record=${encodeURIComponent(`${person.id}:${index + 1}`)}`}>{text(item.title)}</Link> : text(item.title)}
            {text(item.hypothesis) && <p className="max-w-prose text-muted">{text(item.hypothesis)}</p>}
          </div>)}
          {workspaces.map(item => <p key={text(item.version_sha256)} className="flex items-center gap-2 text-sm">
            <FileCode2 size={16} className="shrink-0 text-muted" aria-hidden />
            {path && text(item.version_sha256) ? <Link className="font-medium text-brand hover:underline"
              to={`${path}?view=code&record=${encodeURIComponent(String(item.version_sha256))}`}>{text(item.title) || "Generated workspace"}</Link> : text(item.title)}
          </p>)}
        </div>}
        {evidence.length > 0 && <div className="grid gap-1">
          <h4 className="eyebrow">Evidence used</h4>
          {evidence.map(source => <p key={text(source.id)} className="text-sm">
            {path && text(source.id) ? <Link className="text-brand underline underline-offset-2" to={`${path}?view=resources&record=${encodeURIComponent(String(source.id))}`}>{text(source.name) || "Inspect source"}</Link> : text(source.name)}
          </p>)}
        </div>}
        {Array.isArray(person.open_questions) && person.open_questions.some(item => typeof item === "string") &&
          <div><h4 className="text-sm font-semibold">Open questions</h4><ul className="list-disc pl-5 text-sm">
            {person.open_questions.filter((item): item is string => typeof item === "string").map((item, index) => <li key={index}>{item}</li>)}
          </ul></div>}
        <details className="border-t border-line pt-3 text-xs text-muted">
          <summary className="cursor-pointer py-1 font-medium">Assignment details</summary>
          {text(person.creation_reason) && <p className="my-2 text-sm">{text(person.creation_reason)}</p>}
          {text(person.profile) && <p>Profile · {text(person.profile)}</p>}
          <p>Specialist ID · <code className="break-all">{text(person.id)}</code></p>
          {!evidence.length && <p>No evidence receipt for this assignment yet.</p>}
        </details>
      </div>
    </div> : <p className="text-sm text-muted">{recordId ? "This specialist is unavailable in the current research context." :
      "Specialists appear here as their assignments are admitted."}</p>}
  </section>;
}

export function objectiveSources(study: Record<string, unknown> | null) {
  const gathered = [...records(study?.collected_project_sources), ...records(study?.collected_public_sources),
    ...records(study?.specialists).flatMap(item => records(item.evidence))];
  return [...new Map(gathered
    .filter(source => typeof source.id === "string").map(source => [source.id, source])).values()];
}

/** Preserve a supplied title but disambiguate host-only receipts by page.
 * Never expose query parameters as a label or link a credential-bearing URL. */
export function sourceReference(source: Record<string, unknown>) {
  const name = text(source.name)?.trim();
  const fallback = { title: name || "Unnamed source", href: undefined };
  const url = text(source.url);
  if (!url || !url.startsWith("https://")) return fallback;
  try {
    const page = new URL(url);
    if (page.protocol !== "https:" || page.username || page.password) return fallback;
    const title = !name || name.toLowerCase() === page.hostname
      ? page.host + (page.pathname === "/" ? "" : page.pathname)
      : name;
    return { title, href: page.href };
  } catch {
    return fallback;
  }
}

const plannedResourceStatus = {
  available: "Available in plan", optional: "Optional", missing: "Not available", unsupported: "Unsupported", pending: "Needs verification",
} as const;

export function ObjectiveResourceReadiness({ plan, study }: {
  plan: ResearchPlan; study: Record<string, unknown> | null;
}) {
  const receipt = record(study?.objective_completeness);
  const checked = receipt?.version === 1 ? receipt : undefined;
  const requirements = record(checked?.requirements);
  const noDataset = text(requirements?.no_dataset_reason)?.trim();
  const noDependency = text(requirements?.no_dependency_reason)?.trim();
  const planned = plan.required_resources ?? [];
  const unresolved = [...new Map(records(checked?.workspaces).flatMap(check => {
    const digest = text(check.workspace_version_sha256);
    if (check.status !== "blocked" || !digest || !/^[a-f0-9]{64}$/.test(digest)) return [];
    const items = records(check.missing_resources).flatMap(item => {
      const id = text(item.id);
      const category = text(item.category);
      const expectation = text(item.expectation)?.trim();
      return id && category && expectation ? [{ id, category, expectation }] : [];
    });
    return items.length > 0 ? [[digest, items] as const] : [];
  })).entries()];
  if (!planned.length && !plan.development_dataset && !noDataset && !noDependency && !unresolved.length) return null;

  return <section className={panel + " grid min-w-0 gap-3"} aria-label="Resource readiness">
    <header className="grid gap-1">
      <h2 className="studio-heading">Resource readiness</h2>
      <p className="text-sm text-muted">Plan inputs and recorded workspace checks. These do not grant execution approval.</p>
    </header>
    {plan.development_dataset && <div className="grid gap-1 text-sm">
      <h3 className="font-semibold">Attached development dataset</h3>
      <p className="break-words">{plan.development_dataset.name}</p>
    </div>}
    {planned.length > 0 && <ul aria-label="Planned resources" className="grid gap-2">
      {planned.map((item, index) => <li key={index} className="grid min-w-0 gap-0.5 border-t border-line pt-2 text-sm">
        <p className="break-words font-medium">{item.label}</p>
        <p className="text-xs text-muted">{item.required ? "Required" : "Not required"}
          {item.status && Object.hasOwn(plannedResourceStatus, item.status) ? " · " + plannedResourceStatus[item.status] : ""}</p>
        <p className="break-words">{item.detail}</p>
      </li>)}
    </ul>}
    {(noDataset || noDependency) && <dl aria-label="Inputs the study did not need" className="grid gap-2 text-sm">
      {noDataset && <div><dt className="font-semibold">No dataset proposed</dt><dd className="break-words">{noDataset}</dd></div>}
      {noDependency && <div><dt className="font-semibold">No extra dependency proposed</dt><dd className="break-words">{noDependency}</dd></div>}
    </dl>}
    {!!unresolved.length && <section className="grid gap-2 border-t border-line pt-3" aria-label="Missing prerequisites in recorded checks">
      <h3 className="text-sm font-semibold">Missing prerequisites in recorded checks</h3>
      <p className="text-xs text-muted">These checks describe individual workspace versions, not the current status of every candidate.</p>
      <RecordPage items={unresolved} label="Workspace">{page => page.map(([digest, items]) =>
        <article key={digest} className="grid min-w-0 gap-1 text-sm">
          <h4 className="font-medium">Workspace <code>{digest.slice(0, 12)}</code></h4>
          <ul className="grid list-disc gap-1 pl-5">
            {items.map((item, index) => <li key={index} className="break-words">
              <span className="font-medium capitalize">{item.category}: </span>{item.expectation}
            </li>)}
          </ul>
        </article>)}</RecordPage>
    </section>}
  </section>;
}

export function ObjectiveEvidence({ study, recordId, path }: {
  study: Record<string, unknown> | null; recordId?: string; path?: string;
}) {
  const [query, setQuery] = useState("");
  const needle = recordId ? "" : query.trim().toLowerCase();
  const all = objectiveSources(study);
  const sources = all.filter(source => (!recordId || source.id === recordId) &&
    (!needle || [source.name, source.url, source.excerpt].some(value => text(value)?.toLowerCase().includes(needle))));
  const publicUrls = new Set(all.flatMap(source => {
    const url = text(source.url)?.trim().split("#", 1)[0];
    return url ? [url] : [];
  }));
  const publicExcerpts = all.filter(source => text(source.url)?.trim() && text(source.excerpt)?.trim()).length;
  const references = new Map(all.map(source => [source.id, sourceReference(source)]));
  const claims = records(study?.citation_audit).flatMap(item => records(item.claims))
    .filter(claim => !recordId || claim.evidence_id === recordId);
  const matched = claims.filter(claim => claim.quote_matched === true).length;
  return <section className={panel + " grid min-w-0 gap-4"} aria-label="Evidence and citations">
    <header className="grid min-w-0 gap-1">
      <p className="studio-kicker">Research notebook · Evidence</p>
      <h2 className="studio-heading flex items-center gap-2"><Library size={17} aria-hidden /> Evidence and citations</h2>
      <p className="max-w-prose text-sm text-muted">Trace what the research cited back to its recorded sources.</p>
      {recordId && path && <Link className="inline-flex min-h-9 w-fit items-center text-sm text-brand underline"
        to={path + "?view=resources"}>All evidence</Link>}
    </header>
    {!recordId && study && <dl aria-label="Evidence coverage" className="grid grid-cols-2 gap-3 rounded-xl bg-bg p-4 sm:grid-cols-3 lg:grid-cols-5">
      {([
        ["Project source receipts", all.filter(source => !text(source.url)?.trim()).length],
        ["Distinct public URLs", publicUrls.size],
        ["Retained public excerpts", publicExcerpts],
        ["Quotes matched", matched],
        ["Quotes not verified", claims.length - matched],
      ] as const).map(([label, value]) => <div key={label} className="min-w-0">
        <dt className="text-xs text-muted">{label}</dt><dd className="text-xl font-semibold tabular-nums">{value}</dd>
      </div>)}
    </dl>}
    <section aria-label="Recorded sources" className="grid min-w-0 gap-2">
      <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h3 className="text-sm font-semibold">Recorded sources</h3>
        {!recordId && all.length > 0 && <p className="text-xs text-muted">{sources.length} of {all.length} source receipts match</p>}
      </div>
      {!recordId && all.length > 0 && <Input aria-label="Find sources" placeholder="Search sources" value={query} onChange={event => setQuery(event.target.value)} />}
      {!sources.length && <p className="text-sm text-muted">{all.length ? "No source receipt matches." : "No source receipt has been recorded for this run."}</p>}
      <RecordPage items={sources} label="Source" key={"sources:" + (recordId ?? "") + ":" + query}>{page => page.map(source =>
        <article key={text(source.id)} className="grid min-w-0 gap-1 border-t border-line py-3">
          <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
            <h4 className="min-w-0 text-sm font-medium [overflow-wrap:anywhere]">{references.get(source.id)?.title}</h4>
            <p className="text-xs text-muted">{source.source_kind === "publisher_deposited_abstract" ? "Publisher-deposited abstract" :
              source.source_kind === "pdf_extracted_passage" ? `PDF passage · Page ${String(source.page_number ?? "unknown")}` :
              source.url ? "Public reference" : "Project knowledge"}</p>
          </div>
          {references.get(source.id)?.href && <a className="inline-flex w-fit items-center gap-1 py-1 text-xs text-brand hover:underline"
            href={references.get(source.id)?.href} target="_blank" rel="noreferrer">Open source<span className="sr-only">: {references.get(source.id)?.title} (new tab)</span> <ExternalLink size={13} aria-hidden /></a>}
          {!source.url && text(source.version_id) && <p className="break-all text-xs text-muted">Retrieved document version <code>{text(source.version_id)}</code></p>}
          {source.source_kind === "publisher_deposited_abstract" && <p className="text-xs text-muted">Abstract only. This receipt does not verify the full text.</p>}
          {text(source.excerpt)?.trim() ? <details open={Boolean(recordId)} className="text-sm text-muted">
            <summary className="cursor-pointer py-1 text-xs font-medium">Recorded excerpt</summary>
            <p className="mt-1 max-w-prose break-words border-l-2 border-line pl-3 leading-relaxed">{text(source.excerpt)}</p>
          </details> : <p className="text-xs text-muted">No excerpt is available in this receipt.</p>}
        </article>,
      )}</RecordPage>
    </section>
    <section aria-label="Citation checks" className="grid min-w-0 gap-2 border-t border-line pt-3">
      <h3 className="text-sm font-semibold">Citation checks</h3>
      <p className="max-w-prose text-xs text-muted">A quote match verifies wording only. Claims and experiment results need separate checks.</p>
      {!claims.length && <p className="text-sm text-muted">No citation checks were recorded{recordId ? " for this source" : ""}.</p>}
      <RecordPage items={claims} label="Citation" key={"claims:" + (recordId ?? "")}>{page => page.map((claim, index) =>
        <article key={index} className="grid min-w-0 grid-cols-1 gap-1 border-t border-line py-3 [overflow-wrap:anywhere]">
          <p className={"text-xs font-semibold " + (claim.quote_matched === true ? "text-positive" : "text-warning")}>
            {claim.quote_matched === true ? "Quote matched" : "Quote unverified"}
          </p>
          {text(claim.claim) && <p className="max-w-prose break-words text-sm">{text(claim.claim)}</p>}
          {text(claim.quote) && <details open={Boolean(recordId)} className="text-xs text-muted">
            <summary className="cursor-pointer py-1 font-medium">Check quotation</summary>
            <blockquote className="my-1 max-w-prose break-words border-l-2 border-line pl-3 text-sm">{text(claim.quote)}</blockquote>
          </details>}
          {!recordId && path && references.has(claim.evidence_id) && <Link className="w-fit max-w-full text-xs text-brand underline [overflow-wrap:anywhere]"
            to={path + "?view=resources&record=" + encodeURIComponent(String(claim.evidence_id))}>
            {"Inspect source: " + references.get(claim.evidence_id)?.title}
          </Link>}
        </article>,
      )}</RecordPage>
    </section>
  </section>;
}
function requestedPublicSourceRetrieved(requirement: unknown, study: Record<string, unknown> | null) {
  // Only current-run public receipts survived backend excerpt hash verification.
  // Do not infer that another URL on the same host or one of several URLs met the requirement.
  const urls = [...new Set(text(requirement)?.match(/https:\/\/[^\s<>"()[\]{}]+/g) ?? [])];
  if (urls.length !== 1) return false;
  return records(study?.collected_public_sources).some(source =>
    source.url === urls[0] && Boolean(text(source.excerpt)?.trim()) &&
    /^[a-f0-9]{64}$/.test(text(source.excerpt_sha256) ?? "") &&
    Number.isFinite(Date.parse(text(source.retrieved_at) ?? "")));
}

function responseRecoveryMessage(item: Record<string, unknown>) {
  if (item.status === "succeeded") return "A shorter model response recovered an interrupted assignment.";
  if (item.status !== "budget_denied") return "Recovery was attempted for an interrupted assignment; model dispatch is not confirmed.";
  const prefix = "Model response recovery was blocked before dispatch.";
  switch (item.budget_gate) {
    case "aggregate_calls": return prefix + " The run had no approved model calls remaining.";
    case "specialist_calls": return prefix + " The specialist had no approved model calls remaining.";
    case "aggregate_tokens": return prefix + " The run’s approved token budget was insufficient.";
    case "specialist_tokens": return prefix + " The specialist’s approved token budget was insufficient.";
    case "spend": return prefix + " The approved spending budget was insufficient.";
    case "provider_input_bound": return prefix + " The input could not be kept within the provider’s approved input bound.";
    case "specialist_context": return prefix + " The request exceeded the specialist’s context allowance.";
    case "route_context": return prefix + " The request exceeded the model route’s context allowance.";
    case "specialist_slots": return prefix + " No approved specialist slots were available.";
    case "synthesis_reserve": return prefix + " The remaining budget was reserved for synthesis.";
    default: return prefix + " The approved model budget did not permit recovery.";
  }
}

export function ObjectiveOverview({ run, study }: { run: ResearchRun; study: Record<string, unknown> | null }) {
  const memory = run.investigation.evidence;
  if (memory?.review_kind === "project_memory") return <section className={`${panel} grid gap-3`}>
    <h2 className="font-semibold">Offline project review</h2>
    <p>{text(memory.observation)}</p>
    <p className="text-sm text-muted">This review used project history only. No specialists ran or verified a new answer.
      To start model research, revise the plan and approve model use.</p>
  </section>;
  const people = objectiveAgents(study, run);
  const workspaces = records(study?.experimental_workspaces);
  const evaluations = records(study?.citation_audit).filter(item => item.experiment_executed === true);
  const references = objectiveSources(study);
  const matches = records(study?.resource_matches);
  const hypotheses = records(study?.hypotheses);
  const gaps = Array.isArray(study?.resource_gaps) ? study.resource_gaps.filter((item): item is string => typeof item === "string") : [];
  return <section className={`${panel} grid gap-3`}>
    <h2 className="font-semibold">Research activity</h2>
    {text(record(study?.proposal)?.methodology) && <p className="text-sm">{text(record(study?.proposal)?.methodology)}</p>}
    {records(record(study?.proposal)?.needs).length > 0 && <details>
      <summary className="cursor-pointer text-sm font-medium">Proposed resources and why they matter</summary>
      <ul className="mt-2 grid gap-2 text-sm">
        {records(record(study?.proposal)?.needs).map((need, index) => <li key={index}>
          <strong>{text(need.resource)}</strong> · {need.required === true ? "Required" : "Optional"} — {text(need.purpose)}
        </li>)}
      </ul>
      <p className="mt-2 text-xs text-muted">Only retrieved sources appear as evidence.</p>
    </details>}
    {run.investigation.status === "failed" && <p className="text-sm text-failure">The investigation ended before it published findings. Open Agents for recorded assignment outcomes.</p>}
    {!people.length && !study && <p className="text-sm text-muted">Research activity will appear as the worker admits assignments and records evidence.</p>}
    {people.slice(0, 8).map(item => <p key={text(item.id)} className="flex gap-2 text-sm"><Bot className="shrink-0" size={16} aria-hidden />
      <span><strong>{text(item.role)}</strong> · {agentState[text(item.status) ?? ""] ?? "Assignment recorded"}. {text(item.question)}</span></p>)}
    {people.length > 8 && <p className="text-sm text-muted">Showing 8 of {people.length} specialists. Open Agents for all assignments.</p>}
    {matches.length > 0 && <div className="grid gap-1 text-sm">
      <h3 className="font-medium">Resource search</h3>
      {matches.map((match, index) => {
        const ids = Array.isArray(match.source_ids) ? match.source_ids : [];
        const names = references.filter(source => ids.includes(source.id)).map(source => sourceReference(source).title);
        return <p key={index} className="break-words"><strong>{text(match.resource)}</strong>
          {match.required === true ? " · Required" : " · Optional"} · {match.status === "evaluator_input"
            ? text(match.dataset_version_id)
                ? "Development dataset " + (text(match.verified_source) ?? "linked") + " · version " + text(match.dataset_version_id)
                : "Supplied cases available only to the evaluator" : names.length ? names.join(", ")
                : requestedPublicSourceRetrieved(match.resource, study) ? "Requested source retrieved; supporting passage not verified."
                  : "No matching passage"}</p>;
      })}
      <p className="text-xs text-muted">{study?.public_lookup === "attempted" ? "Public lookup attempted."
        : study?.public_lookup === "not_needed" ? "Public lookup skipped." : "Public lookup disabled."}
        {" "}Matching passages are leads. They do not verify resource readiness.</p>
    </div>}
    {references.length > 0 && <p className="text-sm">{references.length} source {references.length === 1 ? "receipt" : "receipts"} recorded.</p>}
    {records(study?.response_retries).map(item => <p key={text(item.operation_id)} className="text-sm text-muted">
      {responseRecoveryMessage(item)}
    </p>)}
    {hypotheses.length > 0 && <p className="text-sm">{hypotheses.length} prioritized hypotheses. Open Findings for the proposed tests.</p>}
    {records(study?.public_reference_issues).map((issue, index) => <p key={index} className="break-words text-sm text-muted">
      {text(issue.reason) === "reference_timeout" ? "Request timed out" :
        text(issue.reason) === "search_blocked_before_dispatch" ? "Search blocked before sending a request" :
        text(issue.reason) === "search_no_approved_hits" ? "Search returned no results on approved hosts" :
        text(issue.reason) === "search_no_matches" ? "Search returned no usable results" :
        text(issue.reason) === "search_policy_denied" ? "Search was blocked by policy; dispatch was not verified" :
        text(issue.reason) === "reference_http_status" ? (
          typeof issue.http_status === "number" && Number.isInteger(issue.http_status) &&
          issue.http_status >= 100 && issue.http_status <= 599
            ? "Source returned HTTP " + issue.http_status : "Source returned an unsuccessful HTTP response") :
        text(issue.reason) === "reference_media_unsupported" ? "Unsupported source format" :
        text(issue.reason) === "reference_encoding_unsupported" ? "Unsupported source encoding" :
        text(issue.reason) === "reference_pdf_extractor_unavailable" ? "PDF text extraction is unavailable" :
        text(issue.reason) === "reference_pdf_unreadable" ? "Could not extract readable PDF text" :
        text(issue.reason) === "reference_transport_unavailable" ? "Could not connect to the source" :
        text(issue.reason) === "no_readable_passage" ? "No readable passage" : "Reference unavailable or outside approved hosts"}
      {issue.discovery_provider === "brave" && " (found via Brave)"}
      {" · "}{text(issue.url)?.split(/[?#]/)[0]?.replace(/\/\/[^/]*@/, "//")}
    </p>)}
    {workspaces.map(item => <p key={text(item.version_sha256)} className="flex gap-2 text-sm"><FileCode2 className="shrink-0" size={16} aria-hidden /> Generated workspace · {text(item.title)}</p>)}
    {evaluations.length > 0 && <p className="text-sm">{evaluations.length} candidate checks recorded during investigation.</p>}
    {gaps.filter(gap => !hasIndependentExperimentResult(run.restricted_execution) ||
      !["Awaiting independent binding and sandbox results for the registered development contract.",
        "No experimental result was measured for this objective."].includes(gap))
      .map(gap => <p key={gap} className="text-sm text-muted">{gap}</p>)}
  </section>;
}

export function ExperimentalCode({ study, recordId }: { study: Record<string, unknown> | null; recordId?: string }) {
  const versions = records(study?.experimental_workspaces);
  const [versionId, setVersionId] = useState(recordId);
  const [filePath, setFilePath] = useState<string>();
  const version = versions.find(item => item.version_sha256 === versionId);
  const files = records(version?.files);
  const file = files.find(item => item.path === filePath);
  const parent = versions.find(item => item.version_sha256 === version?.parent_sha256);
  const parentFiles = records(parent?.files);
  const parentFile = parentFiles.find(item => item.path === file?.path);
  const removed = parentFiles.filter(item => !files.some(current => current.path === item.path));
  const before = text(parentFile?.content);
  const after = text(file?.content);
  const beforeLines = before?.split("\n") ?? [];
  const afterLines = after?.split("\n") ?? [];
  let first = 0;
  let tail = 0;
  while (first < Math.min(beforeLines.length, afterLines.length) && beforeLines[first] === afterLines[first]) first++;
  while (tail + first < Math.min(beforeLines.length, afterLines.length) && beforeLines.at(-1 - tail) === afterLines.at(-1 - tail)) tail++;
  return <section className={`${panel} grid gap-3`}>
    <div><h2 className="font-semibold">Experimental workspace</h2><p className="text-sm text-muted">Code generation is not evidence of isolated execution or independent evaluation.</p></div>
    {!versions.length && <p className="text-sm text-muted">No generated workspace version has been recorded.</p>}
    {recordId && !version && versions.length > 0 && <p className="text-sm text-muted">That workspace version is unavailable in this research context.</p>}
    <div className="grid min-w-0 gap-3 md:grid-cols-[minmax(12rem,1fr)_minmax(0,3fr)]">
      <div className="grid content-start gap-1" aria-label="Workspace versions">
        {versions.map(item => <button key={text(item.version_sha256)} type="button" aria-pressed={item === version}
          onClick={() => { setVersionId(text(item.version_sha256)); setFilePath(undefined); }}
          className="break-words rounded-md border border-line px-3 py-2 text-left text-sm aria-pressed:border-brand">{text(item.title)} · {text(item.specialist_role)}</button>)}
      </div>
      {version && <div className="grid min-w-0 content-start gap-3 border-t border-line pt-3 md:border-l md:border-t-0 md:pl-4 md:pt-0">
        <p className="text-sm">{text(version.hypothesis)}</p><p className="text-sm text-muted">{text(version.proposed_test)}</p>
        {text(version.entrypoint) && <p className="break-all text-sm">Entry point <code>{text(version.entrypoint)}</code></p>}
        <dl className="grid gap-1 text-sm">{([
          ["metric", "Metric"], ["baseline", "Baseline"], ["acceptance_criterion", "Acceptance"], ["representative_inputs", "Representative inputs"],
        ] as const).map(([key, label]) => <div key={key}><dt className="inline font-medium">{label} </dt><dd className="inline">{text(record(version.design)?.[key])}</dd></div>)}</dl>
        <details className="text-xs text-muted"><summary className="cursor-pointer">Version fingerprints</summary>
          <p className="break-all">Version {text(version.version_sha256)}</p>{parent && <p className="break-all">Parent {text(parent.version_sha256)}</p>}</details>
        <div className="grid content-start gap-1" aria-label="Workspace files">{files.map(item => {
          const previous = parentFiles.find(other => other.path === item.path);
          return <button key={text(item.path)} type="button" aria-pressed={item === file} onClick={() => setFilePath(text(item.path))}
            className="break-all rounded border border-line px-2 py-1 text-left font-mono text-xs aria-pressed:border-brand">
            {text(item.path)} · {text(item.kind)?.replaceAll("_", " ")}{parent && (previous ? previous.sha256 !== item.sha256 ? " · changed" : "" : " · added")}
          </button>;
        })}{removed.map(item => <p key={text(item.path)} className="break-all text-xs text-muted">{text(item.path)} · removed</p>)}</div>
        {file && <>
          <pre tabIndex={0} aria-label={text(file.path)} className="max-h-80 overflow-auto rounded bg-bg p-3 text-xs">{codePreview(after ?? "", text(file.path)?.match(/\.([^.]+)$/)?.[1] ?? "")}</pre>
          <p className="break-all text-xs text-muted">SHA-256 {text(file.sha256)}</p>
          {parentFile && before !== after && <details><summary className="cursor-pointer text-sm font-medium">Compare with parent version</summary>
            <pre tabIndex={0} aria-label="Changes from parent" className="max-h-72 overflow-auto rounded bg-bg p-3 text-xs">
              {beforeLines.slice(first, beforeLines.length - tail).map((line, i) => <span key={`before-${i}`} className="text-failure">− {line}{"\n"}</span>)}
              {afterLines.slice(first, afterLines.length - tail).map((line, i) => <span key={`after-${i}`} className="text-positive">+ {line}{"\n"}</span>)}
            </pre></details>}
        </>}
      </div>}
    </div>
  </section>;
}
