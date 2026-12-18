import { useState, type Dispatch, type SetStateAction } from "react";
import { ArrowRight, Box, ChevronRight, CircleAlert, FlaskConical, RefreshCw } from "lucide-react";
import { Chip } from "../../components/ui/Status";
import { Button, buttonClass } from "../../components/ui/Button";
import { Dialog } from "../../components/ui/Dialog";
import { Input } from "../../components/ui/Input";
import { Link, navigate } from "../../lib/router";
import type { ResearchSandboxAttempt, RestrictedResearchExecution } from "../../lib/research";
import { decisionConfirmed, decisionMeasurement, experimentExecutionLabel, hasIndependentExperimentResult, objectiveSources, record, records, text } from "./ObjectiveRunViews";

type Receipt = Record<string, unknown>;

const statuses: Record<string, string> = {
  development_gain: "Development gain",
  no_development_gain: "No development gain",
  invalid_feature: "Rejected · unknown feature",
  invalid_expression: "Rejected · invalid expression",
  missing_recipe: "No runnable candidate",
};

export function studyApproaches(study: Receipt | null, execution?: RestrictedResearchExecution | null, scoredVersions?: ReadonlySet<string>) {
  const audits = records(study?.citation_audit);
  const versions = records(study?.experimental_workspaces);
  return records(study?.specialists).flatMap(agent => {
    const agentId = text(agent.id);
    if (!agentId) return [];
    const approaches = records(agent.approaches);
    const agentAudits = audits.filter(item => item.specialist_id === agentId);
    const ordered = approaches.length === agentAudits.length &&
      approaches.every((approach, index) => text(approach.title) && approach.title === agentAudits[index]?.approach);
    return approaches.map((approach, index) => {
      const title = text(approach.title);
      const audit = ordered ? agentAudits[index] : undefined;
      const experiment = record(audit?.experiment);
      const status = text(experiment?.status);
      const version = index === 0 ? versions.find(item => item.specialist_id === agentId && item.title === title) : undefined;
      const versionSha = text(version?.version_sha256);
      const live = versionSha && execution?.workspace_version_sha256 === versionSha ? execution : undefined;
      const independentlyScored = (versionSha !== undefined && scoredVersions?.has(versionSha) === true) ||
        (live !== undefined && hasIndependentExperimentResult(live));
      return {
        id: `${agentId}:${index + 1}`, agentId, title: title ?? "Untitled approach", approach, audit,
        experiment, independentlyScored, measurement: audit?.experiment_executed === true && (status === "development_gain" || status === "no_development_gain")
          ? decisionMeasurement(experiment) : undefined,
        version: versionSha,
        status: independentlyScored ? "Independent evaluation recorded" : live ? experimentExecutionLabel(live) :
          statuses[status ?? ""] ?? (experiment ? "Evaluation status unavailable" : version ? "Code generated" : "Proposed"),
      };
    });
  });
}

type Approach = ReturnType<typeof studyApproaches>[number];
const number = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 });
const signedPoints = (value: number) => `${value > 0 ? "+" : ""}${number.format(value)} pp`;
const fraction = (correct: number, size: number) => `${correct}/${size}`;

export function researchRecordPath(path: string, view: string, id?: string) {
  const params = new URLSearchParams({ view });
  if (id) params.set("record", id);
  return `${path}?${params}`;
}

function ApproachesTable({ rows, path, selected, toggle }: {
  rows: Approach[]; path: string; selected?: string[]; toggle?: (id: string) => void;
}) {
  if (!rows.length) return <p className="studio-empty">No approaches match this view.</p>;
  const decisionScores = rows.some(item => item.measurement);
  return <div className="table-scroll" tabIndex={0} role="region" aria-label="Experimental approaches table">
    <table className="studio-table">
      <thead><tr>
        {selected && <th scope="col">Compare</th>}
        <th scope="col">Approach</th><th scope="col">Evaluation</th><th scope="col">{decisionScores ? "Correct cases" : "Measurement"}</th>
        {decisionScores && <th scope="col">Change vs. baseline</th>}
      </tr></thead>
      <tbody>{rows.map(item => <tr key={item.id}>
        {selected && <td><input type="checkbox" aria-label={`Compare ${item.title}`} checked={selected.includes(item.id)}
          disabled={selected.length === 4 && !selected.includes(item.id)} onChange={() => toggle?.(item.id)} /></td>}
        <th scope="row"><Link to={researchRecordPath(path, "experiments", item.id)}>{item.title}</Link></th>
        <td><span className={item.measurement?.difference && item.measurement.difference > 0 ? "text-positive" : undefined}>{item.status}</span></td>
        <td>{item.measurement ? fraction(item.measurement.candidate, item.measurement.size) : item.independentlyScored ? <Link to={researchRecordPath(path, "experiments")}>See iteration history</Link> : "Not measured"}</td>
        {decisionScores && <td>{item.measurement ? signedPoints(item.measurement.difference) : "—"}</td>}
      </tr>)}</tbody>
    </table>
  </div>;
}

function SplitReceipts({ selection }: { selection?: Receipt }) {
  return <>{(["validation", "holdout"] as const).map(split => {
    const receipt = record(selection?.[split]);
    const result = decisionMeasurement(receipt);
    if (!result) return null;
    return <div key={split} className="studio-inset">
      <h3 className="font-semibold capitalize">{split} cohort</h3>
      <p>Baseline {fraction(result.baseline, result.size)} · Candidate {fraction(result.candidate, result.size)} · {signedPoints(result.difference)}</p>
      {result.cohort && <details className="mt-2 text-xs text-muted"><summary className="cursor-pointer">Cohort fingerprint</summary>
        <p className="break-all">SHA-256 {result.cohort}</p></details>}
    </div>;
  })}</>;
}

export function ExperimentLaboratory({ study, execution, scoredVersions, path, recordId, selected, setSelected }: {
  study: Receipt | null; execution?: RestrictedResearchExecution | null; scoredVersions?: ReadonlySet<string>; path: string; recordId?: string;
  selected: string[]; setSelected: Dispatch<SetStateAction<string[]>>;
}) {
  const all = studyApproaches(study, execution, scoredVersions);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("all");
  const [comparing, setComparing] = useState(false);
  const [page, setPage] = useState(0);
  const selection = record(study?.experiment_selection);
  const developmentCount = all.filter(item => item.measurement).length;
  const visible = all.filter(item => {
    const measured = Boolean(item.measurement) || item.independentlyScored;
    return item.title.toLowerCase().includes(query.trim().toLowerCase()) &&
      (filter === "all" || (filter === "measured" ? measured : !measured));
  });
  const candidates = all.filter(item => selected.includes(item.id));
  const pageSize = 30;
  const currentPage = Math.min(page, Math.max(0, Math.ceil(visible.length / pageSize) - 1));
  const firstMeasurement = candidates[0]?.measurement;
  const comparable = Boolean(firstMeasurement?.cohort) && candidates.every(({ measurement }) =>
    measurement?.cohort === firstMeasurement?.cohort && measurement?.size === firstMeasurement?.size &&
    measurement?.baseline === firstMeasurement?.baseline);
  const investigationBlocked = (!execution || execution.status === "blocked") && study?.execution_status === "blocked";
  const executionGaps = investigationBlocked && Array.isArray(study?.resource_gaps)
    ? study.resource_gaps.filter((item): item is string => typeof item === "string" && item.trim().length > 0)
    : [];
  const inspected = all.find(item => item.id === recordId);
  const sourceIds = new Set(objectiveSources(study).map(source => source.id));
  const isFinalist = Boolean(selection?.candidate_sha256) && selection?.selected_approach === inspected?.title &&
    selection?.candidate_sha256 === inspected?.experiment?.candidate_sha256 &&
    Boolean(inspected?.measurement?.cohort) && inspected?.measurement?.cohort === selection?.cohort_sha256;
  return <section className="grid gap-4">
    <header className="flex flex-wrap items-center gap-3">
      <span className="icon-tile"><FlaskConical size={19} aria-hidden /></span>
      <div className="min-w-0 flex-1 basis-60">
        <h2 className="studio-heading">Experiment laboratory</h2>
        {all.length > 0 && <p className="text-sm text-muted">{all.length === 1 ? "Open the approach to inspect the evidence." :
          "Open an approach to see its evidence, or select two to four to compare."}</p>}
      </div>
      {developmentCount > 0 && <Chip tone="neutral">{developmentCount} development {developmentCount === 1 ? "comparison" : "comparisons"}</Chip>}
    </header>
    {investigationBlocked && <section className="studio-panel studio-content" aria-label="Execution status">
      <h3 className="flex items-center gap-2 font-semibold"><CircleAlert className="text-warning" size={18} aria-hidden />Experiment execution blocked</h3>
      {!executionGaps.length && <p className="text-sm text-muted">Open the sandbox records to check what prevented execution.</p>}
      {executionGaps.length > 0 && <ul className="list-disc space-y-1 pl-5 text-sm">
        {executionGaps.map((gap, index) => <li key={index}>{gap}</li>)}
      </ul>}
      <Link className="text-sm text-brand underline" to={researchRecordPath(path, "sandboxes")}>Inspect sandbox records</Link>
    </section>}
    {all.length === 0 ? <section aria-label="Candidate approaches" className="surface-card p-5">
      <h3 className="font-semibold">No candidate approaches recorded</h3>
      <p className="mt-1 text-sm text-muted">When researchers propose an approach, you’ll see its hypothesis and test here.</p>
    </section> : <div className="studio-panel">
      <div className="studio-toolbar">
        <Input aria-label="Find approaches" placeholder="Find approaches…" value={query} onChange={event => { setQuery(event.target.value); setPage(0); }} />
        <select aria-label="Evaluation filter" className="studio-select" value={filter} onChange={event => { setFilter(event.target.value); setPage(0); }}>
          <option value="all">All approaches</option><option value="measured">Measured</option><option value="unmeasured">Unmeasured</option>
        </select>
        <Button variant={candidates.length >= 2 ? "primary" : "default"} disabled={candidates.length < 2} onClick={() => setComparing(true)}>Compare{candidates.length ? ` (${candidates.length})` : ""}</Button>
        {candidates.length > 0 && <Button variant="ghost" onClick={() => setSelected([])}>Clear selection</Button>}
      </div>
      <ApproachesTable rows={visible.slice(currentPage * pageSize, (currentPage + 1) * pageSize)} path={path} selected={selected} toggle={id => setSelected(items =>
        items.includes(id) ? items.filter(item => item !== id) : items.length < 4 ? [...items, id] : items)} />
      {visible.length > pageSize && <div className="studio-toolbar">
        <span className="grow text-sm text-muted">{currentPage * pageSize + 1}–{Math.min((currentPage + 1) * pageSize, visible.length)} of {visible.length}</span>
        <Button disabled={currentPage === 0} onClick={() => setPage(currentPage - 1)}>Previous</Button>
        <Button disabled={(currentPage + 1) * pageSize >= visible.length} onClick={() => setPage(currentPage + 1)}>Next</Button>
      </div>}
    </div>}
    {selection && <section className="studio-panel studio-content">
      <h3 className="font-semibold">Recorded selection</h3>
      <p>{decisionConfirmed(selection) ? "Improvement recorded on the supplied validation and holdout cohorts." :
        selection.status === "no_qualifying_candidate" ? "Retain the baseline for this workload." : "Development result recorded. Confirmation remains pending."}
        {text(selection.selected_approach) && ` · ${text(selection.selected_approach)}`}</p>
      <SplitReceipts selection={selection} />
    </section>}
    <Dialog open={Boolean(recordId)} wide title={inspected?.title ?? "Approach unavailable"}
      onClose={() => { if (recordId) navigate(researchRecordPath(path, "experiments")); }}>
      {inspected ? <div className="grid gap-3 text-sm">
        <p className="text-muted">{inspected.status}</p>
        <p>{text(inspected.approach.hypothesis)}</p>
        {text(inspected.approach.proposed_test) && <div><h3 className="font-semibold">Proposed test</h3><p>{text(inspected.approach.proposed_test)}</p></div>}
        {inspected.measurement ? <div className="studio-inset">
          <h3 className="font-semibold">Development cohort · correct cases</h3>
          <p>Baseline {fraction(inspected.measurement.baseline, inspected.measurement.size)} · Candidate {fraction(inspected.measurement.candidate, inspected.measurement.size)} · {signedPoints(inspected.measurement.difference)}</p>
          <p className="text-xs text-muted">{inspected.measurement.relative === undefined ? "Relative change is undefined for a zero baseline." :
            `Relative change ${number.format(inspected.measurement.relative)}%`}</p>
          {(inspected.measurement.cohort || text(inspected.experiment?.candidate_sha256)) && <details className="mt-2 text-xs text-muted">
            <summary className="cursor-pointer">Measurement fingerprints</summary>
            {inspected.measurement.cohort && <p className="break-all">Cohort SHA-256 {inspected.measurement.cohort}</p>}
            {text(inspected.experiment?.candidate_sha256) && <p className="break-all">Candidate SHA-256 {text(inspected.experiment?.candidate_sha256)}</p>}
          </details>}
        </div> : <p>{inspected.independentlyScored ? "See the experiment iteration history for the independent score." : "No measurement was recorded for this approach."}</p>}
        {isFinalist && <SplitReceipts selection={selection} />}
        <div className="flex flex-wrap gap-3">
          <Link className="text-brand underline" to={researchRecordPath(path, "agents", inspected.agentId)}>Inspect specialist</Link>
          {inspected.version && <Link className="text-brand underline" to={researchRecordPath(path, "code", inspected.version)}>Inspect workspace version</Link>}
        </div>
        {text(inspected.approach.prototype) && <details><summary className="cursor-pointer font-semibold">Proposed prototype source</summary>
          <pre tabIndex={0} className="max-h-72 overflow-auto rounded bg-bg p-3 text-xs">{text(inspected.approach.prototype)}</pre>
          {text(inspected.approach.prototype_sha256) && <p className="break-all text-xs text-muted">SHA-256 {text(inspected.approach.prototype_sha256)}</p>}
        </details>}
        {records(inspected.audit?.claims).map((claim, index) => <div className="studio-inset" key={index}>
          <p>{text(claim.claim)} · {claim.quote_matched === true ? "Quote matched" : "Quote unverified"}</p>
          {sourceIds.has(claim.evidence_id) && <Link className="text-brand underline" to={researchRecordPath(path, "resources", text(claim.evidence_id))}>Open source receipt</Link>}
        </div>)}
      </div> : <p>This approach is not in the recorded results for this research context.</p>}
    </Dialog>
    <Dialog open={comparing} wide title="Compare approaches" onClose={() => setComparing(false)}>
      <p className="mb-3 text-sm text-muted">{comparable ? "Development results on the same recorded cohort." :
        "These results do not share the same recorded cohort, case count and baseline. Read them separately."}</p>
      <ApproachesTable rows={candidates} path={path} />
    </Dialog>
  </section>;
}

export function ResearchOutcome({ study, execution, scoredVersions, path, state, nextAction, researchOnly, independentMeasurement = false, awaitingAdmission = false }: {
  study: Receipt | null; execution?: RestrictedResearchExecution | null; scoredVersions?: ReadonlySet<string>;
  path: string; state: string; nextAction: string; researchOnly: boolean; independentMeasurement?: boolean; awaitingAdmission?: boolean;
}) {
  const approaches = studyApproaches(study, execution, scoredVersions);
  const workspaceCount = records(study?.experimental_workspaces).length;
  const measured = approaches.filter(item => item.measurement);
  const sources = objectiveSources(study);
  const selection = record(study?.experiment_selection);
  const finalist = measured.find(item => Boolean(selection?.candidate_sha256) &&
    item.experiment?.candidate_sha256 === selection?.candidate_sha256 && item.title === selection?.selected_approach &&
    Boolean(item.measurement?.cohort) && item.measurement?.cohort === selection?.cohort_sha256);
  const result = finalist?.measurement;
  const headline = independentMeasurement ? "Sandbox results independently measured" : result ? `${signedPoints(result.difference)} on the development cohort` : measured.length ?
    "Development results recorded" : approaches.length ? `${approaches.length} approach${approaches.length === 1 ? "" : "es"} proposed` : state;
  const confirmed = decisionConfirmed(selection);
  const description = independentMeasurement ?
    "The independent evaluator recorded a baseline comparison. See Experiment execution for the scores and receipts." :
    awaitingAdmission ? "Investigation is complete. Automatic experiment admission has not finished." : result ? `${finalist.title} moved from ${fraction(result.baseline, result.size)} to ${fraction(result.candidate, result.size)} correct cases. ${confirmed ?
    "Improvement was also recorded on the supplied validation and holdout cohorts." :
    selection?.status === "no_qualifying_candidate" ? "The candidate did not pass confirmation." : "Confirmation remains pending."}` :
    measured.length ? "No qualifying candidate has been selected for this workload." : study ? `${researchOnly ? "Experiment execution was outside this study’s scope." : "No experimental result was measured."} ${sources.length ? `${sources.length} source receipt${sources.length === 1 ? "" : "s"} recorded.` : "No supporting source receipts were recorded."}` :
    state === "Investigation failed" ? "The investigation ended before it published findings." :
    "Recorded research, findings and measurements will appear here as they become available.";
  const bestPath = finalist ? researchRecordPath(path, "experiments", finalist.id) : researchRecordPath(path, "experiments");
  return <div className="grid gap-4">
    <section className="studio-panel">
      <div className={result ? "studio-outcome studio-outcome-comparison" : "studio-outcome"}>
        <div className="studio-content"><p className="studio-kicker">Research outcome</p>
          {headline !== state && <h2 className="studio-outcome-title">{headline}</h2>}<p className="max-w-[75ch] text-muted">{description}</p></div>
        {result && <div className="studio-content studio-bars">
          <h3 className="text-sm font-semibold">Selected vs baseline</h3>
          {([["Baseline", result.baseline], ["Selected candidate", result.candidate]] as const).map(([label, correct]) =>
            <div key={label}><p className="flex justify-between gap-2 text-xs"><span>{label}</span><strong>{fraction(correct, result.size)}</strong></p>
              <meter className="studio-meter mt-1" aria-label={`${label} correct cases`} min={0} max={result.size} value={correct} /></div>)}
          <Link className="text-xs text-brand underline" to={bestPath}>Inspect supporting measurement</Link>
        </div>}
      </div>
      <div className="studio-next"><ArrowRight className="shrink-0 text-brand" size={17} aria-hidden />
        <div className="grow"><p className="text-xs text-muted">Next research step</p><p>{nextAction}</p></div>
        <Link className={buttonClass()} to={researchRecordPath(path, "findings")}>Review findings</Link>
      </div>
    </section>
    {measured.length > 0 && <section aria-label="Overall improvements">
      <div className="mb-2"><h2 className="studio-heading">Overall improvements</h2><p className="text-sm text-muted">Comparisons on recorded evaluation inputs.</p></div>
      <div className="studio-panel studio-metrics">
        {result && <>
          <div><span>Development accuracy change</span><strong className={result.difference > 0 ? "text-positive" : undefined}>{signedPoints(result.difference)}</strong>
            <small>{result.relative === undefined ? "Relative change undefined" : `${number.format(result.relative)}% relative change`}</small>
            <Link to={bestPath}>Supporting measurement</Link></div>
          <div><span>Correct cases · selected candidate</span><strong>{fraction(result.candidate, result.size)}</strong>
            <small>Baseline {fraction(result.baseline, result.size)}</small></div>
        </>}
        <div><span>Development gains</span><strong>{measured.filter(item => (item.measurement?.difference ?? 0) > 0).length}/{measured.length}</strong>
          <Link to={researchRecordPath(path, "experiments")}>Review experiment outcomes</Link></div>
      </div>
    </section>}
    {(!researchOnly || measured.length > 0 || independentMeasurement || awaitingAdmission) &&
      (approaches.length > 0 || workspaceCount > 0 || independentMeasurement) && <div className="studio-overview-grid">
      {approaches.length > 0 && <section className="min-w-0">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h2 className="studio-heading">Experimental work <span className="ml-1 text-xs text-muted">{approaches.length}</span></h2>
          <Link className={buttonClass()} to={researchRecordPath(path, "experiments")}>Open laboratory <ChevronRight size={15} aria-hidden /></Link>
        </div>
        <div className="studio-panel"><ApproachesTable rows={approaches.slice(0, 6)} path={path} /></div>
      </section>}
      <section className="studio-panel studio-content">
        <h2 className="studio-heading">Execution inventory</h2>
        {[[approaches.length, "Recorded approaches", "experiments"], ...(independentMeasurement ? [] : [[measured.length, "Measured candidates", "experiments"]]),
          [workspaceCount, "Generated workspace versions", "code"]].map(([value, label, view]) =>
          <Link className="studio-inventory-row" key={label} to={researchRecordPath(path, String(view))}><strong>{value}</strong><span>{label}</span><ChevronRight size={14} aria-hidden /></Link>)}
        <Link className="studio-inventory-row" to={researchRecordPath(path, "sandboxes")}><Box size={17} aria-hidden /><span>Sandbox availability</span><ChevronRight size={14} aria-hidden /></Link>
      </section>
    </div>}
  </div>;
}

const sandboxStatuses = { queued: "Queued", running: "Running", reconciling: "Recovering",
  succeeded: "Completed", failed: "Failed", cancelled: "Cancelled" };
const sandboxErrors = { runtime_failure: "The fixture could not complete.",
  worker_interrupted: "The worker was interrupted and the guest was reclaimed.",
  deadline_exceeded: "The fixture exceeded its execution deadline." };

export function SandboxRecords({ campaignPath, attempts = [], refresh, refreshing, download, downloading }: {
  campaignPath?: string; attempts?: ResearchSandboxAttempt[]; refresh?: () => void; refreshing?: boolean;
  download?: (attemptId: string) => void; downloading?: boolean;
}) {
  return <section aria-label="Sandbox execution" className="studio-panel studio-content grid min-w-0 gap-4">
    <header className="flex min-w-0 flex-wrap items-start justify-between gap-3">
      <div className="flex min-w-0 items-center gap-3">
        <span className="icon-tile teal"><Box size={19} aria-hidden /></span>
        <div>
          <h2 className="studio-heading">Sandbox execution</h2>
          {attempts.length > 0 && <p className="max-w-prose text-sm text-muted">Open a test run to inspect its verification, resource use and logs.</p>}
        </div>
      </div>
      {refresh && <Button onClick={refresh} disabled={refreshing}><RefreshCw size={15} aria-hidden />{refreshing ? "Refreshing…" : "Refresh records"}</Button>}
    </header>
    <div className="grid min-w-0 gap-2">
      <h3 className="text-sm font-semibold">{attempts.length ? "Trusted fixture attempts" : "No fixture sandbox attempts"}</h3>
      {attempts.length ? <dl aria-label="Fixture execution counts" className="grid grid-cols-2 gap-2 py-2 sm:grid-cols-4">
        {([
          ["Recorded attempts", attempts.length],
          ["Queued or active", attempts.filter(item => ["queued", "running", "reconciling"].includes(item.status)).length],
          ["Execution completed", attempts.filter(item => item.status === "succeeded").length],
          ["Independently verified", attempts.filter(item => item.status === "succeeded" && item.receipt && item.independently_verified === true).length],
        ] as const).map(([label, value]) => <div key={label} className="min-w-0 rounded-xl bg-raised p-3">
          <dt className="text-xs text-muted">{label}</dt><dd className="mt-1 text-xl font-semibold tabular-nums">{value}</dd>
        </div>)}
      </dl> : <p className="text-sm text-muted">No fixture attempts are attached to this plan. Generated-code evaluations appear in Experiments once recorded.</p>}
      {campaignPath && <Link className="w-fit text-sm text-brand underline" to={campaignPath}>Inspect retrieval campaign attempts</Link>}
    </div>
    {attempts.length > 0 && <ol aria-label="Fixture attempt journal" className="min-w-0 divide-y divide-line border-y border-line">
      {attempts.map(attempt => {
        const updated = new Date(attempt.updated_at);
        const receipt = attempt.receipt;
        const measurements = receipt ? [
          ["CPU time", receipt.cpu_time_ns, 1e6, "ms"],
          ["Guest memory", receipt.memory_bytes, 1048576, "MiB"],
          ["Writable storage", receipt.upper_used_bytes, 1048576, "MiB"],
        ] as const : [];
        return <li key={attempt.id} className="min-w-0">
          <details className="min-w-0">
            <summary className="min-h-10 cursor-pointer break-words py-2 text-sm font-medium">
              <Chip tone={attempt.status === "succeeded" ? "positive" : attempt.status === "failed" ? "failure" :
                attempt.status === "cancelled" ? "neutral" : "brand"}>{sandboxStatuses[attempt.status]}</Chip>
              <span className="ml-2 text-xs text-muted">
                {receipt && attempt.status === "succeeded" ? (attempt.independently_verified == null ? "Verification pending" :
                  attempt.independently_verified ? "Verification passed" : "Verification failed") :
                  receipt ? "Receipt recorded" : "Receipt not recorded"}
                {Number.isFinite(updated.getTime()) && <> · Updated <time dateTime={attempt.updated_at}>{updated.toLocaleString()}</time></>}
              </span>
            </summary>
            <div className="grid min-w-0 gap-2 pb-3 pl-4 text-sm">
              <p className="break-all text-xs text-muted">Attempt <code>{attempt.id}</code></p>
              {attempt.error_code && <p>{sandboxErrors[attempt.error_code]}</p>}
              {receipt && <>
                <p>{attempt.status !== "succeeded" ? "Execution did not complete successfully." :
                  attempt.independently_verified == null ? "Independent fixture verification pending" :
                    attempt.independently_verified ? "Independent fixture verification passed" : "Independent fixture verification failed"}</p>
                <dl aria-label="Recorded guest usage" className="grid min-w-0 grid-cols-2 gap-3 border-y border-line py-2 sm:grid-cols-4">
                  <div><dt className="text-xs text-muted">Exit code</dt><dd className="font-semibold tabular-nums">{receipt.exit_code}</dd></div>
                  {measurements.map(([label, value, divisor, unit]) => <div key={label}>
                    <dt className="text-xs text-muted">{label}</dt><dd className="font-semibold tabular-nums">
                      {value != null && Number.isFinite(value) && value >= 0 ? number.format(value / divisor) + " " + unit : "Not reported"}
                    </dd>
                  </div>)}
                </dl>
                <details className="min-w-0 border-b border-line pb-2">
                  <summary className="min-h-9 cursor-pointer py-2 text-sm font-medium">Logs and receipt fingerprints</summary>
                  <p className="break-all text-xs text-muted">Runtime {receipt.runtime_version} · Image <code>{receipt.image_digest}</code></p>
                  {([["Standard output", receipt.stdout], ["Standard error", receipt.stderr], ["Artifact", receipt.artifact]] as const).map(([label, output]) => <div key={label} className="mt-2">
                    <h4 className="font-semibold">{label} <span className="font-normal text-muted">{output.size_bytes} bytes</span></h4>
                    <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words text-xs" tabIndex={0} aria-label={label}>{output.text}</pre>
                    <p className="break-all text-xs text-muted">SHA-256 {output.sha256}</p>
                  </div>)}
                </details>
                {receipt.retained_artifact && <div className="grid min-w-0 gap-1">
                  <p>Retained fixture artifact · {number.format(receipt.retained_artifact.size_bytes)} bytes</p>
                  <p className="break-all text-xs text-muted">SHA-256 {receipt.retained_artifact.sha256}</p>
                  {download && <Button className="w-fit" onClick={() => download(attempt.id)} disabled={downloading}>Download fixture artifact</Button>}
                </div>}
              </>}
            </div>
          </details>
        </li>;
      })}
    </ol>}
  </section>;
}
export function FixtureOutcome({ confirmation, metric, path }: { confirmation?: Receipt; metric: unknown; path: string }) {
  const timing = metric === "median_batch_ns";
  const baseline = timing ? confirmation?.baseline_ns : confirmation?.baseline_calls;
  const candidate = timing ? confirmation?.selected_ns : confirmation?.selected_calls;
  if (confirmation?.accepted !== true || typeof baseline !== "number" || typeof candidate !== "number" ||
      !Number.isFinite(baseline) || !Number.isFinite(candidate) || candidate < 0 || baseline <= candidate) return null;
  const unit = timing ? "ns" : metric === "rule_parser_calls" ? "rule parser calls" : "catalog calls";
  return <section className="studio-panel">
    <div className="studio-content">
      <p className="studio-kicker">Confirmation result</p>
      <h2 className="studio-outcome-title">{number.format((baseline - candidate) * 100 / baseline)}% lower on separate confirmation inputs</h2>
      <p className="text-muted">Measured {number.format(baseline)} → {number.format(candidate)} {unit}. The candidate preserved output on those inputs.</p>
      <Link className="text-sm text-brand underline" to={researchRecordPath(path, "experiments")}>Inspect supporting measurement</Link>
    </div>
  </section>;
}
