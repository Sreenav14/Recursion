import { AgentBrief } from "./AgentBrief";
import { useEffect, useRef, useState } from "react";
import { ResourceNeeds } from "./ObjectivePreview";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Bot, Box, CheckCircle2, Clock3, Code2, Download, FileText, FlaskConical, House, Library, LineChart, Network, Search } from "lucide-react";
import { useArtifacts, useDatasets, useDevelopmentInputAvailability } from "../../api/queries";
import { useSession } from "../../api/session";
import { saveVerifiedDownload } from "../../api/client";
import { Button, buttonClass } from "../../components/ui/Button";
import { Dialog } from "../../components/ui/Dialog";
import { Field, Input, Textarea } from "../../components/ui/Input";
import { Select } from "../../components/ui/Select";
import { Notice, ProblemNotice } from "../../components/ui/Notice";
import { Tabs } from "../../components/ui/Tabs";
import { researchPath, type AutomaticSetupBlocker, type ObjectiveModelBudget, type ResearchLane, type ResearchPlan, type ResearchRunAction } from "../../lib/research";
import { useIdempotentAction } from "../../lib/idempotency";
import { ApiError } from "../../lib/problem";
import { Link, navigate } from "../../lib/router";
import type { ProjectScope } from "../../lib/types";
import { CampaignsTab } from "../project/CampaignsTab";
import { ResearchRunHeader } from "./ResearchRunHeader";
import { SavedStudyInputs } from "./StudyInputs";
import { PublicDatasetSetup } from "./PublicDatasetSetup";
import { pendingSetupChecks, SetupReadiness } from "./SetupReadiness";
import { RunJourney } from "./RunJourney";
import { ExperimentActivitySummary, ResearchAgentActivity, ResearchOutputs, ResearchSynthesis } from "./ResearchWorkPanels";
import { ExperimentHistory, NumericExecutionResult } from "./ExperimentHistory";
import { awaitingAutomaticExperiment, awaitingRegisteredRevision, decisionConfirmed, experimentExecutionLabel, ExperimentalCode, pythonEvaluationProposal, hasIndependentExperimentResult, independentlyScoredVersions, modelLimitMessages, ObjectiveEvidence, ObjectiveOverview, ObjectiveResourceReadiness, objectiveAgents, objectiveSources, sourceReference, objectiveOutcome, record, records, text } from "./ObjectiveRunViews";
import { researchHistoryKey } from "./ResearchHistory";
import { RepositoryAttachment, useRepositoryAttachment } from "./RepositoryAttachment";

import { ExperimentLaboratory, FixtureOutcome, ResearchOutcome, SandboxRecords, researchRecordPath, studyApproaches } from "./ResearchExperimentStudio";

const approvalAttempts = new Map<string, "pending" | "uncertain">();

const tabs = [
  { id: "activity", label: "Overview", icon: House }, { id: "agents", label: "Agents", icon: Network },
  { id: "resources", label: "Evidence", icon: Library },
  { id: "experiments", label: "Experiments", icon: FlaskConical }, { id: "sandboxes", label: "Sandboxes", icon: Box },
  { id: "findings", label: "Findings", icon: LineChart }, { id: "code", label: "Outputs", icon: FileText },
] as const;
type View = typeof tabs[number]["id"];
const active = ["queued", "running", "reconciling"];
const statusLabel = {
  queued: "Queued", running: "Running", reconciling: "Recovering", succeeded: "Completed",
  failed: "Failed", cancelled: "Canceled",
};

function deniedScopedRead(error: unknown) {
  return error instanceof ApiError && [401, 403, 404].includes(error.status);
}

export function RecordedActivity({ scope, planId, running, changed, objectiveReview = false }: {
  scope: ProjectScope; planId: string; running: boolean; changed: string; objectiveReview?: boolean;
}) {
  const { client } = useSession();
  const { workspaceId, projectId } = scope;
  const [cursors, setCursors] = useState<string[]>([]);
  const pageHeading = useRef<HTMLHeadingElement>(null);
  const cursor = cursors.at(-1);
  const history = useQuery({
    queryKey: ["research-activity", workspaceId, projectId, planId, cursor ?? null],
    queryFn: ({ signal }) => client.researchActivity(scope, planId, cursor, signal),
    refetchInterval: running && !cursor ? 3000 : false,
  });
  const refresh = history.refetch;
  useEffect(() => {
    if (!cursor) void refresh({ cancelRefetch: false });
  }, [refresh, cursor, changed]);
  const labels = { investigation: "Investigation", experiment: objectiveReview ? "Evaluation criteria review" : "Experiment", confirmation: "Independent confirmation",
    specialist: "Specialist follow-up", adaptive: "Adaptive experiment" };
  const page = deniedScopedRead(history.error) ? undefined : history.data;
  const events = [...new Map(page?.items.map(event => [event.id, event])).values()];
  const next = page?.next_cursor;
  return <section className={panel} aria-labelledby="recorded-activity">
    <h2 id="recorded-activity" ref={pageHeading} tabIndex={-1} className="mb-2 font-semibold">Recorded activity</h2>
    {history.isPending && <p role="status" className="text-sm text-muted">Loading recorded activity…</p>}
    {history.error && <div className="grid gap-2">
      {page && <p role="status" className="text-sm text-muted">Showing the last recorded activity available.</p>}
      <ProblemNotice error={history.error} />
      <div><Button onClick={() => void history.refetch()}>Refresh activity</Button></div></div>}
    {history.isSuccess && !events.length && <p className="text-sm text-muted">No lane transitions have been recorded yet.</p>}
    {page && events.length > 0 && <p role="status" className="mb-1 text-xs text-muted">
      {cursor ? `Activity page ${cursors.length + 1}` : "Latest activity"} · {events.length} recorded events
    </p>}
    {events.length > 0 && <ol className="divide-y divide-line">
      {events.map(event => <li key={event.id} className="flex flex-wrap justify-between gap-1 py-2 text-sm">
        <span>{labels[event.lane]} · {statusLabel[event.status]}{event.attempt > 0 && ` · Attempt ${event.attempt}`}</span>
        <time className="text-muted" dateTime={event.occurred_at}>{new Date(event.occurred_at).toLocaleString()}</time>
      </li>)}
    </ol>}
    <div className="mt-2 flex flex-wrap gap-2">
      {cursor && <Button onClick={() => {
        pageHeading.current?.focus();
        setCursors(previous => previous.slice(0, -1));
      }}>Back to newer activity</Button>}
      {next && !cursors.includes(next) && <Button disabled={history.isFetching}
        onClick={() => {
          pageHeading.current?.focus();
          setCursors(previous => [...previous, next]);
        }}>Load earlier activity</Button>}
    </div>
  </section>;
}
const panel = "min-w-0 rounded-xl border border-line bg-panel p-4 sm:p-5";

function count(value: unknown) { return typeof value === "number" ? value : undefined; }
function texts(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}
function currentView(): View {
  const requested = new URLSearchParams(window.location.search).get("view");
  if (requested === "outputs") return "code";
  return tabs.find(item => item.id === requested)?.id ?? "activity";
}

function Stamp({ value }: { value?: string | null }) {
  return value ? <time className="text-xs text-muted" dateTime={value}>{new Date(value).toLocaleString()}</time> : null;
}

function TimelineLane({ title, lane, criteriaOnly = false }: { title: string; lane: ResearchLane; criteriaOnly?: boolean }) {
  const Icon = lane.status === "succeeded" ? CheckCircle2 : Clock3;
  const status = criteriaOnly && lane.status === "succeeded" ? "Criteria reviewed" : statusLabel[lane.status];
  const modelErrors: Record<string, string> = {
    objective_model_runtime_unavailable: "The research worker has no approved model runtime available. Check the worker setup before retrying.",
    objective_model_quota_unavailable: "An approved request or token window is unavailable. Check the provider account quota.",
    objective_model_outcome_uncertain: "A previous model call has an unknown outcome. Reconcile its receipt before retrying.",
    objective_model_policy_denied: "The run reached its model budget or lacks a verified free model route.",
  objective_project_evidence_unavailable: "A source used by this run is no longer available. Recursion stopped instead of using stale evidence.",
    objective_model_route_or_provider_failed: "A model call did not produce an accepted response. Open Agents for assignment details.",
    objective_model_provider_rate_limited: "The provider limited requests. Wait for its cooldown before starting a new revision.",
  };
  return <section className={panel}>
    <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
      <h3 className="font-semibold">{title}</h3>
      <span className="flex items-center gap-1.5 text-sm text-muted"><Icon size={15} aria-hidden />{status}</span>
    </div>
    <ol className="ml-2 grid gap-3 border-l border-line pl-4 text-sm">
      <li><p>Work queued</p><Stamp value={lane.queued_at} /></li>
      {lane.status !== "queued" && <li>
        <p>{status} · {lane.attempt} {lane.attempt === 1 ? "attempt" : "attempts"}</p>
        <Stamp value={lane.changed_at} />
      </li>}
    </ol>
    {lane.error && <p className="mt-3 break-words text-sm text-failure">{modelErrors[lane.error] ?? lane.error.replaceAll("_", " ")}</p>}
    {criteriaOnly && lane.status === "succeeded" ? <p className="mt-3 text-sm text-muted">No candidate was executed or scored in this stage.</p>
      : text(lane.evidence?.observation) && <p className="mt-3 text-sm text-muted">{text(lane.evidence?.observation)}</p>}
  </section>;
}

function ResearchIssues({ evidence, planPath }: { evidence: NonNullable<ResearchLane["evidence"]>; planPath: string }) {
  const specialist = record(evidence.specialist);
  const trigger = text(specialist?.trigger);
  const patch = record(evidence.patch);
  const baselineMismatch = evidence.status === "baseline_mismatch";
  const patchUnavailable = patch?.status === "integration_unavailable";
  if (!trigger && !baselineMismatch && !patchUnavailable) return null;
  return <section className={`${panel} grid gap-3`}>
    <h2 className="font-semibold">Issues and research gaps</h2>
    <ul className="grid gap-3 text-sm">
      {baselineMismatch && <li><p className="font-medium">Baseline behavior differed</p>
        <p className="text-muted">The evaluator stopped before comparing candidates.</p></li>}
      {trigger && <li><p className="font-medium">{trigger}</p>
        {text(specialist?.recommendation) && <p className="text-muted">{text(specialist?.recommendation)}</p>}
        <Link className="text-brand underline" to={`${planPath}?view=experiments`}>Inspect development evidence</Link></li>}
      {patchUnavailable && <li><p className="font-medium">Patch integration could not be verified</p>
        <Link className="text-brand underline" to={`${planPath}?view=findings`}>Inspect evaluation receipt</Link></li>}
    </ul>
  </section>;
}

function StaticDependencies({ review }: { review?: ResearchLane | null }) {
  const gaps = record(review?.evidence?.gaps);
  if (!gaps) return <Notice tone="info">Dependency findings will appear after the static review completes.</Notice>;
  const imports = records(gaps.imports);
  const groups = [
    ["Dynamic calls or parser limits", texts(gaps.dynamic_paths)],
    ["Callers outside the proposed scope", texts(gaps.external_callers)],
    ["Scoped Python tests", texts(gaps.scoped_tests)],
    ["Dependency manifests for the scope", texts(gaps.dependency_manifests)],
    ["Files without parse evidence", texts(gaps.unparsed_paths)],
  ] as const;
  return <section className={`${panel} grid gap-4`}>
    <h2 className="text-lg font-semibold">Dependency review</h2>
    {imports.length > 0 && <div>
      <h3 className="font-medium">Unresolved or out-of-scope imports</h3>
      <ul className="grid gap-2 text-sm">{imports.map(item => <li key={text(item.path)}>
        <code className="break-all">{text(item.path)}</code>
        {texts(item.unresolved).length > 0 && <p className="break-words text-muted">Unresolved · {texts(item.unresolved).join(", ")}</p>}
        {texts(item.outside_scope).length > 0 && <p className="break-words text-muted">Outside scope · {texts(item.outside_scope).join(", ")}</p>}
      </li>)}</ul>
    </div>}
    {groups.map(([title, paths]) => paths.length > 0 && <div key={title}>
      <h3 className="font-medium">{title}</h3>
      <ul className="grid gap-1 text-sm text-muted">{paths.map(path => <li key={path}><code className="break-all">{path}</code></li>)}</ul>
    </div>)}
    {!imports.length && groups.every(([, paths]) => paths.length === 0) &&
      <p className="text-sm text-muted">The review recorded no dependency paths for this scope.</p>}
    <p className="text-sm text-muted">{text(review?.evidence?.limitation)}</p>
  </section>;
}

function StaticSpecialists({ assignments, followUp }: { assignments: unknown; followUp?: ResearchLane | null }) {
  const completed = records(followUp?.evidence?.specialists);
  const suggestions = records(assignments);
  return <section className={`${panel} grid gap-3`}>
    <h2 className="text-lg font-semibold">Specialist follow-up</h2>
    {followUp && <p role="status" className="text-sm text-muted">{statusLabel[followUp.status]}</p>}
    {completed.length > 0 ? <ul className="grid gap-3">
      {completed.map(item => <li key={text(item.task_id)} className="grid min-w-0 gap-1">
        <h3 className="font-medium">{text(item.role)}</h3>
        <p className="text-sm text-muted">{text(item.summary)}</p>
        <details className="text-sm">
          <summary className="cursor-pointer font-medium">Inspect evidence</summary>
          <p className="my-2">{text(item.trigger)}</p>
          <ul className="grid gap-2">{records(item.references).map(reference => <li key={text(reference.path)} className="grid gap-1 break-all">
            <code>{text(reference.path)}</code><code className="text-xs text-muted">SHA-256 · {text(reference.sha256)}</code>
          </li>)}</ul>
          <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded bg-bg p-3 text-xs">{JSON.stringify(item.checks, null, 2)}</pre>
        </details>
      </li>)}
    </ul> : suggestions.length > 0 ? <ul className="grid gap-3">
      {suggestions.map(item => <li key={text(item.role)} className="grid gap-1">
        <h3 className="font-medium">{text(item.role)}</h3>
        <p className="text-sm text-muted">{text(item.finding)}</p>
        {!followUp && <p className="text-xs text-muted">Suggested follow-up</p>}
      </li>)}
    </ul> : <p className="text-sm text-muted">No specialist assignments have been recorded.</p>}
  </section>;
}

function Experiments({ evidence }: { evidence: ResearchLane["evidence"] }) {
  if (!evidence) return <Notice tone="info">Experiment results will appear after the evaluator publishes its evidence.</Notice>;
  const candidates = Array.isArray(evidence.candidate_history) ? evidence.candidate_history : [];
  const confirmation = record(evidence.confirmation);
  const parserCalls = evidence.metric === "rule_parser_calls";
  const timing = evidence.metric === "median_batch_ns";
  const developmentTiming = record(evidence.development_timing);
  const rows = candidates.flatMap(item => {
    const candidate = record(item);
    return candidate && text(candidate.name) ? [candidate] : [];
  });
  return <section className={`${panel} grid gap-4`}>
    <h2 className="text-lg font-semibold">Experiment comparison</h2>
    <p className="text-sm text-muted">{timing ? "Median batch times" : parserCalls ? "Rule parser calls" : "Catalog calls"} are comparable within each stage. Changes to output disqualify a candidate.</p>
    {evidence.baseline_equivalence === "matched"
      ? <p className="text-sm text-positive">Baseline equivalence matched on the development cases.</p>
      : <p className="text-sm text-warning">Baseline equivalence was not established.</p>}
    {(rows.length > 0 || count(evidence.baseline_calls) !== undefined) && <div className="table-scroll" tabIndex={0} role="region" aria-label="Development experiment comparison">
      <table className="w-full min-w-72 text-left text-sm">
        <caption className="pb-2 text-left font-semibold">Development</caption>
        <thead className="border-b border-line text-muted"><tr><th className="py-2">Configuration</th><th>{timing ? "Batch time (ns)" : "Calls"}</th><th>Outcome</th></tr></thead>
        <tbody className="divide-y divide-line">
          <tr><th className="py-2 font-medium" scope="row">Baseline</th><td>{(timing ? count(developmentTiming?.baseline_ns) : count(evidence.baseline_calls)) ?? "—"}</td><td>Reference</td></tr>
          {rows.map(candidate => <tr key={text(candidate.name)}>
            <th className="py-2 pr-2 font-medium" scope="row">{text(candidate.name)?.replaceAll("_", " ")}</th>
            <td>{(timing ? count(candidate.median_batch_ns) : count(candidate.calls)) ?? "—"}</td><td>{candidate.status === "eligible" ? "Eligible"
              : candidate.status === "rejected_changed_output" ? `Rejected · changed ${timing ? "order" : parserCalls ? "decisions" : "rows"}`
              : candidate.status === "no_gain" ? "Below minimum gain" : text(candidate.status)?.replaceAll("_", " ")}</td>
          </tr>)}
        </tbody>
      </table>
    </div>}
    {confirmation && <p className="text-sm"><strong>Confirmation</strong> · {timing
      ? (count(confirmation.baseline_ns) === undefined ? "Output validation failed." : `Baseline ${count(confirmation.baseline_ns)} ns, candidate ${count(confirmation.selected_ns)} ns.`)
      : `Baseline ${count(confirmation.baseline_calls)} calls, selected candidate ${count(confirmation.selected_calls)} calls.`}</p>}
  </section>;
}

function CodePanel({ scope, plan }: { scope: ProjectScope; plan: ResearchPlan }) {
  const { client } = useSession();
  const [path, setPath] = useState("");
  const source = useQuery({
    queryKey: ["research-source", scope.workspaceId, scope.projectId, plan.id, path],
    queryFn: ({ signal }) => client.getResearchSource(scope, plan.id, path, signal),
    enabled: Boolean(path),
  });
  return <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
    <section className={panel}>
      <h2 className="mb-3 text-lg font-semibold">Proposed scope</h2>
      {!plan.scope.length && <p className="text-sm text-muted">No source paths have been proposed for this plan.</p>}
      <ul className="grid gap-2">{plan.scope.map(item => <li key={item.path}>
        <button className="grid w-full gap-1 rounded-md border border-line p-2.5 text-left hover:bg-hover"
          type="button" aria-pressed={item.path === path} onClick={() => setPath(item.path)}>
          <code className="break-all text-xs text-brand">{item.path}{item.line === null ? "" : `:${item.line}`}</code>
          <span className="break-words text-sm text-muted">{item.reason}</span>
        </button>
      </li>)}</ul>
    </section>
    <section className={panel} aria-label="Source inspector">
      <h2 className="mb-3 flex items-center gap-2 text-lg font-semibold"><Code2 size={18} aria-hidden /> Source inspector</h2>
      {!path && <p className="text-sm text-muted">Select a path to inspect its pinned source.</p>}
      {path && source.isPending && <p role="status" className="text-sm text-muted">Reading the pinned source…</p>}
      {source.isError && <ProblemNotice error={source.error} />}
      {source.data && !deniedScopedRead(source.error) && <>
        <p className="mb-2 break-all text-xs text-muted">SHA-256 · {source.data.sha256}</p>
        <pre tabIndex={0} aria-label={`Source for ${path}`}
          className="max-h-[32rem] overflow-auto rounded-md border border-line bg-bg p-3 text-xs"><code>{source.data.text}</code></pre>
      </>}
    </section>
  </div>;
}

const setupBlockerCopy: Record<AutomaticSetupBlocker, string> = {
  select_development_dataset: "Choose a prepared development dataset in the research setup.",
  development_dataset_not_ready: "The selected dataset is not ready. Check its import under Project resources → Benchmarks, or choose another prepared dataset.",
  feature_receipt_unavailable: "Recursion could not read the prepared sandbox inputs. Check the dataset import status before retrying; no code was run.",
  feature_receipt_missing: "The selected dataset has no verified receipt for its sandbox inputs. Re-import it or choose another prepared version.",
  confirm_independent_scoring_rule: "Clarify how the evaluator should score the result. State the metric and what counts as better in a revised objective.",
  approved_runtime_required: "No approved runtime is available yet. Recursion can keep checking for a compatible runtime; no code will run while it waits.",
  runtime_catalog_needs_review: "The runtime catalog must be checked before Recursion can bind an environment. No code will run until that check passes.",
  approved_baseline_required: "No reference baseline is approved for these inputs. The independent evaluator must verify one before this plan can start.",
  exact_profile_compatibility_unverified: "The independent evaluator has not verified that the selected inputs, baseline and scoring rule work together. Execution cannot start until that check passes.",
};

const ceilingNumber = new Intl.NumberFormat("en-US");

function byteCeiling(bytes: number) {
  if (bytes > 0 && bytes % (1024 ** 2) === 0) return ceilingNumber.format(bytes / (1024 ** 2)) + " MiB";
  if (bytes > 0 && bytes % 1024 === 0) return ceilingNumber.format(bytes / 1024) + " KiB";
  return ceilingNumber.format(bytes) + " bytes";
}

function PlannedPythonSetup({ plan }: { plan: ResearchPlan }) {
  const reference = plan.python_reference_baseline;
  const scalar = !reference ? plan.python_scalar_reference : null;
  const limits = plan.python_execution_resources;
  const generated = !reference && !scalar ? plan.python_generated_reference : null;
  if (!reference && !scalar && !generated && !limits) return null;
  return <section className="grid gap-2 text-sm" aria-label="Proposed Python setup">
    {reference && <p>
      <strong>Selected reference workspace:</strong> SHA-256 <code>{reference.artifact_sha256.slice(0, 12)}</code>.
      {" "}This source is not an evaluation approval.
    </p>}
    {generated && <div className="break-words">
      <p><strong>Proposed reference:</strong>{" "}
        {generated.method.replace(/-v\d+$/, "").replaceAll("-", " ")}
        {generated.period != null && " (lag " + generated.period + ")"}
        {" · "}{generated.metric.replace(/_at_k$/, "").toUpperCase()}{generated.k != null && "@" + generated.k}</p>
      <p className="text-muted">Manifest SHA-256 <code>{generated.manifest_sha256.slice(0, 12)}</code>.
        {" "}This proposal is not a score or execution approval.</p>
    </div>}
    {scalar && <div>
      <p><strong>Proposed reference:</strong>{" "}
        {scalar.method === "constant-training-median-v1" ? "Training-set median" : "Training-set mean"} ({scalar.metric.toUpperCase()})</p>
      <p className="text-muted">Verified inputs: {ceilingNumber.format(scalar.training_count)} training rows,{" "}
        {ceilingNumber.format(scalar.development_count)} development {scalar.development_count === 1 ? "case" : "cases"}.
        {" "}Manifest SHA-256 <code>{scalar.manifest_sha256.slice(0, 12)}</code>.
        {" "}This proposal is not a score or execution approval.</p>
    </div>}
    {limits && <>
      <h2 className="font-semibold">Proposed sandbox limits</h2>
      <p className="text-muted">These are requested ceilings, not measured usage or authorization to run.</p>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-1 sm:grid-cols-3">
        {([
          ["Virtual CPUs", ceilingNumber.format(limits.vcpus)],
          ["Guest memory", byteCeiling(limits.memory_bytes)],
          ["Writable storage", byteCeiling(limits.overlay_bytes)],
          ["Guest time limit", limits.wall_seconds + " s"],
          ["Dataset input", byteCeiling(limits.max_dataset_bytes)],
          ["Prediction output", byteCeiling(limits.max_prediction_bytes)],
        ] as const).map(([label, value]) => <div key={label}><dt className="text-muted">{label}</dt><dd>{value}</dd></div>)}
      </dl>
      <details>
        <summary className="cursor-pointer font-medium">More sandbox and evaluation limits</summary>
        <dl className="grid grid-cols-2 gap-x-4 gap-y-1 pt-2 sm:grid-cols-3">
          {([
            ["Command time", limits.command_seconds + " s"],
            ["CPU time", limits.cpu_seconds + " s"],
            ["Process address space", byteCeiling(limits.address_space_bytes)],
            ["Open files", ceilingNumber.format(limits.open_files)],
            ["Processes", ceilingNumber.format(limits.processes)],
            ["File size", byteCeiling(limits.max_file_bytes)],
            ["Retained artifact output", byteCeiling(limits.max_artifact_bytes)],
            ["Retained artifacts", ceilingNumber.format(limits.max_artifacts)],
            ["Artifact retention", ceilingNumber.format(limits.artifact_retention_seconds) + " s"],
            ["Console logs", byteCeiling(limits.max_log_bytes)],
            ["Evaluation samples", ceilingNumber.format(limits.max_evaluation_samples)],
            ["Candidates per sample", ceilingNumber.format(limits.max_candidates_per_sample)],
            ["Evaluator input", byteCeiling(limits.max_evaluation_bytes)],
          ] as const).map(([label, value]) => <div key={label}><dt className="text-muted">{label}</dt><dd>{value}</dd></div>)}
        </dl>
      </details>
    </>}
  </section>;
}

const defaultModelBudget: ObjectiveModelBudget = { max_spend_micros: 0, max_tokens: 24_000, max_calls: null, max_iterations: 1 };

function usd(micros: number) {
  return `$${(micros / 1_000_000).toFixed(6).replace(/0{1,4}$/, "")}`;
}

export function ResearchWorkspace({ scope, plan, fixtureTitle, canApprove, canControl, archived = false, backgroundIntake = false, modelReadiness, objectiveWorkerReady, objectiveModelReady, modelRequiresBudget, canAuthorizeBudget, publicReferencesEnabled, pythonPublicReferenceConsentAvailable, localPythonAggregateTokenCapOptional, localPythonAggregateCallCapOptional, localInvestigationAggregateCapsOptional, referenceStorageEnabled, localObjectiveModels, pythonExperimentAvailable, restrictedExperimentAvailable, automaticPythonModelAvailable, automaticPythonMeteredModelAvailable }: {
  scope: ProjectScope; plan: ResearchPlan; fixtureTitle?: string; canApprove: boolean; canControl?: boolean; archived?: boolean; backgroundIntake?: boolean;
  modelReadiness?: string;
  objectiveWorkerReady?: boolean;
  objectiveModelReady?: boolean;
  modelRequiresBudget?: boolean;
  canAuthorizeBudget?: boolean;
  publicReferencesEnabled?: boolean;
  localPythonAggregateTokenCapOptional?: boolean;
  localPythonAggregateCallCapOptional?: boolean;
  localInvestigationAggregateCapsOptional?: boolean;
  pythonPublicReferenceConsentAvailable?: boolean;
  referenceStorageEnabled?: boolean;
  localObjectiveModels?: boolean;
  restrictedExperimentAvailable?: boolean;
  pythonExperimentAvailable?: boolean;
  automaticPythonModelAvailable?: boolean;
  automaticPythonMeteredModelAvailable?: boolean;
}) {
  const { client } = useSession();
  const cache = useQueryClient();
  const revisionAction = useIdempotentAction();
  const revisionAttachment = useRepositoryAttachment(scope, backgroundIntake);
  const key = ["research-run", scope.workspaceId, scope.projectId, plan.id] as const;
  const [view, setView] = useState(currentView);
  const readRecord = () => new URLSearchParams(window.location.search).get("record") ?? undefined;
  const [recordId, setRecordId] = useState(readRecord);
  const [searchOpen, setSearchOpen] = useState(false);
  const searchInput = useRef<HTMLInputElement>(null);
  const [planOpen, setPlanOpen] = useState(false);
  const [selectedApproaches, setSelectedApproaches] = useState<string[]>([]);
  const [searchTerm, setSearchTerm] = useState("");
  const [inspecting, setInspecting] = useState(false);
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [confirmRegisteredCancel, setConfirmRegisteredCancel] = useState<string>();
  const [revisionDraft, setRevisionDraft] = useState<string | null>(null);
  const [revisionDataset, setRevisionDataset] = useState("");
  const [revisionBaseline, setRevisionBaseline] = useState("");
  const [guidanceConstraint, setGuidanceConstraint] = useState("");
  const [guidanceReference, setGuidanceReference] = useState("");
  const [guidanceWorkspace, setGuidanceWorkspace] = useState(false);
  const [allowModel, setAllowModel] = useState(false);
  const [automaticExecution, setAutomaticExecution] = useState(false);
  const pythonEvaluation = plan.python_evaluation_draft === true;
  const experimentScope = plan.experimental_execution_scope;
  const blockedExperimentScope = experimentScope?.mode === "unsupported";
  const needsExperimentConsent = experimentScope?.mode === "reviewed_python" || experimentScope?.mode === "registered_development";
  const boundedLocalBudget = pythonEvaluation || Boolean(plan.restricted_contract) ||
    (localObjectiveModels === true && automaticExecution);
  const requiresCallCap = boundedLocalBudget;
  const minimumCalls = pythonEvaluation ? 4 : 2;
  const maximumTokens = boundedLocalBudget ? 24_000 : 250_000;
  const maximumIterations = boundedLocalBudget ? 1 : 3;
  const [researchBudget, setResearchBudget] = useState(defaultModelBudget);
  const [experimentLimits, setExperimentLimits] = useState<Partial<ObjectiveModelBudget>>({});
  const modelBudget = boundedLocalBudget ? {
    ...researchBudget,
    max_calls: Math.min(researchBudget.max_calls ?? 6, 6),
    max_tokens: Math.min(researchBudget.max_tokens, maximumTokens),
    max_iterations: Math.min(researchBudget.max_iterations, maximumIterations),
    ...experimentLimits,
  } : researchBudget;
  function updateLimits(changes: Partial<ObjectiveModelBudget>) {
    if (boundedLocalBudget) setExperimentLimits(previous => ({ ...previous, ...changes }));
    else setResearchBudget(previous => ({ ...previous, ...changes }));
  }
  const [spend, setSpend] = useState("");
  const [allowPublic, setAllowPublic] = useState(false);
  const [saveForPlan, setSaveForPlan] = useState<string | null>(null);
  const spendParts = /^(\d{1,2})(?:\.(\d{1,2}))?$/.exec(spend.trim());
  const spendMicros = spendParts ? Number(spendParts[1]) * 1_000_000 + Number((spendParts[2] ?? "").padEnd(2, "0")) * 10_000 : 0;
  const meteredConsent = automaticPythonModelAvailable !== true && automaticPythonMeteredModelAvailable === true;
  const noAggregateTokenCap = pythonEvaluation && meteredConsent &&
    localPythonAggregateTokenCapOptional === true && !plan.fixture_sha256 && !plan.restricted_contract;
  const noAggregateCallCap = pythonEvaluation && meteredConsent &&
    localPythonAggregateCallCapOptional === true && !plan.fixture_sha256 && !plan.restricted_contract;
  const automaticConsentAvailable = automaticPythonModelAvailable === true || meteredConsent;
  const canPreparePython = (canControl ?? canApprove) && canAuthorizeBudget;
  const reviewKey = ["python-plan-review", scope.workspaceId, scope.projectId, plan.id] as const;
  const pythonReview = useQuery({
    queryKey: reviewKey,
    queryFn: ({ signal }) => client.getPythonPlanReview(scope, plan.id, signal),
    enabled: pythonEvaluation && !archived && !plan.superseded_by_id,
    refetchInterval: query => deniedScopedRead(query.state.error) || query.state.data?.dataset_setup?.successor_plan_id ? false :
      query.state.data?.status === "pending" ||
      query.state.data?.automatic_start === "authorized" ? 5000 : false,
  });
  const [pythonPublicConsent, setPythonPublicConsent] = useState("");
  const pythonPublicKey = JSON.stringify([scope.workspaceId, scope.projectId, plan.id, plan.revision, plan.plan_sha256]);
  const [, renderApprovalState] = useState(0);
  const approvalState = approvalAttempts.get(pythonPublicKey);
  async function submitApproval(send: () => Promise<unknown>) {
    if (approvalAttempts.has(pythonPublicKey)) return;
    approvalAttempts.set(pythonPublicKey, "pending");
    renderApprovalState(value => value + 1);
    try {
      await send();
      approvalAttempts.delete(pythonPublicKey);
    } catch (error) {
      if (!(error instanceof ApiError) || error.status < 400 || error.status >= 500 || error.status === 408) {
        approvalAttempts.set(pythonPublicKey, "uncertain");
        void cache.invalidateQueries({ queryKey: reviewKey, exact: true });
        void cache.invalidateQueries({ queryKey: key, exact: true });
      } else {
        approvalAttempts.delete(pythonPublicKey);
      }
    } finally {
      renderApprovalState(value => value + 1);
    }
  }
  const canReadPythonReferences = canApprove && !pythonReview.isError && pythonPublicReferenceConsentAvailable === true && publicReferencesEnabled === true && !plan.restricted_contract &&
    !plan.fixture_sha256 && !archived && !plan.superseded_by_id;
  useEffect(() => { setPythonPublicConsent(""); }, [pythonPublicKey, canReadPythonReferences]);
  const [localInvestigationConsent, setLocalInvestigationConsent] = useState("");
  const canOptOutInvestigation = localInvestigationAggregateCapsOptional === true && localObjectiveModels === true &&
    canApprove && canAuthorizeBudget && !archived && !plan.superseded_by_id && !plan.snapshot_id &&
    plan.experimental_execution_scope?.mode === "investigation_only" &&
    !pythonEvaluation && !plan.fixture_sha256 && !plan.restricted_contract && !plan.generate_workspace && !plan.experiment_required;
  useEffect(() => { setLocalInvestigationConsent(""); }, [pythonPublicKey, canOptOutInvestigation, allowModel]);
  const uncappedInvestigation = canOptOutInvestigation && localInvestigationConsent === pythonPublicKey && allowModel;
  const readPythonReferences = canReadPythonReferences && pythonPublicConsent === pythonPublicKey;
  const requestReview = useMutation({
    mutationFn: (start: boolean) => {
      if (!start) return client.requestPythonPlanReview(scope, plan);
      const budget = {
        ...modelBudget,
        ...(noAggregateTokenCap ? { disable_aggregate_token_cap: true } : {}),
        ...(noAggregateCallCap ? { disable_aggregate_call_cap: true } : {}),
      };
      if (readPythonReferences) return client.requestPythonPlanReview(scope, plan, budget, meteredConsent || undefined, true);
      return meteredConsent ? client.requestPythonPlanReview(scope, plan, budget, true)
        : client.requestPythonPlanReview(scope, plan, modelBudget);
    },
    onSuccess: result => cache.setQueryData(reviewKey, result),
  });
  const revokeAutomaticStart = useMutation({
    mutationFn: () => client.revokePythonPlanAuthorization(scope, plan),
    onSuccess: result => cache.setQueryData(reviewKey, result),
  });
  const routeApproved = pythonReview.data?.status === "approved";
  useEffect(() => {
    if (routeApproved) {
      void cache.invalidateQueries({ queryKey: ["research-capabilities", scope.workspaceId, scope.projectId] });
    }
  }, [routeApproved, cache, scope.workspaceId, scope.projectId]);
  const automaticStart = pythonReview.data?.automatic_start;
  const setupBlocker = pythonReview.data?.automatic_setup_blocker;
  const setupChecks = pendingSetupChecks(pythonReview.data);
  const savedSetup = pythonReview.data?.status === "pending" && !pythonReview.isError ? pythonReview.data.dataset_setup : null;
  const importer = useDevelopmentInputAvailability(scope, !savedSetup && setupBlocker === "select_development_dataset");
  const managedDatasetSetup = setupChecks.some(item => item.key === "dataset_source");
  // Managed preparation is a separate, owner-only request, not execution approval.
  // Keep the legacy automatic path's existing capability gate.
  const canCheckDatasetSource = managedDatasetSetup ? canPreparePython && pythonReview.data?.status === "pending" : canApprove;
  const publicSource = useDevelopmentInputAvailability(scope,
    !savedSetup && canCheckDatasetSource && !archived && !plan.superseded_by_id && setupBlocker === "select_development_dataset" &&
    importer.data === true && !importer.isError, plan.id);
  const setupExplanation = setupBlocker && Object.hasOwn(setupBlockerCopy, setupBlocker)
    ? setupBlockerCopy[setupBlocker] : undefined;
  const acquiringDataset = !savedSetup && !pythonReview.isError && canPreparePython && !archived && !plan.superseded_by_id &&
    (!automaticStart || automaticStart === "authorized") && setupBlocker === "select_development_dataset" && importer.data === true &&
    publicSource.data === true && !publicSource.isError && !importer.isError;
  const datasetGuidance = setupBlocker === "select_development_dataset" && importer.data !== undefined
    ? importer.data ? "Upload a development bundle under Project resources → Benchmarks."
      : "Dataset upload requires a ready importer for this project."
    : undefined;
  const blockedCheck = setupChecks.find(check => check.state === "blocked");
  const setupDetail = acquiringDataset && managedDatasetSetup
    ? "Select Prepare dataset and request review in Independent plan review."
    : acquiringDataset ? "Check dataset preparation in Independent plan review."
    : [blockedCheck?.detail || setupExplanation, datasetGuidance].filter(Boolean).join(" ");
  const reviewBlocks = Boolean(automaticStart || ((plan.python_plan_review_required || pythonReview.data) && !routeApproved))
    || pythonReview.isError || pythonReview.isPending;
  const pythonReady = pythonExperimentAvailable === true && canAuthorizeBudget === true && localObjectiveModels === true && !reviewBlocks;
  const canUseModel = objectiveModelReady && (!modelRequiresBudget || canAuthorizeBudget) && (!pythonEvaluation || pythonReady);
  const validCalls = modelBudget.max_calls === null ? !requiresCallCap :
    Number.isSafeInteger(modelBudget.max_calls) && modelBudget.max_calls >= minimumCalls &&
    (!requiresCallCap || modelBudget.max_calls <= 6);
  const validBudget = validCalls && Number.isInteger(modelBudget.max_tokens) && modelBudget.max_tokens >= 512 && modelBudget.max_tokens <= maximumTokens &&
    Number.isInteger(modelBudget.max_iterations) && modelBudget.max_iterations >= 0 && modelBudget.max_iterations <= maximumIterations &&
    (!modelRequiresBudget || spendMicros > 0 && spendMicros <= 10_000_000);
  const staticReview = plan.domain === "repository" && Boolean(plan.snapshot_id) && !plan.fixture_sha256;
  const objectiveReview = plan.state === "plan_ready";
  const canRunPlan = Boolean(plan.fixture_sha256) || staticReview || objectiveReview;
  const executionConfigured = pythonEvaluation ? pythonReady : restrictedExperimentAvailable === true;
  const canOptIntoExecution = executionConfigured && objectiveReview && !staticReview && !plan.fixture_sha256
    && !archived && plan.generate_workspace && allowModel && canUseModel && (!experimentScope || needsExperimentConsent);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    // The exact iteration link takes precedence over automatic page-heading focus.
    const focused = document.activeElement;
    if (focused?.matches("[data-experiment-iteration]") && window.location.hash === "#" + focused.id) return;
    heading.current?.focus({ preventScroll: true });
  }, [plan.id]);
  useEffect(() => {
    const sync = () => { setView(currentView()); setRecordId(readRecord()); setInspecting(false); };
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, []);
  useEffect(() => {
    const openSearch = (event: KeyboardEvent) => {
      if (!event.defaultPrevented && !event.isComposing && !event.repeat && !event.altKey &&
          (event.ctrlKey || event.metaKey) && !event.shiftKey && event.key.toLowerCase() === "k" &&
          !document.activeElement?.closest("dialog[open]")) {
        event.preventDefault();
        setSearchOpen(true);
      }
    };
    window.addEventListener("keydown", openSearch);
    return () => window.removeEventListener("keydown", openSearch);
  }, []);
  const run = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => client.getResearchRun(scope, plan.id, signal),
    enabled: canRunPlan,
    refetchInterval: query => {
      if (deniedScopedRead(query.state.error)) return false;
      const result = query.state.data;
      if (!result && (automaticStart === "authorized" || automaticStart === "started")) return 2000;
      if (result?.registered_experiment_cleanup_pending === true) return 2000;
      const executionStatus = result?.restricted_execution?.status;
      if (result?.workspace_checks?.some(check => active.includes(check.status))) return 2000;
      if (executionStatus === "queued" || executionStatus === "running" || executionStatus === "scoring") return 2000;
      if (result && (awaitingAutomaticExperiment(plan, result) || awaitingRegisteredRevision(result))) return 2000;
      return result && [result.investigation, result.experiment, result.confirmation, result.specialist_followup, result.adaptive_followup]
        .some(lane => lane && active.includes(lane.status)) ? 2000 : false;
    },
  });
  const approve = useMutation({
    mutationKey: [...key, "approve"],
    retry: false,
    mutationFn: () => {
      if (pythonEvaluation) {
        if (!canOptIntoExecution || !automaticExecution || !validBudget || run.data !== null)
          throw new Error("Python experimentation requires explicit approval and a bounded model budget.");
        return client.approveResearchPlan(scope, plan, "local_development", modelBudget, false, true);
      }
      if (!allowModel) return client.approveResearchPlan(scope, plan);
      const readPublic = publicReferencesEnabled === true && allowPublic && !boundedLocalBudget;
      if (uncappedInvestigation) return client.approveResearchPlan(scope, plan, "local_development",
        { ...modelBudget, max_calls: 6, max_tokens: 24000, disable_aggregate_token_cap: true, disable_aggregate_call_cap: true }, readPublic, false,
        Boolean(readPublic && referenceStorageEnabled && saveForPlan === plan.id), true);
      if (readPublic && referenceStorageEnabled && saveForPlan === plan.id) {
        const mode = localObjectiveModels ? "local_development" : modelRequiresBudget ? "approved_budget" : "verified_free";
        const budget = modelRequiresBudget && !localObjectiveModels
          ? { ...modelBudget, max_spend_micros: spendMicros } : modelBudget;
        return client.approveResearchPlan(scope, plan, mode, budget, true, canOptIntoExecution && automaticExecution, true);
      }
      if (canOptIntoExecution && automaticExecution && run.data === null) {
        const mode = localObjectiveModels ? "local_development" : modelRequiresBudget ? "approved_budget" : "verified_free";
        const budget = modelRequiresBudget && !localObjectiveModels
          ? { ...modelBudget, max_spend_micros: spendMicros } : modelBudget;
        return client.approveResearchPlan(scope, plan, mode, budget, readPublic, true);
      }
      if (localObjectiveModels) return client.approveResearchPlan(scope, plan, "local_development", modelBudget, readPublic);
      if (readPublic) return client.approveResearchPlan(scope, plan, modelRequiresBudget ? "approved_budget" : "verified_free",
        { ...modelBudget, max_spend_micros: modelRequiresBudget ? spendMicros : 0 }, true);
      if (modelRequiresBudget) return client.approveResearchPlan(scope, plan, "approved_budget",
        { ...modelBudget, max_spend_micros: spendMicros });
      return modelBudget === defaultModelBudget ? client.approveResearchPlan(scope, plan, "verified_free")
        : client.approveResearchPlan(scope, plan, "verified_free", modelBudget);
    },
    onSuccess: result => cache.setQueryData(key, result),
    onError: async error => {
      if (error instanceof ApiError && error.code === "MODEL_EXECUTION_CHANGED") {
        // Another tab or a previous request may already have started this revision.
        await cache.invalidateQueries({ queryKey: key, exact: true });
      }
    },
  });
  const approvalConflict = approve.error instanceof ApiError && approve.error.code === "MODEL_EXECUTION_CHANGED";
  const planQueries = ["research-plan", scope.workspaceId, scope.projectId];
  const revise = useMutation({
    mutationFn: ({ objective, snapshotId, adoptSpecialistScope = false, guidance }: {
      objective: string; snapshotId?: string; adoptSpecialistScope?: boolean;
      guidance?: { constraints?: string[]; external_references?: string[]; generate_workspace?: boolean;
        dataset_version_id?: string; reference_baseline_artifact_id?: string };
    }) => revisionAction.run(
      `revise:${scope.workspaceId}:${scope.projectId}:${plan.id}:${plan.plan_sha256}:${JSON.stringify([objective, snapshotId, adoptSpecialistScope, guidance])}`,
      key => guidance ? client.reviseResearchPlan(scope, plan, objective, key, snapshotId, adoptSpecialistScope, guidance)
        : client.reviseResearchPlan(scope, plan, objective, key, snapshotId, adoptSpecialistScope),
    ),
    onSuccess: result => {
      setRevisionDraft(null);
      void cache.invalidateQueries({ queryKey: planQueries });
      void cache.invalidateQueries({ queryKey: researchHistoryKey(scope) });
      navigate(researchPath(scope, result.id));
    },
    onError: () => { void cache.invalidateQueries({ queryKey: [...planQueries, plan.id] }); },
  });
  const command = useMutation({
    mutationFn: ({ action, revision }: { action: ResearchRunAction; revision: number }) =>
      client.commandResearchRun(scope, plan.id, action, revision),
    onSuccess: async result => {
      await cache.cancelQueries({ queryKey: key, exact: true });
      cache.setQueryData(key, result);
      if (result.control_state === "cancelled") heading.current?.focus();
    },
    onError: () => { void cache.invalidateQueries({ queryKey: key, exact: true }); },
  });
  const cancelRegistered = useMutation({
    mutationFn: (pins: { control_revision: number; plan_sha256: string; comparison_id: string }) =>
      client.cancelRegisteredExperiment(scope, plan.id, pins),
    onSettled: () => cache.invalidateQueries({ queryKey: key, exact: true }),
  });
  const startExecution = useMutation({
    mutationFn: (workspaceSha: string) => client.startResearchExecution(scope, plan.id, workspaceSha),
    onSuccess: async result => {
      await cache.cancelQueries({ queryKey: key, exact: true });
      cache.setQueryData(key, result);
    },
    onSettled: () => { void cache.invalidateQueries({ queryKey: key, exact: true }); },
  });
  const currentRun = run.data;
  const canBindInputs = canApprove && canControl && !archived && !plan.superseded_by_id &&
    !plan.fixture_sha256 && !plan.linked_campaign_id && !plan.objective_review_pending &&
    run.data === null && !run.isError && pythonEvaluation && Boolean(plan.objective_understanding);
  const revisionDatasets = useDatasets(scope, canBindInputs && revisionDraft !== null);
  const eligibleDatasets = revisionDatasets.isError ? [] : (revisionDatasets.data?.items ?? [])
    .filter(row => row.latest.corpus_version_id === null);
  const datasetForBinding = revisionDataset && eligibleDatasets.find(row => row.latest.id === revisionDataset);
  const revisionArtifacts = useArtifacts(scope, canBindInputs && revisionDraft !== null && Boolean(datasetForBinding));
  const eligibleBaselines = revisionArtifacts.isError ? [] : (revisionArtifacts.data?.items ?? []).filter(row =>
    row.workspace_id === scope.workspaceId && row.project_id === scope.projectId &&
    row.reference_baseline_source_eligible === true);
  const recordedExecution = currentRun?.restricted_execution;
  const sourceOnlyReview = experimentScope?.mode === "investigation_only" &&
    experimentScope.requirement === "not_requested" && plan.generate_workspace === true &&
    !plan.experiment_required && !pythonEvaluation && !plan.restricted_contract && !plan.decision_benchmark &&
    recordedExecution?.status === "blocked" && recordedExecution.reason_code === "evaluator_binding_missing" &&
    !recordedExecution.comparison_id && !currentRun?.experiment_history?.iterations.length &&
    !currentRun?.sandbox_attempts?.length && !currentRun?.registered_experiment_pending;
  const execution = sourceOnlyReview ? undefined : recordedExecution;
  const recordedIterations = currentRun?.experiment_history?.iterations.length ?? 0;
  const scoredVersions = independentlyScoredVersions(currentRun);
  const executionSha = execution?.workspace_version_sha256;
  const registeredCancelPins = currentRun?.can_cancel_registered_experiment === true && !run.isError && canApprove &&
    !archived && !plan.superseded_by_id && currentRun.plan_id === plan.id && currentRun.plan_sha256 === plan.plan_sha256 &&
    currentRun.control_state !== "cancelled" && /^[a-f0-9]{64}$/.test(plan.plan_sha256) &&
    Number.isSafeInteger(currentRun.control_revision) && currentRun.control_revision >= 0 &&
    execution?.comparison_id && (execution.status === "queued" || execution.status === "running" || execution.status === "scoring")
    ? { comparison_id: execution.comparison_id, plan_sha256: plan.plan_sha256, control_revision: currentRun.control_revision } : undefined;
  const registeredCancelKey = registeredCancelPins ? JSON.stringify([scope, plan.id, registeredCancelPins]) : undefined;
  const registeredCleanupPending = currentRun?.registered_experiment_cleanup_pending === true;
  const executionCancelled = execution?.status === "cancelled";
  const executionResult = execution?.result;
  const independentlyMeasured = hasIndependentExperimentResult(execution);
  const hasMeasuredHistory = independentlyMeasured || (currentRun?.experiment_history?.iterations ?? []).some(iteration =>
    /^[a-f0-9]{64}$/.test(iteration.candidate_version_sha256) && iteration.status === "completed" &&
    hasIndependentExperimentResult({ status: iteration.status, result: iteration.result, numeric_result: iteration.numeric_result }));
  const proposedPythonEvaluation = pythonEvaluation && currentRun ? pythonEvaluationProposal(currentRun) : undefined;
  const awaitingAdmission = Boolean(currentRun && awaitingAutomaticExperiment(plan, currentRun));
  const revisionPending = Boolean(currentRun && awaitingRegisteredRevision(currentRun));
  const decisionMeasured = execution && hasIndependentExperimentResult({ ...execution, numeric_result: undefined });
  const numericMeasured = execution && hasIndependentExperimentResult({ ...execution, result: undefined });
  const numericResult = execution?.numeric_result;
  const matchingNumericHistory = objectiveReview && numericMeasured && numericResult &&
    (currentRun?.experiment_history?.iterations ?? []).some(iteration =>
      iteration.status === "completed" && iteration.candidate_version_sha256 === executionSha && /^[a-f0-9]{64}$/.test(iteration.candidate_version_sha256) &&
      hasIndependentExperimentResult({ status: iteration.status, numeric_result: iteration.numeric_result }) &&
      iteration.numeric_result?.baseline_receipt_sha256 === numericResult.baseline_receipt_sha256 &&
      iteration.numeric_result?.candidate_receipt_sha256 === numericResult.candidate_receipt_sha256);
  const mayStartExecution = !pythonEvaluation && !plan.restricted_contract && execution?.status === "eligible" && executionSha &&
    /^[a-f0-9]{64}$/.test(executionSha) && !archived && !plan.superseded_by_id &&
    currentRun?.control_state === "running" && (canControl ?? canApprove);
  const lanes = [currentRun?.investigation, currentRun?.experiment, currentRun?.confirmation,
    currentRun?.specialist_followup, currentRun?.adaptive_followup];
  const hasActiveLane = lanes.some(lane => lane && active.includes(lane.status));
  const canControlActiveRun = Boolean(currentRun && hasActiveLane && currentRun.control_state !== "cancelled" &&
    (canControl ?? canApprove) && !archived);
  const issueCommand = (action: ResearchRunAction) => {
    if (currentRun && canControlActiveRun && !command.isPending && !run.isError) command.mutate({ action, revision: currentRun.control_revision });
  };
  const development = currentRun?.experiment.evidence;
  const study = currentRun?.investigation.evidence?.review_kind === "live_objective_study"
    ? currentRun.investigation.evidence : null;
  const selection = record(study?.experiment_selection);
  const saving = study?.save_public_references === true && records(study.collected_public_sources).length > 0;
  const library = useQuery({
    queryKey: ["research-references", scope.workspaceId, scope.projectId, plan.id],
    enabled: saving,
    queryFn: () => client.researchReferences(scope, plan.id),
    refetchInterval: query => {
      const status = query.state.data?.status;
      if (status === "pending" && query.state.dataUpdateCount < 10) return 3000;
      return status && ["running", "queued", "reconciling"].includes(status) ? 5000 : false;
    },
  });
  const retryReferences = useMutation({
    mutationFn: () => client.researchReferences(scope, plan.id, true),
    onSuccess: () => { void library.refetch(); },
  });
  const modelPlan = record(study?.proposal);
  const adapted = currentRun?.adaptive_followup?.evidence;
  const confirmed = currentRun?.confirmation?.evidence;
  const evidence = development && !staticReview ? (currentRun?.confirmation_required
    ? { ...development, ...adapted, confirmation: undefined, patch: undefined, ...confirmed }
    : development) : null;
  const specialist = record(evidence?.specialist);
  const supervisor = record(evidence?.adaptive_decision);
  const assessed = currentRun?.confirmation_required ? confirmed : evidence;
  const confirmation = record(assessed?.confirmation);
  const patch = record(assessed?.patch);
  const verifiedPatch = currentRun?.control_state !== "cancelled" &&
    patch?.status === "verified_fixture_patch" && confirmation?.accepted === true;
  const downloadPatch = useMutation({
    mutationFn: async () => saveVerifiedDownload(await client.downloadResearchPatch(scope, plan.id), "repository.patch"),
  });
  const downloadComputation = useMutation({
    mutationFn: async () => saveVerifiedDownload(await client.downloadComputationReport(scope, plan.id), "controlled-computation.json"),
  });
  const downloadObjective = useMutation({
    mutationFn: async () => saveVerifiedDownload(await client.downloadObjectiveReport(scope, plan.id), "objective-research.json"),
  });
  const publishReference = useMutation({
    mutationFn: (version: string) => revisionAction.run(
      ["reference-workspace", scope.workspaceId, scope.projectId, plan.id, version].join(":"),
      key => client.publishReferenceWorkspace(scope, plan.id, version, key)),
    onSuccess: () => { void cache.invalidateQueries({ queryKey: ["artifacts"] }); },
  });
  const downloadSandboxArtifact = useMutation({
    mutationFn: async (attemptId: string) => saveVerifiedDownload(
      await client.downloadSandboxArtifact(scope, plan.id, attemptId), "sandbox-fixture.bin"),
  });
  if (deniedScopedRead(run.error) || deniedScopedRead(pythonReview.error)) {
    return <section aria-label="Research run unavailable" className="grid gap-3">
      <h1 className="studio-title">Research run unavailable</h1>
      <ProblemNotice error={deniedScopedRead(run.error) ? run.error : pythonReview.error} />
    </section>;
  }

  const computation = plan.domain === "controlled_computation";
  const hasComputationReport = computation && currentRun?.control_state !== "cancelled" &&
    (Boolean(currentRun?.stop_reason && !hasActiveLane) ||
      ["confirmed_improvement", "keep_baseline", "baseline_mismatch", "no_qualifying_candidate"].includes(text(evidence?.status) ?? ""));
  const stopMessage = currentRun?.stop_reason === "stage_limit" ? "The work stage limit was reached. No further stages were queued."
    : currentRun?.stop_reason === "wall_time_limit" ? "The research deadline was reached. Unfinished work cannot publish results." : null;
  const project = `/w/${encodeURIComponent(scope.workspaceId)}/p/${encodeURIComponent(scope.projectId)}`;
  const complete = lanes.filter(lane => lane?.status === "succeeded").length;
  const expected = lanes.filter(Boolean).length;
  const canRevise = canControl && !archived && !hasActiveLane && !plan.fixture_sha256 && !plan.linked_campaign_id && !plan.superseded_by_id &&
    (!staticReview || run.data === null || (currentRun?.mode === "static_review" && !hasActiveLane));
  const canDraftGuidance = objectiveReview && canControl && !archived && hasActiveLane &&
    !plan.fixture_sha256 && !plan.linked_campaign_id && !plan.superseded_by_id;
  const discoveredTests = records(currentRun?.specialist_followup?.evidence?.specialists).some(item =>
    item.kind === "test_coverage" && records(record(item.checks)?.import_traces).length > 0);
  const revisedObjective = revisionDraft?.trim();
  const revisedSnapshot = revisionAttachment.snapshot?.id;
  const guidance = guidanceConstraint.trim() || guidanceReference.trim() || guidanceWorkspace ? {
    constraints: guidanceConstraint.trim() ? [guidanceConstraint.trim()] : undefined,
    external_references: guidanceReference.trim() ? [guidanceReference.trim()] : undefined,
    generate_workspace: guidanceWorkspace || undefined,
  } : undefined;
  const refreshSavedSetup = plan.can_refresh_experiment_setup === true && run.data === null &&
    !run.isError && !plan.superseded_by_id && !guidance && !revisionAttachment.archive &&
    !revisedSnapshot && revisedObjective === plan.objective;
  const bindingOnly = canBindInputs && revisedObjective === plan.objective && !guidance &&
    !revisionAttachment.archive && !revisedSnapshot;
  const hasBindingSelection = Boolean(revisionDataset);
  const validBinding = bindingOnly && datasetForBinding &&
    (!revisionBaseline || eligibleBaselines.some(row => row.id === revisionBaseline)) &&
    (revisionDataset !== plan.development_dataset?.version_id ||
      Boolean(revisionBaseline && revisionBaseline !== plan.python_reference_baseline?.artifact_id));
  const canSaveRevision = canRevise && revisedObjective && !revise.isPending &&
    (hasBindingSelection ? validBinding : ((!revisionAttachment.archive || revisedSnapshot) &&
      (refreshSavedSetup || guidance || revisedObjective !== plan.objective || (revisedSnapshot && revisedSnapshot !== plan.snapshot_id))));
  const limits = records(study?.model_limits);
  const canContinueResearch = canRevise && currentRun?.control_state !== "cancelled";
  const missingCandidateAtLimit = execution?.reason_code === "object_candidate_missing" && !executionSha &&
    limits.some(limit => limit.reason === "model_budget_reached");
  const usage = currentRun?.model_steps ?? [];
  const approved = currentRun?.model_budget;
  const usedTokens = usage.reduce((total, step) => total + (step.tokens ?? 0), 0);
  const nearTokenLimit = approved && approved.disable_aggregate_token_cap !== true && usedTokens >= approved.max_tokens * 0.8;
  const nearCallLimit = approved?.disable_aggregate_call_cap !== true && approved?.max_calls != null && usage.length >= approved.max_calls - 1;
  const beginGuidance = (constraint = "") => {
    revise.reset();
    revisionAttachment.select();
    setGuidanceConstraint(constraint);
    setGuidanceReference("");
    setGuidanceWorkspace(false);
    setRevisionDataset("");
    setRevisionBaseline("");
    setRevisionDraft(plan.objective);
  };

  const domainLabel = plan.fixture_sha256 ? fixtureTitle ?? "Bundled repository" : plan.domain === "rag_retrieval" ? "Retrieval" : "Research";
  const planPath = researchPath(scope, plan.id);
  const methodologyRationale = plan.inferred_python_draft && plan.objective_understanding &&
    plan.methodology_rationale?.startsWith("No method has been selected.")
    ? "The saved interpretation proposes an independently evaluated Python experiment. Runtime and evaluation inputs still require verification; this proposal does not authorize execution."
    : plan.methodology_rationale;
  const outcome = objectiveOutcome(plan, currentRun);
  const requiresExecution = Boolean(needsExperimentConsent || experimentScope?.requirement === "required" || pythonEvaluation || execution ||
    currentRun?.sandbox_attempts?.length ||
    currentRun?.experiment_history || plan.restricted_contract || plan.generate_workspace || plan.decision_benchmark ||
    records(study?.experimental_workspaces).length || records(study?.citation_audit).some(item => item.experiment_executed === true));
  const researchOnly = plan.domain === "exploratory_research" && !requiresExecution;
  const studyReport = Boolean(study && currentRun?.investigation.status === "succeeded" && currentRun.control_state !== "cancelled");
  const audits = records(study?.citation_audit);
  const citedClaims = audits.flatMap(item => records(item.claims));
  const sources = objectiveSources(study);
  const sourceTitles = new Map(sources.map(source => [source.id, sourceReference(source).title]));
  const showCitations = !researchOnly || sources.length > 0 || citedClaims.length > 0;
  const reviewChecks = researchOnly ? audits.filter(item => records(item.claims).length > 0 || record(item.experiment)) : audits;
  const approaches = studyApproaches(study);
  const currentTabs = tabs.map(tab => ({
    ...tab, count: tab.id === "experiments" && objectiveReview ? recordedIterations :
      tab.id === "resources" && objectiveReview ? sources.length :
      tab.id === "agents" && objectiveReview ? objectiveAgents(study, currentRun).length : undefined,
    countLabel: tab.id === "experiments" ? ["recorded iteration", "recorded iterations"] as const :
      tab.id === "resources" ? ["source receipt", "source receipts"] as const :
      tab.id === "agents" ? ["agent", "agents"] as const : undefined,
  }));
  const search = [
    ...tabs.map(tab => ({ label: tab.label, group: "Section", link: researchRecordPath(planPath, tab.id) })),
    ...approaches.map(item => ({ label: item.title, group: "Approach", link: researchRecordPath(planPath, "experiments", item.id) })),
    ...objectiveAgents(study, currentRun).map(item => ({ label: text(item.role) ?? "Specialist", group: "Agent", link: researchRecordPath(planPath, "agents", text(item.id)) })),
    ...sources.map(source => ({ label: sourceTitles.get(source.id) ?? "Source receipt", group: "Evidence", link: researchRecordPath(planPath, "resources", text(source.id)) })),
    ...records(study?.experimental_workspaces).map(version => ({ label: text(version.title) ?? "Workspace version", group: "Output", link: researchRecordPath(planPath, "code", text(version.version_sha256)) })),
  ].filter(item => (item.label + " " + item.group).toLowerCase().includes(searchTerm.trim().toLowerCase()));
  const nextAction = pythonEvaluation && !currentRun && pythonReview.data?.status === "pending"
    ? "Wait for the independent evaluator to confirm the development dataset, reference baseline, and evaluation contract."
    : revisionPending ? "The research worker is using the independent results to consider or evaluate a bounded revision." :
    independentlyMeasured ? "Review the independent scores and execution receipts, including any negative result." :
    awaitingAdmission ? pythonEvaluation
      ? "The experiment will queue automatically after the independent evaluation is approved and admission checks pass."
      : "Wait for the shared worker to check admission and queue isolated execution." :
    hasActiveLane ? "Review activity as assignments report back." :
    decisionConfirmed(selection) ? "Review the measured results and their limits before applying the recommendation." :
    selection?.status === "no_qualifying_candidate" ? "Review the rejected approaches and retain the baseline for this workload." :
    selection?.status === "development_gain" ? "Review the development result and confirmation inputs." :
    plan.generate_workspace ? "Review the proposed tests and generated workspace before isolated execution." :
    study ? "Review the open evidence and evaluation gaps before starting another revision." : plan.next_action;
  const planContents = <>
        {pythonEvaluation && currentRun && <PlannedPythonSetup plan={plan} />}
        {experimentScope && <section aria-label="Proposed experimental execution scope" className="py-1 text-sm">
          <h2 className="font-semibold">Proposed experimental execution scope</h2>
          <p>{experimentScope.requirement === "required" ? "Independent experimentation is required for this objective." : "Investigation only. No experiment is requested in this plan."}</p>
          <p><strong>Runtime:</strong> {experimentScope.runtime}</p>
          <p><strong>Evaluation:</strong> {experimentScope.evaluation}</p>
          {plan.work_limits && <p><strong>Work limits:</strong> {plan.work_limits.max_stages} stages, {plan.work_limits.max_elapsed_seconds} seconds.</p>}
          {experimentScope.blockers.map(blocker => <p key={blocker} role="alert" className="text-failure">{blocker}</p>)}
          {blockedExperimentScope && !pythonExperimentAvailable && <p role="status" className="text-muted">
            This project does not currently offer an independently assessed Python route for your account.
            Ask a workspace owner to verify project execution access and have the independent evaluator confirm
            a development dataset, reference baseline, and matching evaluation contract before approving a revised plan.
          </p>}
        </section>}
        {pythonEvaluation && <section className="py-1 text-sm">
          <h2 className="font-semibold">Independent Python experiment</h2>
          <p className="text-muted">Approving this plan authorizes research and automatic admission only after a trusted evaluator approves the proposed requirements. It does not approve evaluation cases or imply successful execution.</p>
        </section>}
        {plan.restricted_contract && <section className="py-1 text-sm">
          <h2 className="font-semibold">Registered evaluation contract</h2>
          <p>{plan.restricted_contract.title} ({plan.restricted_contract.metric})</p>
          <p className="text-muted">Evaluator labels are kept separate from research agents. Experiments require the approved plan and admission checks.</p>
        </section>}
        {Boolean(plan.plan_steps?.length) && <ol aria-label="Proposed research stages" className="plan-stages">
          {plan.plan_steps?.map(step => <li key={step.id}>
            <strong>{step.title}</strong>
            <p className="text-sm text-muted">{step.description}</p>
          </li>)}
        </ol>}
        {plan.research_questions?.length ? <><h2 className="mt-2 text-sm font-semibold">Research questions</h2>
          <ul className="list-disc pl-5 text-sm">{plan.research_questions.map(question => <li key={question}>{question}</li>)}</ul></> : null}
        {plan.evaluation_criteria?.length ? <><h2 className="mt-2 text-sm font-semibold">Evaluation criteria</h2>
          <ul className="list-disc pl-5 text-sm">{plan.evaluation_criteria.map(item => <li key={item}>{item}</li>)}</ul></> : null}
        {!plan.objective_understanding?.interpretation.needs && plan.required_resources?.map(item => <p key={item.label} className="py-1 text-sm">{item.label} ({item.required ? "required" : "optional"}). {item.detail}</p>)}
        {plan.external_references?.map((item, index) => <p key={index} className="break-words py-1 text-sm">Provided reference · {item}</p>)}
        {plan.constraints?.map((item, index) => <p key={index} className="break-words py-1 text-sm">Constraint · {item}</p>)}
        {plan.blockers?.map(item => <p key={item.code} className="py-1 text-sm text-muted">{item.summary} {item.remediation}</p>)}
  </>;
  return <div className="studio grid min-w-0 gap-3">
    <Dialog open={searchOpen} initialFocus={searchInput} title="Search this research" onClose={() => setSearchOpen(false)}>
      {searchOpen && <>
      <Input ref={searchInput} aria-label="Search this research" placeholder="Search sections, approaches, agents and evidence…" value={searchTerm} onChange={event => setSearchTerm(event.target.value)} />
      <ul className="mt-2 divide-y divide-line">{search.slice(0, 40).map(item => <li key={item.link}>
        <Link className="flex items-center justify-between gap-3 px-2 py-2 text-sm hover:bg-hover" to={item.link} onClick={() => setSearchOpen(false)}>
          <span>{item.label}</span><span className="text-xs text-muted">{item.group}</span></Link></li>)}</ul>
      {search.length > 40 && <p role="status" className="mt-3 text-sm text-muted">Showing 40 of {search.length} matches. Refine your search to narrow the results.</p>}
      {search.length === 0 && <p role="status" className="mt-3 text-sm text-muted">No matching records in this research.</p>}
      </>}
    </Dialog>
    <ResearchRunHeader scope={scope} compact={Boolean(currentRun)}
      label={objectiveReview ? outcome : `${run.data ? "Research run" : "Plan review"} · ${domainLabel}`}
      title={text(modelPlan?.title) ?? plan.title} objective={plan.objective}
      summary={currentRun ? undefined : text(modelPlan?.interpretation)} hypothesis={currentRun ? undefined : plan.hypothesis} headingRef={heading}
      actions={<>
        {currentRun && canRevise && !limits.length && <Button onClick={() => beginGuidance()}>{objectiveReview ? "Guide next run" : "Revise objective"}</Button>}
        {canDraftGuidance && <Button onClick={() => beginGuidance()}>Draft next-run guidance</Button>}
        {currentRun && <Button onClick={() => setPlanOpen(true)}><FileText size={15} aria-hidden /> Research plan</Button>}
        <Button aria-label="Search this research" title="Search this research (Ctrl or Cmd + K)" aria-keyshortcuts="Control+K Meta+K" onClick={() => setSearchOpen(true)}><Search size={16} aria-hidden /></Button>
        {studyReport && <Button aria-label="Download research report" title="Download research report" disabled={downloadObjective.isPending}
          onClick={() => downloadObjective.mutate()}><Download size={16} aria-hidden /></Button>}
      </>}>
      {currentRun && study?.proposal_origin === "approved_package_builder_fallback" &&
        <p className="line-clamp-2 max-w-prose text-sm">{plan.objective_understanding?.interpretation.intent || plan.objective}</p>}
      <SavedStudyInputs plan={plan} />
      {plan.development_dataset?.name.startsWith("MovieLens 100K ·") && <p className="text-sm text-muted">
        This ranking subset uses historical ratings from GroupLens at the University of Minnesota.
        Acknowledge GroupLens in publications. Commercial use and redistribution require separate permission.
        {" "}<a className="underline" href="https://files.grouplens.org/datasets/movielens/ml-100k/README"
          target="_blank" rel="noreferrer">Dataset terms</a>. Scores apply only to this subset.
      </p>}
      {plan.inferred_python_draft && !currentRun && <p className="text-sm text-muted">
        The reviewed objective requires data, a runtime and independent numerical evaluation. Recursion proposed this
        execution lane from those requirements. No execution or spending is authorized by the proposal.
      </p>}
      {pythonEvaluation && !currentRun && <PlannedPythonSetup plan={plan} />}
      {sourceOnlyReview && <section aria-label="Code review only" className="grid gap-1 text-sm">
        <h2 className="font-semibold">Code review only</h2>
        <p>Code is available to inspect. This plan did not request an independently scored experiment.</p>
      </section>}
      {execution && <section aria-label="Experiment execution" className="execution-summary grid min-w-0 gap-2 border-t border-line pt-2 text-sm">
        <h2 className="font-semibold">Experiment execution</h2>
        <p role="status">{registeredCleanupPending ? "Sandbox cleanup pending" : (execution.reason_code === "object_evaluation_review_required" || execution.reason_code?.startsWith("object_review_")) ? "Independent approval required"
          : awaitingAdmission ? "Awaiting automatic admission" : experimentExecutionLabel(execution)}</p>
        {registeredCleanupPending ? null : executionCancelled
          ? <p>No further execution or scoring is pending for this phase. Earlier verified evidence remains available.</p>
          : missingCandidateAtLimit ? <p>No executable candidate was produced. The run recorded an approved model limit before sandbox execution.</p>
          : execution.reason && <p className="break-words">{execution.reason}</p>}
        {(executionSha || execution.comparison_id) && <details><summary>Run identifiers</summary>
        {executionSha && <p className="break-all text-muted">Pinned workspace SHA-256: <code>{executionSha}</code></p>}
        {execution.comparison_id && <p className="break-all text-muted">Comparison: <code>{execution.comparison_id}</code></p>}
        </details>}
        {mayStartExecution && <div>
          <p className="mb-2 text-muted">Start experimentation with the approved plan and pinned workspace. Existing investigation and report stay unchanged.</p>
          <Button variant="primary" disabled={startExecution.isPending || run.isError}
            onClick={() => startExecution.mutate(executionSha)}>
            {startExecution.isPending ? "Submitting experimentation…" : "Start experimentation"}
          </Button>
        </div>}
        {executionResult && <div className="grid gap-1">
          {decisionMeasured && <p>Independent evaluation: baseline {executionResult.baseline_correct}/{executionResult.cases}; candidate {executionResult.candidate_correct}/{executionResult.cases}.</p>}
          {executionResult.baseline_receipt_sha256 && <p className="break-all text-muted">Baseline receipt SHA-256: <code>{executionResult.baseline_receipt_sha256}</code></p>}
          {executionResult.candidate_receipt_sha256 && <p className="break-all text-muted">Candidate receipt SHA-256: <code>{executionResult.candidate_receipt_sha256}</code></p>}
        </div>}
        {numericMeasured && execution.numeric_result && !(view === "experiments" && matchingNumericHistory) &&
          <NumericExecutionResult result={execution.numeric_result} summary={Boolean(matchingNumericHistory)} />}
        {startExecution.error && <ProblemNotice error={startExecution.error} />}
      </section>}
      {downloadObjective.error && <ProblemNotice error={downloadObjective.error} />}
      {plan.objective_understanding && <details className="study-disclosure" key={currentRun ? "run" : "plan"} open={!currentRun || undefined}>
        <summary>Objective and success criteria</summary>
        <section aria-label="Saved objective interpretation" className="grid gap-2 text-sm">
        <h2 className="font-semibold">Saved objective interpretation</h2>
        <p>{plan.objective_understanding.interpretation.intent}</p>
        <p>{plan.objective_understanding.interpretation.problem}</p>
        <ResourceNeeds needs={plan.required_resources?.some(item => item.kind && item.kind !== "reference")
          ? plan.required_resources.map(item => ({
            resource: item.label, purpose: item.detail, required: item.required,
            kind: item.kind === "unclassified" ? undefined : item.kind,
          }))
          : plan.objective_understanding.interpretation.needs} />
        <details>
          <summary>Outcomes, constraints and success criteria</summary>
          {Object.entries({
            "Expected outcomes": plan.objective_understanding.interpretation.expected_outcomes,
            "Deliverables": plan.objective_understanding.interpretation.deliverables,
            "Explicit constraints": [...new Set([
              ...plan.objective_understanding.interpretation.declared_constraints,
              ...plan.objective_understanding.interpretation.explicit_constraint_quotes,
            ])],
            "Inferred constraints": plan.objective_understanding.interpretation.inferred_constraints,
            "Assumptions": plan.objective_understanding.interpretation.assumptions,
            "Unspecified information": plan.objective_understanding.interpretation.unspecified_information,
            "Success criteria": plan.objective_understanding.interpretation.success_criteria,
          }).filter(([, values]) => values.length).map(([label, values]) => <div key={label}>
            <h3 className="font-semibold">{label}</h3>
            <ul className="list-disc pl-5">{values.map((text, index) => <li key={index}>{text}</li>)}</ul>
          </div>)}
          {plan.objective_understanding.clarification_answers.map(({ question, answer }) =>
            <p key={question}><strong>{question}</strong> {answer}</p>)}
        </details>
      </section></details>}
      {!currentRun && methodologyRationale && <p className="text-sm text-muted">{methodologyRationale}</p>}
      {!currentRun && objectiveReview && <details>
        <summary className="cursor-pointer font-medium">Research plan</summary>
        {planContents}
      </details>}
      <Dialog open={planOpen} wide title="Research plan" onClose={() => setPlanOpen(false)}>
        {planOpen && <div className="grid gap-3">
          <section><h3 className="font-semibold">Original objective</h3>
            <p className="whitespace-pre-wrap break-words text-sm">{plan.objective}</p></section>
          {methodologyRationale && <p className="text-sm">{methodologyRationale}</p>}
          {planContents}
          {modelPlan && <details><summary className="cursor-pointer font-semibold">Model research plan</summary>
        <p className="py-1 text-sm">{text(modelPlan.interpretation)}</p>
        {[["Research questions", modelPlan.questions], ["Evaluation criteria", modelPlan.success_criteria]].map(([label, values]) =>
          Array.isArray(values) && <section key={String(label)} className="py-1 text-sm">
            <h2 className="font-semibold">{String(label)}</h2>
            <ul className="list-disc pl-5">{values.filter((value): value is string => typeof value === "string")
              .map((value, index) => <li key={index}>{value}</li>)}</ul>
          </section>)}
          </details>}
        </div>}
      </Dialog>
      {plan.prior_evidence && <div className="grid gap-1 text-sm">
        <Link className="text-brand underline" to={researchPath(scope, plan.prior_evidence.plan_id)}>Prior evidence · {plan.prior_evidence.objective}</Link>
        <p className="break-all text-muted">Pinned receipt SHA-256 · <code>{plan.prior_evidence.receipt_sha256}</code></p>
      </div>}
      {plan.work_limits && (!currentRun || (view === "activity" && hasActiveLane)) && <p className="text-sm text-muted">
        Up to {plan.work_limits.max_stages} {plan.domain === "rag_retrieval" ? "development rounds" : "work stages"} in {plan.work_limits.max_elapsed_seconds / 60} minutes.
        {currentRun?.work_deadline && <> Deadline <time dateTime={currentRun.work_deadline}>{new Date(currentRun.work_deadline).toLocaleString()}</time>.</>}
      </p>}
      {stopMessage && <Notice tone="warning">{stopMessage}</Notice>}
      {objectiveReview && hasActiveLane && (nearTokenLimit || nearCallLimit) && <Notice tone="warning">
        Recorded model usage is close to this run’s {nearTokenLimit ? "token budget" : "call limit"}. Any further calls require remaining capacity.
      </Notice>}
      {(plan.supersedes_plan_id || plan.superseded_by_id || (!currentRun && canRevise)) && <div className="flex flex-wrap items-center gap-3 text-sm">
        <span className="text-muted">Plan revision {plan.revision}</span>
        {plan.supersedes_plan_id && <Link className="text-brand underline" to={researchPath(scope, plan.supersedes_plan_id)}>Previous revision</Link>}
        {!currentRun && canRevise && !limits.length && <Button onClick={() => beginGuidance()}>Revise objective</Button>}
      </div>}
      {limits.length > 0 && <Notice tone="warning">
        <p>Available research was saved. Assignments that could not finish were skipped.</p>
        <ul className="mt-1 list-disc pl-5">{limits.map((limit, index) => <li key={index}>
          {text(limit.role) ?? "Planning"} · {modelLimitMessages[text(limit.reason) ?? ""] ?? "The model could not complete this assignment."}
        </li>)}</ul>
        {canContinueResearch && missingCandidateAtLimit && <p className="mt-2">Continue research opens a revision only. Starting a new run can use more model calls and may incur charges.</p>}
        {canRevise && <div className="mt-2 flex flex-wrap gap-2">
          {canContinueResearch && <Button onClick={() => beginGuidance("Focus on the remaining research questions and ask for concise responses.")}>Continue research</Button>}
          {view !== "findings" && <Link className={buttonClass()} to={`${researchPath(scope, plan.id)}?view=findings`}>Keep current findings</Link>}
        </div>}
      </Notice>}
      {plan.superseded_by_id && <Notice tone="info">
        A revised plan is available. <Link className="text-brand underline" to={researchPath(scope, plan.superseded_by_id)}>Open revised plan</Link>
      </Notice>}
      <Dialog open={revisionDraft !== null} title="Revise objective" onClose={() => {
        setRevisionDraft(null);
        revisionAttachment.select();
      }}>
        <form className="grid gap-3" onSubmit={event => {
          event.preventDefault();
          if (canSaveRevision && revisedObjective) revise.mutate(validBinding ? {
            objective: plan.objective, snapshotId: plan.snapshot_id ?? undefined,
            guidance: { dataset_version_id: revisionDataset, reference_baseline_artifact_id: revisionBaseline || undefined },
          } : { objective: revisedObjective, snapshotId: revisedSnapshot, guidance });
        }}>
          {revisionDraft !== null && hasActiveLane && <Notice tone="info">
            This draft stays in this tab. You can save a new plan revision once the current run ends.
          </Notice>}
          {canRevise && refreshSavedSetup && <p className="text-sm text-muted">
            Save this unchanged objective to update experiment setup using its saved interpretation. This does not call a model or start research.
          </p>}
          <Field label="Research objective" htmlFor="revised-objective"
            hint="This saves a new plan revision. Your earlier plan and its source snapshot remain in history.">
            <Textarea id="revised-objective" rows={4} maxLength={1000} required disabled={revise.isPending}
              value={revisionDraft ?? ""} onChange={event => setRevisionDraft(event.target.value)} />
          </Field>
          <Field label="Add a constraint or investigation request" htmlFor="revision-guidance">
            <Textarea id="revision-guidance" rows={2} maxLength={1000} value={guidanceConstraint} onChange={event => setGuidanceConstraint(event.target.value)} />
          </Field>
          <Field label="Supporting reference or URL" htmlFor="revision-reference">
            <Input id="revision-reference" maxLength={1000} value={guidanceReference} onChange={event => setGuidanceReference(event.target.value)} />
          </Field>
          {objectiveReview && !plan.generate_workspace && !plan.decision_benchmark && <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={guidanceWorkspace} onChange={event => setGuidanceWorkspace(event.target.checked)} /> Generate experimental code on the next approved run
          </label>}
          {canBindInputs && revisionDraft !== null && (bindingOnly || hasBindingSelection) && <div className="grid gap-2 border-t border-line pt-3">
            <p className="text-sm text-muted">Save the existing interpretation with prepared inputs. This creates a revision for independent review without starting research or transferring approval.</p>
            {!bindingOnly && <p role="status">Keep the objective, guidance and snapshot unchanged to attach evaluation inputs.</p>}
            {revisionDatasets.isError && <ProblemNotice error={revisionDatasets.error} />}
            {!revisionDatasets.isError && !eligibleDatasets.length && <p role="status">
              {revisionDatasets.isPending ? "Loading prepared datasets." : "No eligible prepared datasets in this project."}
            </p>}
            {(eligibleDatasets.length > 0 || revisionDataset) && <Field label="Prepared development dataset" htmlFor="revision-development-dataset">
              <Select id="revision-development-dataset" value={revisionDataset} disabled={revise.isPending}
                onChange={event => { setRevisionDataset(event.target.value); setRevisionBaseline(""); }}>
                <option value="">Do not change evaluation inputs</option>
                {revisionDataset && !datasetForBinding && <option value={revisionDataset}>Unavailable dataset</option>}
                {eligibleDatasets.map(row => <option key={row.latest.id} value={row.latest.id}>{row.name}</option>)}
              </Select>
            </Field>}
            {revisionArtifacts.isError && datasetForBinding && <ProblemNotice error={revisionArtifacts.error} />}
            {datasetForBinding && (eligibleBaselines.length > 0 || revisionBaseline) &&
              <Field label="Existing reference workspace (optional)" htmlFor="revision-reference-workspace">
                <Select id="revision-reference-workspace" value={revisionBaseline} disabled={revise.isPending}
                  onChange={event => setRevisionBaseline(event.target.value)}>
                  <option value="">Do not select a reference</option>
                  {revisionBaseline && !eligibleBaselines.some(row => row.id === revisionBaseline) &&
                    <option value={revisionBaseline}>Unavailable reference workspace</option>}
                  {eligibleBaselines.map(row => <option key={row.id} value={row.id}>{row.name} ({row.content_sha256.slice(0, 12)})</option>)}
                </Select>
              </Field>}
          </div>}
          {revisionDraft !== null && canRevise && plan.domain === "repository" && <details>
            <summary className="cursor-pointer py-2 text-sm font-medium">{plan.snapshot_id ? "Replace attached snapshot" : "Attach a source snapshot"}</summary>
            <RepositoryAttachment attachment={revisionAttachment} id="revision-source" disabled={revise.isPending} />
          </details>}
          {revise.error && <ProblemNotice error={revise.error} />}
          <div><Button type="submit" variant="primary" disabled={!canSaveRevision}>
            {revise.isPending ? "Saving revision…" : "Save revision"}
          </Button></div>
        </form>
      </Dialog>
      {currentRun?.control_state === "running" && lanes.some(lane => lane?.status === "queued") &&
        <p role="status" className="text-sm text-muted">Queued work is waiting for a worker to claim it.</p>}
      {currentRun?.control_state === "paused" && hasActiveLane && <Notice tone="info">Paused. Already-running work can finish.</Notice>}
      {registeredCleanupPending ? <Notice tone="info">Cancellation accepted. Sandbox cleanup is pending. Earlier verified evidence remains available.</Notice>
        : currentRun?.control_state === "cancelled" && <Notice tone="info">Run canceled. Evidence from completed stages remains available.</Notice>}
      {registeredCancelKey && !cancelRegistered.isSuccess && <Button disabled={cancelRegistered.isPending}
        onClick={() => setConfirmRegisteredCancel(registeredCancelKey)}>Cancel sandbox experiment</Button>}
      <Dialog open={Boolean(registeredCancelKey && registeredCancelKey === confirmRegisteredCancel)}
        title="Cancel sandbox experiment?" onClose={() => setConfirmRegisteredCancel(undefined)} footer={
          <Button disabled={!registeredCancelPins || cancelRegistered.isPending} onClick={() => {
            if (!registeredCancelPins || registeredCancelKey !== confirmRegisteredCancel || cancelRegistered.isPending) return;
            setConfirmRegisteredCancel(undefined);
            cancelRegistered.mutate(registeredCancelPins);
          }}>Confirm sandbox cancellation</Button>
        }><p>Queued execution will stop. If the sandbox already started, cleanup must finish before cancellation is complete. Earlier verified results stay available.</p></Dialog>
      {cancelRegistered.error && <ProblemNotice error={cancelRegistered.error} />}
      {currentRun && canControlActiveRun && <div className="flex flex-wrap gap-2">
        <Button disabled={command.isPending || run.isError || (currentRun.control_state === "paused" && !canApprove)}
          onClick={() => issueCommand(currentRun.control_state === "paused" ? "resume" : "pause")}>
          {currentRun.control_state === "paused" ? "Resume run" : "Pause run"}
        </Button>
        <Button disabled={command.isPending || run.isError} onClick={() => setConfirmCancel(true)}>Cancel run</Button>
      </div>}
      <Dialog open={confirmCancel && canControlActiveRun} title="Cancel research run?" onClose={() => setConfirmCancel(false)} footer={
        <Button disabled={command.isPending || run.isError || !canControlActiveRun} onClick={() => {
          setConfirmCancel(false);
          issueCommand("cancel");
        }}>Confirm cancellation</Button>
      }><p>Queued work will stop and unfinished lanes can no longer publish results.</p></Dialog>
      {command.error && <ProblemNotice error={command.error} />}
      {pythonEvaluation && !approvalConflict && !archived && !plan.superseded_by_id && run.data === null && (
        <section aria-label="Independent plan review" className="grid gap-2 py-2 text-sm">
          {savedSetup ? <div className="grid gap-1 text-sm" role="status">
            {savedSetup.successor_plan_id
              ? <Link className="underline" to={researchPath(scope, savedSetup.successor_plan_id)}>Open the revised plan and check independent review</Link>
              : savedSetup.status === "failed"
                ? <p>Dataset preparation failed. Check the import under Project resources → Benchmarks.</p>
                : <p>{savedSetup.status === "ready" ? "Dataset registered. Waiting for the revised plan." : "Dataset preparation queued. Waiting for the importer."}</p>}
            <p className="text-muted break-all">Import <code>{savedSetup.import_id}</code></p>
          </div> : <SetupReadiness checks={setupChecks} review={pythonReview.data}
            hasProposedBaseline={Boolean(plan.python_scalar_reference || plan.python_generated_reference || plan.python_reference_baseline)} />}
          {!savedSetup && !setupChecks.length && pythonReview.data?.status === "pending" && <p role="status">Independent review requested for this exact plan. Nothing runs until the evaluator validates the setup and the plan is approved to start.</p>}
          {acquiringDataset && <PublicDatasetSetup key={plan.id} scope={scope} plan={plan}
            managed={managedDatasetSetup} />}
          {!savedSetup && !acquiringDataset && (!blockedCheck || datasetGuidance) && pythonReview.data?.status === "pending" && setupExplanation && <p role="status">{setupDetail}</p>}
          {!savedSetup && pythonReview.data?.status === "pending" && pythonReview.data.suggested_evaluation_metric && <p role="status">
            Suggested scoring rule: {pythonReview.data.suggested_evaluation_metric.replace(/_at_k$/, '').toUpperCase()}
            {pythonReview.data.suggested_evaluation_k ? "@" + pythonReview.data.suggested_evaluation_k : ""}.
            {pythonReview.data.suggested_evaluation_metric_reason === "verified_scalar_typical_error" &&
              " The verified dataset has one numeric target. MAE is the default for comparing typical error in the target's units. RMSE remains requested for reporting."}
            The independent evaluator must validate it before execution.
          </p>}
          {!savedSetup && !setupChecks.length && !setupExplanation && pythonReview.data?.status === "pending" &&
            pythonReview.data.evaluation_package_status === "missing_assets" &&
            !pythonReview.data.suggested_evaluation_metric && <p role="status">
            A scoring rule could not be inferred confidently. Clarify what would count as a better result in the research objective.
          </p>}
          {!savedSetup && pythonReview.data?.status === "pending" &&
            !setupChecks.length && pythonReview.data.evaluation_package_status === "package_requested" && <p role="status">
            The proposed evaluation package is waiting for the independent evaluator. No experiment will start before the decision.
          </p>}
          {!savedSetup && pythonReview.data?.status === "pending" &&
            pythonReview.data.evaluation_package_status === "existing_profile_needs_package" && <p role="status">
            Approved evaluation resources exist in this project. They still need to be checked against this exact research plan.
          </p>}
          {!savedSetup && !setupChecks.length && !(setupExplanation && pythonReview.data?.status === "pending") && pythonReview.data?.project_has_review_profile === false &&
            pythonReview.data.evaluation_package_status !== "package_requested" && <p className="text-muted">
            This project has no active independently approved Python evaluation profile. An evaluator must approve a reference baseline and development dataset before this plan can start.
          </p>}
          {automaticStart === "authorized" && <p role="status">Automatic start is authorized for this exact revision for 24 hours. This is not a running job or an estimate. It can start only after the listed setup blockers clear and independent review passes. A new revision needs its own start approval.</p>}
          {automaticStart === "revoked" && <p role="status">Automatic start was canceled. Prepare a new revision to authorize it again.</p>}
          {automaticStart === "expired" && <p role="status">Automatic start authorization expired. Prepare a new revision to authorize it again.</p>}
          {automaticStart === "started" && <p role="status">The approved plan started automatically. Loading run activity.</p>}
          {pythonReview.data?.status === "declined" && <p role="status">The independent evaluator declined this plan: {{
            no_approved_dataset: "no approved development dataset",
            no_approved_baseline: "no approved reference baseline",
            policy_mismatch: "the evaluation inputs do not satisfy the scoring rules or plan requirements",
            out_of_scope: "objective is outside the approved scope",
          }[pythonReview.data.reason ?? "policy_mismatch"]}. Revise the plan before requesting another review.</p>}
          {pythonReview.data?.status === "approval_stale" && <p role="status">The evaluator's exact profile approval is no longer active. Revise the plan before requesting another review.</p>}
          {canPreparePython && !savedSetup && !automaticStart && !pythonReview.isPending &&
            !pythonReview.isError && (!pythonReview.data || ["pending", "approved"].includes(pythonReview.data.status)) && <>
            {automaticConsentAvailable ? <>
              <p className="text-muted">
                This approval applies only to revision {plan.revision}. Recursion checks the evaluation profile before execution.
                {" "}{noAggregateCallCap || modelBudget.max_calls === null ? "No separate call-count cap." : "Up to " + modelBudget.max_calls + " model calls."}
                {" "}{noAggregateTokenCap ? "This run has no aggregate token cap." : "Up to " + modelBudget.max_tokens.toLocaleString() + " tokens across the run."}
                {" "}Up to {modelBudget.max_iterations} {modelBudget.max_iterations === 1 ? "follow-up" : "follow-ups"}.
                {!readPythonReferences && (canReadPythonReferences
                  ? " External reads are off by default."
                  : pythonPublicReferenceConsentAvailable === undefined && publicReferencesEnabled !== false
                    ? " Public reference availability is not confirmed."
                    : " Live public reference lookup is unavailable for this plan.")}</p>
              {canReadPythonReferences && <label className="flex items-start gap-2 text-sm">
                <input type="checkbox" checked={readPythonReferences} disabled={!!approvalState || requestReview.isPending}
                  onChange={event => setPythonPublicConsent(event.target.checked ? pythonPublicKey : "")} />
                Allow bounded public reference lookup for this revision. Recursion may send reviewed search topics and
                excerpts from approved public sources to the configured providers. This does not authorize sandbox internet access.
              </label>}
              {meteredConsent ? <p role="note">Your model provider may charge for this run. No dollar cap applies.
                {noAggregateCallCap ? "Provider, per-call output, time and sandbox limits still apply. Model calls and token use are still recorded." : noAggregateTokenCap ? "Per-call output, call-count, time and sandbox limits still apply. Token use is still recorded." : "The model-call, token, time and sandbox limits still apply."}</p>
                : <p className="text-muted">No paid model calls are authorized.</p>}
              <Button variant="primary" disabled={!!approvalState || requestReview.isPending || !validBudget}
                onClick={() => void submitApproval(() => requestReview.mutateAsync(true))}>{meteredConsent ? "Approve and start with paid model usage" : "Approve and start"}</Button>
              {meteredConsent && !pythonReview.data && <Button disabled={!!approvalState || requestReview.isPending}
                onClick={() => void submitApproval(() => requestReview.mutateAsync(false))}>Prepare evaluation only</Button>}
            </> : <>
              <p role="status" className="text-muted">
                {automaticPythonModelAvailable === false
                  ? "Automatic start is unavailable. Recursion has not confirmed an eligible no-spend model route for this plan."
                  : "Automatic start readiness is not confirmed."}{" "}
                Evaluation preparation does not authorize model calls.
              </p>
              <Button disabled={true}>Approve and start</Button>
              {!pythonReview.data && <Button disabled={!!approvalState || requestReview.isPending}
                onClick={() => void submitApproval(() => requestReview.mutateAsync(false))}>Prepare evaluation only</Button>}
            </>}
          </>}
          {automaticStart === "authorized" && canAuthorizeBudget && <Button
            disabled={revokeAutomaticStart.isPending} onClick={() => revokeAutomaticStart.mutate()}>Cancel automatic start</Button>}
          {revokeAutomaticStart.error && <ProblemNotice error={revokeAutomaticStart.error} />}
          {pythonReview.error && <><ProblemNotice error={pythonReview.error} /><Button disabled={pythonReview.isFetching} onClick={() => void pythonReview.refetch()}>Retry review status</Button></>}
          {requestReview.error && <ProblemNotice error={requestReview.error} />}
        </section>
      )}
      {canRunPlan && !approvalConflict && !pythonEvaluation && !plan.superseded_by_id && run.data === null && canApprove && <div>
        {objectiveReview && !allowModel && !plan.generate_workspace && !needsExperimentConsent &&
          <p className="mb-3 max-w-2xl text-sm text-muted">Offline review only checks prior project results and saved criteria.
            It won’t call a model, retrieve external sources or produce a new recommendation.
          </p>}
        {objectiveReview && canUseModel && <label className="mb-3 flex max-w-2xl cursor-pointer items-start gap-3 rounded-xl border border-line bg-raised p-4 text-sm">
          <input type="checkbox" className="mt-1" checked={allowModel} disabled={approve.isPending}
            onChange={event => {
              setAllowModel(event.target.checked);
              if (!event.target.checked) {
                setAutomaticExecution(false);
                setAllowPublic(false);
              }
            }} />
          <span className="grid gap-1">
            <strong>Use research agents for a new analysis</strong>
            <span>Send the objective, constraints and matched project excerpts to the approved model provider.</span>
            <span className="text-muted">{allowModel ? "Review the limits below before starting."
              : "Select this option to review limits before starting."}
              {(modelRequiresBudget || localObjectiveModels) && " Provider charges may apply."}</span>
          </span>
        </label>}
        {allowModel && localObjectiveModels && !modelRequiresBudget &&
          <p className="mb-3 text-sm text-muted">{modelReadiness || "The configured models can incur provider charges."} These limits control calls and estimated tokens. They do not cap the bill.</p>}
        {objectiveReview && modelRequiresBudget && !canAuthorizeBudget &&
          <p className="mb-3 text-sm text-muted">A workspace owner must approve the budget for the configured metered routes.</p>}
        {allowModel && <div className="mb-3 grid gap-2 sm:grid-cols-2">
          {canOptOutInvestigation && <label className="flex items-start gap-2 text-sm sm:col-span-2">
            <input type="checkbox" checked={uncappedInvestigation} disabled={approve.isPending}
              onChange={event => setLocalInvestigationConsent(event.target.checked ? pythonPublicKey : "")} />
            Allow paid model use for this local investigation without aggregate call or token caps. No verified dollar cap applies.
            Per-call output, provider limits and plan time limits still apply.
          </label>}
          {uncappedInvestigation ? <p className="text-sm text-muted">Model calls and token use will still be recorded.</p>
            : boundedLocalBudget ? <p className="text-sm text-muted sm:col-span-2">
            Experiment limits apply separately. Up to 24,000 tokens, 1 follow-up and 6 calls.
          </p> : <div className="grid gap-2 sm:col-span-2">
            <div className="flex flex-wrap gap-2">
              <Button type="button" disabled={approve.isPending}
                onClick={() => updateLimits({ max_tokens: defaultModelBudget.max_tokens, max_iterations: defaultModelBudget.max_iterations })}>
                Standard · 24,000 tokens · 1 follow-up
              </Button>
              <Button type="button" disabled={approve.isPending}
                onClick={() => updateLimits({ max_tokens: 96_000, max_iterations: 3 })}>
                Detailed · 96,000 tokens · 3 follow-ups
              </Button>
            </div>
            <p className="text-sm text-muted">Choose a preset or edit the limits below. Presets keep your call and spending limits. More tokens can increase provider costs.</p>
          </div>}
          {modelRequiresBudget && <Field label="Authorized spend (USD)" htmlFor="model-spend" hint="Up to $10.">
            <Input id="model-spend" inputMode="decimal" value={spend} onChange={event => setSpend(event.target.value)} />
          </Field>}
          {!uncappedInvestigation && ([{ key: "max_tokens", label: "Token limit", min: 512, max: maximumTokens },
            { key: "max_iterations", label: "Follow-up iterations", min: 0, max: maximumIterations }] as const).map(field =>
            <Field key={field.key} label={field.label} htmlFor={field.key}
              hint={"Allowed: " + field.min.toLocaleString() + " to " + field.max.toLocaleString() + "."}>
              <Input id={field.key} type="number" min={field.min} max={field.max} value={modelBudget[field.key]}
                onChange={event => updateLimits({ [field.key]: Number(event.target.value) })} />
            </Field>)}
          {!uncappedInvestigation && <Field label="Model call limit" htmlFor="model-call-limit" hint={requiresCallCap ? "Required for automatic experiments. Choose " + minimumCalls + " to 6 calls." : "Optional. Leave empty for no fixed call-count cap."}>
            <Input id="model-call-limit" type="number" min={minimumCalls} max={requiresCallCap ? 6 : undefined} required={requiresCallCap} value={modelBudget.max_calls ?? ""}
              onChange={event => updateLimits({
                max_calls: event.target.value === "" ? null : event.target.valueAsNumber })} />
          </Field>}
          {!modelRequiresBudget && <p className="text-sm text-muted">
            {localObjectiveModels ? "Local development · Your provider may charge for model calls." : "Authorized spend · $0"}
          </p>}
          {publicReferencesEnabled && !boundedLocalBudget &&
            <label className="flex items-start gap-2 text-sm sm:col-span-2">
              <input type="checkbox" checked={allowPublic} onChange={event => {
                setAllowPublic(event.target.checked);
                if (!event.target.checked) setSaveForPlan(null);
              }} />
              Read up to three public HTTPS pages from approved hosts and follow relevant links on those hosts.
              If web search is configured, this also sends up to three reviewed public research topics to the search provider.
              Send their excerpts to the approved model provider.
            </label>}
          {referenceStorageEnabled && publicReferencesEnabled && allowPublic && !boundedLocalBudget &&
            <label className="flex items-start gap-2 text-sm sm:col-span-2">
              <input type="checkbox" checked={saveForPlan === plan.id}
                onChange={event => setSaveForPlan(event.target.checked ? plan.id : null)} />
              Save these excerpts in project knowledge for future research. I have permission to share them with project members.
            </label>}
        </div>}
        {objectiveReview && !pythonEvaluation && plan.generate_workspace && allowModel && !executionConfigured &&
          <p className="mb-3 text-sm text-muted">
            Research can generate code here. Automatic sandbox execution and independent scoring are not configured for this project.
          </p>}
        {canOptIntoExecution && <div className="mb-3 grid max-w-2xl gap-1 text-sm">
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={automaticExecution} disabled={approve.isPending}
              aria-describedby="automatic-restricted-execution-hint"
              onChange={event => setAutomaticExecution(event.target.checked)} />
            {pythonEvaluation ? "Approve automatic Python experimentation after independent evaluation review" : "Automatically queue restricted experiments"}
          </label>
          <p id="automatic-restricted-execution-hint" className="pl-5 text-muted">
            Queue an eligible generated workspace only when an independent evaluation cohort and both workers are ready.
            Generated code runs only inside the sandbox, using an approved profile and pinned environment.
          </p>
        </div>}
        {plan.generate_workspace && !allowModel && (canUseModel
          ? <p className="text-sm text-muted">Enable model research to generate the workspace.</p>
          : <p role="status" className="mb-2 text-sm text-muted">
              {pythonEvaluation && !pythonReady
                ? "A workspace owner, the approved local model route, and scoped Python execution and evaluator approval for this project are required."
                : modelRequiresBudget && !canAuthorizeBudget
                ? "Workspace generation requires a workspace owner to approve model research."
                : modelReadiness || "Waiting for a model research worker for this project."}
            </p>)}
        <Button className="min-h-11" variant={objectiveReview && canUseModel && !allowModel ? "default" : "primary"} disabled={!!approvalState || approve.isPending || blockedExperimentScope || ((pythonEvaluation || needsExperimentConsent) && (!canOptIntoExecution || !automaticExecution)) || (plan.generate_workspace && !allowModel) || (allowModel && (!canUseModel || !validBudget))}
          onClick={() => void submitApproval(() => approve.mutateAsync())}>
          {approve.isPending ? "Queuing…" : allowModel && modelRequiresBudget && spendMicros
            ? `Approve up to ${usd(spendMicros)} and start` : allowModel ? "Approve and start model research"
            : objectiveReview ? "Start offline review" : staticReview ? "Start static review" : "Approve and queue experiment"} <ArrowRight size={16} aria-hidden />
        </Button>
        {staticReview && <p className="mt-2 text-sm text-muted">Reviews the pinned source index. The archive stays read-only.</p>}
      </div>}
      {canRunPlan && !pythonEvaluation && !plan.superseded_by_id && run.data === null && !canApprove &&
        <Notice tone="info">Research runs require project write access and an enabled repository worker.</Notice>}
      {approvalState === "uncertain" && !currentRun && automaticStart !== "authorized" && automaticStart !== "started" &&
        <Notice tone="warning">
          <p role="status">The last request may have reached Recursion. Check its status before taking any further action.</p>
          <Button type="button" disabled={run.isFetching || pythonReview.isFetching}
            onClick={() => {
              if (canRunPlan) void run.refetch();
              if (pythonEvaluation) void pythonReview.refetch();
            }}>Check plan status</Button>
        </Notice>}
      {approvalConflict ? <Notice tone="info">
        <strong>This plan already has a run.</strong>{" "}
        The new settings were not applied. Use a new plan revision to change them.
        {currentRun ? " Showing the existing run." : <Button type="button" disabled={run.isFetching}
          onClick={() => void run.refetch()}>Load existing run</Button>}
        {approve.error instanceof ApiError && <details className="mt-2 text-sm">
          <summary>Approval details</summary>
          <p>{approve.error.problem.detail}</p>
          <p>Request {approve.error.problem.request_id}</p>
        </details>}
      </Notice> : approve.error && <ProblemNotice error={approve.error} />}
      {canRunPlan && run.error && <ProblemNotice error={run.error} />}
    </ResearchRunHeader>
      {!(objectiveReview && ["agents", "experiments", "code"].includes(view)) && canRunPlan && run.data === undefined && (run.isPending
      ? <p role="status" className="studio-panel studio-content text-sm text-muted">Loading research run status…</p>
      : <div><Button disabled={run.isFetching} onClick={() => void run.refetch()}>Retry loading research</Button></div>)}
    <Tabs tabs={currentTabs} active={view} label="Research workspace" appearance="studio" manualActivation
      onChange={next => navigate(researchRecordPath(planPath, next))}>
      {objectiveReview && ["agents", "experiments", "code"].includes(view) && canRunPlan && run.data === undefined ? (run.isPending
      ? <p role="status" className="studio-panel studio-content text-sm text-muted">Loading research run status…</p>
      : <div><Button disabled={run.isFetching} onClick={() => void run.refetch()}>Retry loading research</Button></div>) : <>
      {view === "activity" && objectiveReview && <ResearchSynthesis study={study} />}
      {view === "activity" && objectiveReview && run.data !== undefined && !plan.superseded_by_id &&
        <RunJourney run={run.data} stale={(run.isError && Boolean(run.data)) || (pythonReview.isError && Boolean(pythonReview.data))} review={pythonReview.data} setupDetail={setupDetail} path={planPath} modelBlocked={pythonEvaluation && !automaticConsentAvailable && automaticPythonModelAvailable === false}
          experimentRequested={needsExperimentConsent || pythonEvaluation || Boolean(execution || run.data?.experiment_history || plan.restricted_contract)} />}
      {view === "activity" && (run.data ? <div className="grid gap-4">
        {objectiveReview && <AgentBrief study={study} run={run.data} path={planPath} />}
        {objectiveReview && <details className="study-disclosure surface-card p-4" open={awaitingAdmission || independentlyMeasured || undefined}>
          <summary>Outcome and measurement details</summary>
          <ResearchOutcome study={study} execution={execution} scoredVersions={scoredVersions} path={planPath} state={outcome} nextAction={nextAction}
          independentMeasurement={independentlyMeasured} awaitingAdmission={awaitingAdmission}
          researchOnly={researchOnly} /></details>}
        {!objectiveReview && <FixtureOutcome confirmation={confirmation} metric={evidence?.metric} path={planPath} />}
        {objectiveReview && <details className="study-disclosure surface-card p-4" open={run.data.investigation.status === "failed" || (independentlyMeasured && texts(study?.resource_gaps).length > 0) || undefined}>
          <summary>Research activity and source checks</summary>
          <ObjectiveOverview run={run.data} study={study} />
        </details>}
        {saving && <section className="grid gap-2 text-sm" aria-live="polite">
          <strong>Project knowledge</strong>
          {library.isError ? "Could not check registration." : library.data?.status === "ready"
            ? "Excerpts saved and searchable." : `Reference registration · ${library.data?.status ?? "checking"}`}
          {canApprove && !archived && (library.isError || ["pending", "unbuilt", "failed"].includes(library.data?.status ?? "")) &&
            <Button disabled={retryReferences.isPending} onClick={() => retryReferences.mutate()}>Retry registration</Button>}
          {retryReferences.isError && <p>Registration failed. Check project storage and indexing access.</p>}
        </section>}
        {pythonEvaluation && <section className={panel}>
          <h2 className="font-semibold">Proposed Python evaluation</h2>
          {proposedPythonEvaluation ? <>
            <p className="text-sm text-muted">These are research-agent proposals, not approved evaluator inputs.</p>
            <dl className="grid grid-cols-1 gap-x-4 gap-y-1 text-sm [overflow-wrap:anywhere] sm:grid-cols-[auto_minmax(0,1fr)]">
              <dt>Workload</dt><dd>{proposedPythonEvaluation.workload}</dd>
              <dt>Dataset requested</dt><dd>{proposedPythonEvaluation.dataset}</dd>
              <dt>Baseline requested</dt><dd>{proposedPythonEvaluation.baseline}</dd>
              <dt>Resource profile requested</dt><dd>{proposedPythonEvaluation.profile}</dd>
              <dt>Metric</dt><dd>{proposedPythonEvaluation.metric}</dd>
              <dt>Minimum improvement requested</dt><dd>{proposedPythonEvaluation.improvement}</dd>
            </dl>
          </> : <p className="text-sm text-muted">No eligible evaluation proposal is recorded yet. This is not an executed experiment.</p>}
        </section>}
        {objectiveReview && <details className="study-disclosure surface-card p-4" open={run.data.investigation.status === "failed" || undefined}>
          <summary>Evaluation criteria review</summary>
          <p className="text-sm text-muted">{run.data.experiment.status === "succeeded" ? "Criteria reviewed. This stage does not execute or independently score candidates." : "This stage checks whether the proposal defines an evaluation."}</p>
        </details>}
        {!objectiveReview && <div className="grid gap-4 md:grid-cols-2">
          <TimelineLane title={staticReview ? "Scope investigation" : "Investigation"} lane={run.data.investigation} />
          <TimelineLane title={objectiveReview ? "Evaluation criteria review" : staticReview ? "Dependency review" : run.data.confirmation_required ? "Development experiments" : "Experiment and evaluation"}
            lane={run.data.experiment} />
          {run.data.specialist_followup && <TimelineLane title="Specialist follow-up" lane={run.data.specialist_followup} />}
          {run.data.adaptive_followup && <TimelineLane title="Adaptive candidate experiment" lane={run.data.adaptive_followup} />}
          {run.data.confirmation && <TimelineLane title="Independent confirmation" lane={run.data.confirmation} />}
        </div>}
        {supervisor && <section className={panel}><h2 className="mb-2 font-semibold">Research decision</h2>
          <p className="text-sm">{text(supervisor.reason)}</p><p className="text-sm text-muted">{text(supervisor.hypothesis)}</p>
        </section>}
        {records(study?.iteration_history).length > 0 && <section className={panel}>
          <h2 className="font-semibold">Follow-up decisions</h2>
          <ol className="grid gap-2 py-2 text-sm">{records(study?.iteration_history).map((item, index) => <li key={index}>
            <p className="font-medium">{text(item.role)}</p><p>{text(item.reason)}</p>
            <details><summary>Evidence fingerprint</summary><code className="break-all">{text(item.prior_audit_sha256)}</code></details>
          </li>)}</ol>
        </section>}
        <details className={panel}>
          <summary className="cursor-pointer font-medium">Advanced diagnostics</summary>
          {plan.work_limits && currentRun && !hasActiveLane && <p className="text-sm text-muted">
            Run limits · {plan.work_limits.max_stages} stages in {plan.work_limits.max_elapsed_seconds / 60} minutes.
          </p>}
          <p className="text-sm text-muted">{complete} of {expected} background stages completed.</p>
          {objectiveReview && <div className="my-3 grid gap-3 md:grid-cols-2">
            <TimelineLane title="Investigation" lane={run.data.investigation} />
            <TimelineLane title="Criteria review" lane={run.data.experiment} criteriaOnly />
          </div>}
          {modelReadiness && <p className="text-sm text-muted">{modelReadiness}</p>}
          {objectiveReview && objectiveWorkerReady !== undefined && <p className="text-sm text-muted">
            {objectiveWorkerReady ? "Research worker is polling this project." : "No research worker is polling this project."}
          </p>}
        {objectiveReview && Boolean(run.data.model_steps?.length) && <section className="mt-2 border-t border-line pt-2">
          <h2 className="font-semibold">Model operations</h2>
          {run.data.model_budget && <p className="text-sm text-muted">Approved limits · {!localObjectiveModels && `${usd(run.data.model_budget.max_spend_micros)} · `}{run.data.model_budget.disable_aggregate_token_cap === true ? "No aggregate token cap" : run.data.model_budget.max_tokens + " tokens"} · {run.data.model_budget.disable_aggregate_call_cap === true || run.data.model_budget.max_calls === null ? "No call-count cap" : `${run.data.model_budget.max_calls} calls`}</p>}
          <ul className="text-sm">{run.data.model_steps?.map((step, index) => <li key={step.id}>
            {step.id.startsWith("plan") ? "Objective planning" : `Specialist operation ${index}`}{step.id.endsWith(":concise") ? " (shorter response)" : ""} · {step.status}
            {step.tokens !== null && ` · ${step.tokens} ${step.usage_source === "reserved" ? "estimated" : "recorded"} tokens`}
            {step.accounted_micros != null ? ` · ${usd(step.accounted_micros)} accounted` :
              Boolean(step.reserved_micros) && ` · ${usd(step.reserved_micros!)} reserved`}
            {step.charged_micros != null && ` · ${usd(step.charged_micros)} provider-reported`}
            {step.estimated_cost_micros != null && ` · ${usd(step.estimated_cost_micros)} LiteLLM estimate`}
          </li>)}</ul>
        </section>}
        {!objectiveReview && <RecordedActivity scope={scope} planId={plan.id} running={hasActiveLane}
          changed={lanes.map(lane => lane?.changed_at ?? lane?.status ?? "").join("|")} />}
        </details>
        {objectiveReview && <RecordedActivity scope={scope} planId={plan.id} running={hasActiveLane} objectiveReview
          changed={lanes.map(lane => lane?.changed_at ?? lane?.status ?? "").join("|")} />}
        {evidence && <ResearchIssues evidence={evidence} planPath={researchPath(scope, plan.id)} />}
      </div> : plan.superseded_by_id ? <p className="text-sm text-muted">Run setup is available from the revised plan.</p>
      : plan.domain === "rag_retrieval" ? <div className="grid gap-4">
        {plan.linked_campaign_id ? <section className={`${panel} grid gap-3`}>
          <h2 className="text-lg font-semibold">Retrieval run</h2>
          <div><Link className={buttonClass("primary")} to={`${project}/c/${encodeURIComponent(plan.linked_campaign_id)}`}>Open retrieval run</Link></div>
        </section> : <CampaignsTab scope={scope} durable archived={archived} initialObjective={plan.objective} researchPlanId={plan.id} />}
        <Link to={`${project}?tab=benchmarks`} className="text-sm text-brand underline">Manage evaluation protocols</Link>
      </div> : pythonEvaluation && pythonReview.data ? <section className={`${panel} grid gap-3`}>
        <h2 className="text-lg font-semibold">Before execution</h2>
        <p className="text-sm text-muted">A review is already on file. See Evaluation setup above for the current requirements.</p>
      </section> : (!pythonEvaluation || pythonReview.data === null) && <section className={`${panel} grid gap-3`}>
        <h2 className="text-lg font-semibold">Next step</h2><p className="text-sm text-muted">{plan.next_action}</p>
      </section>)}
      {view === "experiments" && objectiveReview && run.data && <ExperimentActivitySummary study={study} run={run.data} />}
      {view === "experiments" && objectiveReview && run.data?.experiment_history &&
        <ExperimentHistory history={run.data.experiment_history} planId={plan.id} routeHeading={heading} />}
      {view === "experiments" && (!canRunPlan || run.data !== undefined) && (objectiveReview ? <ExperimentLaboratory study={study} execution={execution} scoredVersions={scoredVersions} path={planPath} recordId={recordId}
        selected={selectedApproaches} setSelected={setSelectedApproaches} />
        : staticReview ? <StaticDependencies review={currentRun?.experiment} /> : <Experiments evidence={evidence} />)}
      {view === "experiments" && Boolean(run.data?.sandbox_attempts?.length) &&
        <Link className="text-sm text-brand underline" to={researchRecordPath(planPath, "sandboxes")}>View trusted sandbox fixture attempts</Link>}
      {view === "sandboxes" && <>
        {(execution || recordedIterations > 0) && <section className="studio-panel studio-content grid min-w-0 gap-2" aria-label="Generated-code sandbox runs">
          <p className="studio-kicker">Candidate execution</p><h2 className="studio-heading">Generated-code sandbox runs</h2>
          {recordedIterations > 0 ? <ol aria-label="Recorded sandbox rounds" className="divide-y divide-line">
            {currentRun?.experiment_history?.iterations.map(round => {
              const result = round.numeric_result ?? round.result;
              const usage = round.resource_usage;
              return <li key={round.iteration} className="grid min-w-0 gap-1 py-2">
                <p className="text-sm"><strong>Iteration {round.iteration}</strong> · {round.status === "reconciling"
                  ? "Checking execution state" : experimentExecutionLabel({ ...round, status: round.status })}</p>
                <p className="break-all text-xs text-muted">Candidate SHA-256: <code>{round.candidate_version_sha256}</code></p>
                {(result?.baseline_receipt_sha256 || result?.candidate_receipt_sha256) && <details className="text-xs">
                  <summary>Execution receipts</summary>
                  {result.baseline_receipt_sha256 && <p className="break-all">Baseline receipt SHA-256: <code>{result.baseline_receipt_sha256}</code></p>}
                  {result.candidate_receipt_sha256 && <p className="break-all">Candidate receipt SHA-256: <code>{result.candidate_receipt_sha256}</code></p>}
                </details>}
                {usage && <div className="text-xs text-muted">
                  {usage.elapsed_seconds != null && <p>Elapsed time: {usage.elapsed_seconds} s</p>}
                  {usage.cpu_time_ns != null && <p>CPU time: {usage.cpu_time_ns} ns</p>}
                  {usage.memory_bytes != null && <p>Recorded memory: {usage.memory_bytes} bytes</p>}
                  {usage.storage_bytes != null && <p>Recorded storage: {usage.storage_bytes} bytes</p>}
                </div>}
              </li>;
            })}
          </ol> : execution && <p className="text-sm text-muted">{experimentExecutionLabel(execution)}</p>}
          <Link className="text-sm text-brand underline" to={researchRecordPath(planPath, "experiments")}>View experiment execution and scores</Link>
        </section>}
        {Boolean(run.data?.workspace_checks?.length) && <section className="studio-panel studio-content grid min-w-0 gap-2" aria-label="Workspace development checks">
        <h2 className="studio-heading">Workspace development checks</h2>
        <p className="text-sm text-muted">These checks run without evaluation data. They are not experiment scores.</p>
        <ul aria-label="Recorded development checks" className="divide-y divide-line border-y border-line">{run.data?.workspace_checks?.map(check => <li key={check.job_id} className="flex min-w-0 flex-wrap justify-between gap-x-3 gap-y-1 py-2 text-sm">
          <span>{check.operation === "python_syntax" ? "Python syntax" : "Development tests"}: <strong>{check.outcome?.replaceAll("_", " ") ?? check.status}</strong></span>
          <code className="break-all text-xs text-muted" title={check.version_sha256}>Version {check.version_sha256.slice(0, 12)}</code>
        </li>)}</ul>
      </section>}<SandboxRecords attempts={run.data?.sandbox_attempts}
        refresh={canRunPlan ? () => { void run.refetch(); } : undefined} refreshing={run.isFetching}
        download={attemptId => downloadSandboxArtifact.mutate(attemptId)} downloading={downloadSandboxArtifact.isPending}
        campaignPath={plan.linked_campaign_id ? `${project}/c/${encodeURIComponent(plan.linked_campaign_id)}` : undefined} />
        {downloadSandboxArtifact.error && <ProblemNotice error={downloadSandboxArtifact.error} />}</>}
      {view === "agents" && (staticReview ? <div className="grid gap-3">
        <StaticSpecialists assignments={development?.specialists} followUp={currentRun?.specialist_followup} />
        {canRevise && discoveredTests && <div>
          <Button disabled={revise.isPending} onClick={() => revise.mutate({ objective: plan.objective, adoptSpecialistScope: true })}>
            {revise.isPending ? "Saving revision…" : "Use discovered tests in a new revision"}
          </Button>
        </div>}
        {revisionDraft === null && revise.error && <ProblemNotice error={revise.error} />}
      </div>
      : objectiveReview ? <ResearchAgentActivity study={study} run={currentRun} recordId={recordId} path={planPath} /> : specialist ? <section className={`${panel} grid gap-3`}>
        <h2 className="flex items-center gap-2 text-lg font-semibold"><Bot size={18} aria-hidden /> Research specialists</h2>
        <p>{text(specialist.role)}</p><p className="text-sm text-muted">{text(specialist.trigger)}</p>
        <div><Button onClick={() => setInspecting(true)}>Inspect specialist evidence</Button></div>
        <Dialog open={inspecting} title={text(specialist.role) ?? "Specialist receipt"} onClose={() => setInspecting(false)}>
          <p className="mb-2 text-sm">{text(specialist.recommendation)}</p>
          <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-all text-xs">{JSON.stringify(specialist, null, 2)}</pre>
        </Dialog>
      </section> : <Notice tone="info">No specialist evidence has been recorded for this plan.</Notice>)}
      {view === "resources" && (objectiveReview ? <>
        {!recordId && <ObjectiveResourceReadiness plan={plan} study={study} />}
        <ObjectiveEvidence study={study} recordId={recordId} path={planPath} />
      </> : <section className={`${panel} grid gap-3`}>
        <h2 className="text-lg font-semibold">Research evidence and inputs</h2>
        {plan.snapshot_id && <p className="break-all text-sm">Repository snapshot · <code>{plan.snapshot_id}</code></p>}
        {plan.fixture_sha256 && <p className="break-all text-sm">Bundled fixture SHA-256 · <code>{plan.fixture_sha256}</code></p>}
        {plan.adopted_specialist_sha256 && <p className="break-all text-sm">Prior specialist receipt SHA-256 · <code>{plan.adopted_specialist_sha256}</code></p>}
        {plan.findings.length > 0 && <ul className="ml-5 list-disc space-y-2 text-sm text-muted">{plan.findings.map(item => <li key={item}>{item}</li>)}</ul>}
        {!plan.snapshot_id && !plan.fixture_sha256 && !plan.findings.length &&
          <p className="text-sm text-muted">No resources have been attached to this plan.</p>}
      </section>)}
      {view === "code" && <div className="grid gap-4">
        {(studyReport || verifiedPatch || hasComputationReport) && <section className="studio-panel studio-content flex flex-wrap items-center justify-between gap-3">
          <div><h2 className="studio-heading">Research deliverables</h2><p className="text-sm text-muted">Downloads are scoped to this plan revision.</p></div>
          <div className="flex flex-wrap gap-2">
            {studyReport && <Button disabled={downloadObjective.isPending} onClick={() => downloadObjective.mutate()}><Download size={15} aria-hidden /> Research report</Button>}
            {verifiedPatch && <Button disabled={downloadPatch.isPending} onClick={() => downloadPatch.mutate()}><Download size={15} aria-hidden /> Verified patch</Button>}
            {hasComputationReport && currentRun?.computation_report_ready && <Button disabled={downloadComputation.isPending}
              onClick={() => downloadComputation.mutate()}><Download size={15} aria-hidden /> Computation report</Button>}
            {hasComputationReport && !currentRun?.computation_report_ready && <Button disabled={run.isFetching} onClick={() => void run.refetch()}>Refresh report status</Button>}
          </div>
          {hasComputationReport && !currentRun?.computation_report_ready && <p role="status" className="text-sm text-muted">The report is awaiting publication.</p>}
          {downloadPatch.error && <ProblemNotice error={downloadPatch.error} />}
          {downloadComputation.error && <ProblemNotice error={downloadComputation.error} />}
        </section>}
        {(canControl ?? canApprove) && !archived && currentRun?.control_state !== "cancelled" &&
          currentRun?.investigation.status === "succeeded" && records(study?.experimental_workspaces).some(version =>
            /^[a-f0-9]{64}$/.test(text(version.version_sha256) ?? "") &&
            text(version.entrypoint)?.endsWith(".py") &&
            records(version.files).every(file => file.kind === "test" ||
              (file.kind === "source" && text(file.path)?.endsWith(".py")))) &&
          <section className="studio-panel studio-content grid gap-3" aria-label="Generated reference proposals">
            <h2 className="studio-heading">Reusable reference implementations</h2>
            <p className="text-sm text-muted">Save a generated Python workspace as a reference proposal for a subsequent plan.
              Publication is not execution or evaluator approval. Select a compatible reference in the next plan and request independent review.</p>
            {records(study?.experimental_workspaces).map(version => {
              const digest = text(version.version_sha256);
              if (!digest || !/^[a-f0-9]{64}$/.test(digest) || !text(version.entrypoint)?.endsWith(".py") ||
                  !records(version.files).every(file => file.kind === "test" ||
                    (file.kind === "source" && text(file.path)?.endsWith(".py")))) return null;
              return <div key={digest} className="flex flex-wrap items-center justify-between gap-2">
                <span>{text(version.title) ?? "Generated Python workspace"} · <code>{digest.slice(0, 12)}</code></span>
                <Button disabled={publishReference.isPending} onClick={() => publishReference.mutate(digest)}>Save as reference proposal</Button>
              </div>;
            })}
            {publishReference.data && <p role="status" className="text-sm text-positive">
              Reference proposal saved. It remains subject to independent review.</p>}
            {publishReference.error instanceof ApiError && publishReference.error.status === 403 &&
              ["LAB_SCOPE_DENIED", "LAB_ACTION_DISABLED"].includes(publishReference.error.code)
              ? <Notice tone="failure">Saving reference proposals is not enabled in this local setup. Your generated workspace is unchanged. You can still inspect its files under Outputs.</Notice>
              : publishReference.error && <ProblemNotice error={publishReference.error} />}
          </section>}
        {objectiveReview
          ? <ResearchOutputs key={recordId ?? "versions"} study={study} run={sourceOnlyReview && currentRun ? { ...currentRun, restricted_execution: undefined } : currentRun}
              recordId={recordId} path={planPath} researchOnly={researchOnly} reportAvailable={Boolean(studyReport)} />
          : (plan.generate_workspace || records(study?.experimental_workspaces).length > 0) &&
              <ExperimentalCode key={recordId ?? "versions"} study={study} recordId={recordId} />}
        {(plan.scope.length > 0 || (!researchOnly && !plan.generate_workspace)) && <CodePanel scope={scope} plan={plan} />}
        {verifiedPatch && text(patch?.diff) && <section className={panel}>
          <h2 className="mb-2 text-lg font-semibold">Verified fixture difference</h2>
          <pre tabIndex={0} aria-label="Unified diff" className="max-h-96 overflow-auto rounded-md border border-line bg-bg p-3 text-xs">
            {text(patch?.diff)?.split("\n").map((line, i) => <span key={i}
              className={line.startsWith("+") ? "text-positive" : line.startsWith("-") ? "text-failure" : undefined}>{line}{"\n"}</span>)}
          </pre>
        </section>}
      </div>}
      {view === "findings" && staticReview && <section className={`${panel} grid gap-3`}>
        <h2 className="text-lg font-semibold">Static research findings</h2>
        {texts(currentRun?.investigation.evidence?.findings).length > 0 ? <ul className="grid gap-2 text-sm">
          {texts(currentRun?.investigation.evidence?.findings).map(finding => <li key={finding}>{finding}</li>)}
        </ul> : <p className="text-sm text-muted">No scope findings have been published.</p>}
        {records(currentRun?.investigation.evidence?.proposed_inputs).length > 0 && <details className="text-sm">
          <summary className="cursor-pointer font-medium">Proposed experiment inputs</summary>
          <ul className="mt-2 grid gap-2">{records(currentRun?.investigation.evidence?.proposed_inputs).map(item =>
            <li key={text(item.path)} className="grid gap-1 break-all"><code>{text(item.path)}</code>
              <code className="text-xs text-muted">SHA-256 · {text(item.sha256)}</code></li>)}</ul>
        </details>}
        {text(development?.limitation) && <p className="text-sm text-muted">{text(development?.limitation)}</p>}
        {currentRun?.experiment.status === "succeeded" && <Link className="text-sm text-brand underline"
          to={`${researchPath(scope, plan.id)}?view=experiments`}>Open dependency evidence</Link>}
      </section>}
      {view === "findings" && objectiveReview && <ResearchSynthesis study={study} />}
      {view === "findings" && objectiveReview && <section className={`${panel} grid gap-3`}>
        <header className="grid min-w-0 gap-1">
          <p className="studio-kicker">Research notebook · Findings</p>
          <h2 className="studio-heading">{study ? "What the research found" : "Project evidence"}</h2>
        </header>
        {study && <div className="grid gap-2">
          {!researchOnly && <div className="grid min-w-0 gap-1 border-l-2 border-line pl-3">
            <h3 className="text-base font-semibold">{decisionConfirmed(selection) ? "Separately confirmed result" :
              hasMeasuredHistory ? "Independent result recorded" : "No independent result recorded"}</h3>
            <p className="max-w-prose text-sm text-muted">{decisionConfirmed(selection)
              ? "Confirmed on the supplied cohorts: " + (text(selection?.selected_approach) ?? "Selected candidate") : hasMeasuredHistory
              ? "Independent development results are recorded. They do not establish separate confirmation."
              : "The findings below are evidence and proposals, not proof that an approach performed better."}</p>
            {selection?.status === "no_qualifying_candidate" && <p className="text-sm">
              {hasMeasuredHistory ? "Recommendation: retain the baseline for the tested workload." :
                "Research recommendation: retain the baseline. No independent comparison was verified."}
            </p>}
            {(hasMeasuredHistory || decisionConfirmed(selection)) && <Link className="w-fit text-sm text-brand underline"
              to={researchRecordPath(planPath, "experiments")}>View measured comparison</Link>}
          </div>}
          <dl aria-label="Findings coverage" className="grid grid-cols-2 gap-3 border-y border-line py-2">
            {([
              ["Proposed hypotheses", records(study.hypotheses).length],
              ["Recorded source receipts", sources.length],
            ] as const).map(([label, value]) => <div key={label} className="min-w-0">
              <dt className="text-xs text-muted">{label}</dt><dd className="text-lg font-semibold tabular-nums">{value}</dd>
            </div>)}
          </dl>
          {(texts(study.resource_gaps).length > 0 || texts(study.limitations).length > 0) && <section aria-label="Remaining uncertainties" className="grid min-w-0 gap-1">
            <h3 className="studio-kicker">Remaining uncertainties</h3>
            <ul className="ml-4 grid list-disc gap-1 break-words text-sm text-muted">
              {texts(study.resource_gaps).map((item, index) => <li key={"gap-" + index}>{item}</li>)}
              {texts(study.limitations).map((item, index) => <li key={"limit-" + index}>{item}</li>)}
            </ul>
          </section>}
        </div>}
        <p className="text-sm">{text(currentRun?.investigation.evidence?.observation) ?? "Project evidence will appear after the review."}</p>
        {records(currentRun?.investigation.evidence?.references).map(ref => {
          const id = text(ref.plan_id);
          return id && <p key={id} className="text-sm"><Link className="text-brand underline" to={researchPath(scope, id)}>{text(ref.objective)}</Link>
            {" · "}{text(ref.outcome)?.replaceAll("_", " ")}</p>;
        })}
        {text(currentRun?.experiment.evidence?.observation) && (researchOnly
          ? <details className="study-disclosure text-sm"><summary>Criteria review record</summary>
              <p>{text(currentRun?.experiment.evidence?.observation)}</p>
            </details>
          : <p className="text-sm">{text(currentRun?.experiment.evidence?.observation)}</p>)}
        {study && <>
          {studyReport && <div><Button disabled={downloadObjective.isPending}
            onClick={() => downloadObjective.mutate()}>{downloadObjective.isPending ? "Downloading…" : "Download research evidence"}</Button></div>}
          {downloadObjective.error && <ProblemNotice error={downloadObjective.error} />}
          {records(study.specialist_failures).map((failure, index) => <p key={index} className="text-sm text-muted">
            {text(failure.role)} could not finish. Completed results are shown below.
          </p>)}
          <p className="text-sm">{text(record(study.proposal)?.interpretation)}</p>
          {showCitations && <>
            <h3 className="studio-kicker border-t border-line pt-3">Evidence and citation coverage</h3>
            <p className="text-sm text-muted">{sources.length} source receipts · {citedClaims.filter(claim => claim.quote_matched === true).length} quotations matched source text.</p>
            <Link className="text-sm text-brand underline" to={`${researchPath(scope, plan.id)}?view=resources`}>Inspect sources and citations</Link>
          </>}
          {(records(study.hypotheses).length > 0 || approaches.length > 0) &&
            <h3 className="studio-kicker border-t border-line pt-3">{researchOnly ? "Proposed arguments and checks" : "Unverified hypotheses and proposed experiments"}</h3>}
          {records(study.hypotheses).map((item, index) => <details key={index} className="study-disclosure rounded-xl bg-bg p-4 text-sm" open={(!researchOnly && index === 0) || undefined}>
            <summary>{text(item.title)}</summary><p>{text(item.hypothesis)}</p>
            {text(item.proposed_test) && <p>{researchOnly ? "Suggested check" : "Proposed test"} · {text(item.proposed_test)}</p>}
            {!researchOnly && <p className="text-muted">Proposal {index + 1} · {count(item.matching_quotes) === undefined ? "Quotation count not recorded" : count(item.matching_quotes) + " matched quotations"} · {item.measurable ? "Candidate specified" : "No candidate specified in the proposal"}</p>}
            {texts(item.variant_titles).length > 0 && <p className="text-muted">Related proposals · {texts(item.variant_titles).join(", ")}</p>}
          </details>)}
          {!records(study.hypotheses).length &&
          records(study.specialists).flatMap(specialist => records(specialist.approaches).map((approach, index) =>
            <details key={`${text(specialist.id)}-${index}`} className="border-t border-line pt-2">
              <summary className="cursor-pointer font-medium">{text(approach.title)}</summary>
              <p className="text-sm">{text(approach.hypothesis)}</p>
              {text(approach.proposed_test) && <p className="text-sm text-muted">{researchOnly ? "Suggested check" : "Proposed test"} · {text(approach.proposed_test)}</p>}
              {text(approach.decision_expression) && <pre className="overflow-auto whitespace-pre-wrap rounded bg-bg p-3 text-xs">{text(approach.decision_expression)}</pre>}
              {text(approach.prototype) && <>
                <pre className="max-h-72 overflow-auto whitespace-pre-wrap rounded bg-bg p-3 text-xs">{text(approach.prototype)}</pre>
                <p className="break-all text-xs text-muted">Prototype SHA-256 · {text(approach.prototype_sha256)}</p>
              </>}
            </details>))}
          {(reviewChecks.length > 0 || selection) && <h3 className="studio-kicker border-t border-line pt-3">Evaluation record</h3>}
          {selection && !hasMeasuredHistory && !decisionConfirmed(selection) && <Link className="text-sm text-brand underline"
            to={researchRecordPath(planPath, "experiments")}>Inspect evaluation record</Link>}
          {records(study.citation_audit).filter(item => ["no_development_gain", "invalid_feature", "invalid_expression", "missing_recipe"].includes(text(record(item.experiment)?.status) ?? "")).map((item, index) => <p key={index} className="text-sm">Unsuccessful approach · {text(item.approach)}</p>)}
          {reviewChecks.map((item, index) => <details key={index} className="text-sm">
            <summary className="cursor-pointer">{text(item.approach)} · {count(item.matching_quotes)} matched quotations</summary>
            {records(item.claims).map((claim, claimIndex) => <p key={claimIndex} className="py-1">
              {claim.quote_matched === true ? "Quote found" : "Quote unverified"} · {text(claim.claim)}
              {sourceTitles.has(claim.evidence_id) ? <Link className="block w-fit max-w-full text-brand underline [overflow-wrap:anywhere]"
                to={researchRecordPath(planPath, "resources", text(claim.evidence_id))}>
                Inspect source: {sourceTitles.get(claim.evidence_id)}
              </Link> : <span className="block text-muted">No linked source receipt</span>}
            </p>)}
          </details>)}
          {text(record(study.adaptive_decision)?.reason) && <p className="text-sm">{text(record(study.adaptive_decision)?.reason)}</p>}
        </>}
      </section>}
      {view === "findings" && !staticReview && !objectiveReview && <section className={`${panel} grid gap-3`}>
        <h2 className="text-lg font-semibold">Research findings</h2>
        {confirmation?.accepted === true
          ? <p>{computation ? `On separate confirmation inputs, the candidate preserved output and reduced median batch time from ${count(confirmation.baseline_ns)} ns to ${count(confirmation.selected_ns)} ns.`
            : `The selected candidate preserved output on separate fixture inputs and reduced ${evidence?.metric === "rule_parser_calls" ? "rule parser" : "catalog"} calls from ${count(confirmation.baseline_calls)} to ${count(confirmation.selected_calls)}.`}</p>
          : <p className="text-sm text-muted">{currentRun?.confirmation?.status === "failed"
            ? "Independent confirmation failed. No patch recommendation is available."
            : development?.status === "baseline_mismatch" ? "The baseline diverged from the original behavior. Candidate evaluation stopped."
            : currentRun?.adaptive_followup?.status === "failed" ? "The follow-up experiment failed. No candidate could proceed."
            : evidence?.status === "no_qualifying_candidate" ? "No development candidate qualified for independent confirmation."
            : confirmation || (development && !currentRun?.confirmation_required) ? "The evaluator recorded no confirmed improvement."
            : "No confirmed experiment findings have been published."}</p>}
        {text(evidence?.limitation) && <p className="text-sm text-muted">{text(evidence?.limitation)}</p>}
        {verifiedPatch ? <div className="grid gap-2 border-t border-line pt-3">
          <h3 className="font-semibold">Recommended fixture patch</h3>
          <p className="text-sm text-muted">The exact patched source passed {count(patch?.cases)} caller checks. The original source was unchanged.</p>
          <div className="flex flex-wrap gap-2">
            <Link className={buttonClass()} to={`${researchPath(scope, plan.id)}?view=code`}>Inspect the difference</Link>
            <Button variant="primary" disabled={downloadPatch.isPending} onClick={() => downloadPatch.mutate()}>
              {downloadPatch.isPending ? "Verifying download…" : "Download patch"}
            </Button>
          </div>
          {downloadPatch.error && <ProblemNotice error={downloadPatch.error} />}
        </div> : !computation && <p className="text-sm text-muted">No verified patch is available for this plan.</p>}
        {hasComputationReport && currentRun?.computation_report_ready && <div><Button disabled={downloadComputation.isPending} onClick={() => downloadComputation.mutate()}>
          Download computation report
        </Button></div>}
        {hasComputationReport && !currentRun?.computation_report_ready && <div className="grid gap-2">
          <p role="status" className="text-sm text-muted">The report is awaiting publication.</p>
          <div><Button disabled={run.isFetching} onClick={() => void run.refetch()}>Refresh report status</Button></div>
        </div>}
        {downloadComputation.error && <ProblemNotice error={downloadComputation.error} />}
        {evidence && <details className="text-sm"><summary className="cursor-pointer py-2 font-medium">Evaluator receipt</summary>
          <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-all rounded bg-bg p-3 text-xs">{JSON.stringify(evidence, null, 2)}</pre>
        </details>}
      </section>}
    </>}
    </Tabs>
  </div>;
}
