import { useEffect, useId, useRef, type RefObject } from "react";
import type { ResearchExperimentHistory, ResearchExperimentIteration, ResearchNumericResult } from "../../lib/research";
import { experimentExecutionLabel, hasIndependentExperimentResult, hasVerifiedNumericResult, revisionFailureDetail } from "./ObjectiveRunViews";

const executionDigest = /^[a-f0-9]{64}$/;
const scoreFormat = new Intl.NumberFormat("en-US", { maximumSignificantDigits: 7, useGrouping: false });

type ComparisonRow = {
  label: "Baseline" | "Candidate";
  value: number;
  text: string;
};

function ScoreComparison({ metric, rows, scale, scaleLabel }: {
  metric: string; rows: readonly ComparisonRow[]; scale: number; scaleLabel: string;
}) {
  return <figure className="grid min-w-0 gap-2">
    <div className="table-scroll" tabIndex={0} role="region" aria-label="Iteration score comparison">
      <table className="w-full min-w-64 text-left text-sm">
        <caption className="sr-only">{metric} score comparison</caption>
        <thead className="border-b border-line text-muted">
          <tr><th scope="col" className="py-2 pr-3">Run</th><th scope="col">Score</th><th scope="col"><span className="sr-only">Relative bar</span></th></tr>
        </thead>
        <tbody>
          {rows.map(({ label, value, text }) => <tr key={label}>
            <th scope="row" className="py-2 pr-3 font-medium">{label}</th>
            <td className="pr-4 font-mono tabular-nums">{text}</td>
            <td className="w-1/2">
              <div aria-hidden="true" className="h-2 overflow-hidden rounded-full bg-raised">
                <div className={"h-full " + (label === "Candidate" ? "bg-[var(--candidate-series)]" : "bg-[var(--reference-series)]")}
                  style={{ width: (scale === 0 ? 0 : value / scale * 100) + "%" }} />
              </div>
            </td>
          </tr>)}
        </tbody>
      </table>
    </div>
    <figcaption className="text-xs text-muted">{scaleLabel}</figcaption>
  </figure>;
}

function VerifiedReceipts({ baseline, candidate }: { baseline?: string; candidate?: string }) {
  return <details className="min-w-0 text-xs text-muted">
    <summary className="cursor-pointer font-medium text-ink">Verification receipts</summary>
    <div className="mt-2 grid gap-1 break-all">
      <p>Baseline receipt SHA-256: <code>{baseline}</code></p>
      <p>Candidate receipt SHA-256: <code>{candidate}</code></p>
    </div>
  </details>;
}

export function NumericExecutionResult({ result, summary = false }: {
  result: ResearchNumericResult; summary?: boolean;
}) {
  const { metric, k, samples, baseline_score: baseline, candidate_score: candidate,
    candidate_minus_baseline: delta, direction, baseline_receipt_sha256: baselineReceipt,
    candidate_receipt_sha256: candidateReceipt } = result;
  if (!hasVerifiedNumericResult(result)) return null;
  const maximize = direction === "maximize";
  const label = metric === "mae" ? "MAE" : metric === "rmse" ? "RMSE" : metric === "recall_at_k" ? "Recall@" + k : "NDCG@" + k;
  const improvement = maximize ? delta : -delta;
  const scale = maximize ? 1 : Math.max(baseline, candidate);
  return <div className={summary ? "score-summary" : "grid min-w-0 gap-2"} aria-label="Independent numeric evaluation">
    <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
      <p className="font-semibold">Independent evaluation: {label} on {samples} {samples === 1 ? "sample" : "samples"}.</p>
      {!summary && <span className="text-xs text-muted">{maximize ? "Higher" : "Lower"} is better</span>}
    </div>
    {summary && <p className="text-sm tabular-nums">Baseline: {scoreFormat.format(baseline)}; candidate: {scoreFormat.format(candidate)} ({maximize ? "higher" : "lower"} is better).</p>}
    {!summary && <ScoreComparison metric={label} scale={scale}
      scaleLabel={maximize ? "Bars use the full 0–1 score range." : scale > 0
        ? "Bars start at zero and use this comparison’s largest observed error as the scale."
        : "Both observed errors are zero."}
      rows={[{ label: "Baseline", value: baseline, text: scoreFormat.format(baseline) },
        { label: "Candidate", value: candidate, text: scoreFormat.format(candidate) }]} />}
    <p className={"text-sm font-medium " + (improvement > 0 ? "text-positive" : improvement < 0 ? "text-failure" : "text-muted")}>
      Candidate minus baseline: {delta > 0 ? "+" : ""}{scoreFormat.format(delta === 0 ? 0 : delta)}. {improvement > 0
        ? "Candidate performed better." : improvement < 0 ? "Candidate performed worse." : "Scores tied."}
    </p>
    <VerifiedReceipts baseline={baselineReceipt} candidate={candidateReceipt} />
  </div>;
}
const units = new Intl.NumberFormat("en-US");
const labels = [
  ["elapsed_seconds", "Total phase elapsed (including queue and scoring)", "s"],
  ["cpu_time_ns", "CPU time", "ns"],
  ["memory_bytes", "Memory usage", "bytes"],
  ["storage_bytes", "Storage usage", "bytes"],
  ["model_tokens", "Model tokens", ""],
  ["model_calls", "Model calls", ""],
] as const;

const executionStatuses = new Set(["eligible", "queued", "running", "scoring", "reconciling", "completed", "failed", "cancelled", "blocked"]);

function describeStopReason(reason: string) {
  const revisionFailure = revisionFailureDetail(reason);
  if (revisionFailure) return revisionFailure;
  if (reason === "owner_cancelled") return "The owner canceled this experiment.";
  if (reason === "no_admissible_model_revision") return "No eligible edit was proposed. The baseline was retained and no second experiment ran.";
  if (reason === "iteration_limit_without_threshold_improvement") return "The revised candidate missed the required improvement. The baseline was retained.";
  if (reason === "revision_not_authorized_or_time_expired") return "The run lacked approval or time for another attempt. Review the plan’s work limits.";
  return reason === "development_improvement_threshold_met"
    ? "The candidate met the required improvement on the development cases."
    : reason;
}

function recordedDigest(value: unknown): value is string {
  return typeof value === "string" && executionDigest.test(value);
}

function ResourceUsage({ usage }: { usage: ResearchExperimentIteration["resource_usage"] }) {
  const fields = labels.flatMap(([field, label, unit]) => {
    const value = usage?.[field];
    return typeof value === "number" && Number.isFinite(value) && value >= 0
      ? [{ label, value: units.format(value), unit }] : [];
  });
  return fields.length > 0 ? <dl aria-label="Recorded resource usage" className="grid gap-1 text-sm">
    {fields.map(({ label, value, unit }) => <div key={label} className="flex gap-2">
      <dt>{label}:</dt><dd>{value}{unit && " " + unit}</dd>
    </div>)}
  </dl> : null;
}

function iterationAnchor(prefix: string, item: ResearchExperimentIteration) {
  return prefix + "-" + item.iteration + "-" + item.candidate_version_sha256;
}

function ExperimentIteration({ iteration, anchor, nextRevision, historyReason }: {
  iteration: ResearchExperimentIteration; anchor: string;
  nextRevision?: { round: number; anchor: string };
  historyReason?: string | null;
}) {
  const { status, result, numeric_result: numeric, revision_decision: revision } = iteration;
  const verifiedDecision = status === "completed" && result && hasIndependentExperimentResult({ status, result });
  const verifiedNumeric = status === "completed" && numeric && hasIndependentExperimentResult({ status, numeric_result: numeric });
  const measured = Boolean(verifiedDecision || verifiedNumeric);
  const iterationReason = iteration.stopping_reason !== historyReason ? iteration.stopping_reason : null;
  const revisionReason = revision?.reason !== historyReason && revision?.reason !== iterationReason ? revision?.reason : null;
  const revisionFailed = revision?.action === "stop" &&
    Boolean(revisionFailureDetail(revision.reason ?? iteration.stopping_reason ?? historyReason));
  return <li id={anchor} data-experiment-iteration tabIndex={-1} className="grid min-w-0 scroll-mt-4 gap-3 border-t border-line py-4 text-sm">
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div className="grid gap-1">
        <h3 className="text-base font-semibold">Iteration {iteration.iteration}</h3>
        <p className="text-muted">{status === "reconciling" ? "Reconciling evidence" : experimentExecutionLabel({ status, result, numeric_result: numeric })}</p>
      </div>
      <span className={"rounded-full border border-line px-2 py-0.5 text-xs " + (measured ? "text-positive" : "text-muted")}>
        {measured ? "Measured" : "Not measured"}
      </span>
    </div>
    {!measured && <p className="rounded-md bg-raised p-2 text-muted">No independently verified score for this iteration.</p>}
    {verifiedDecision && <div className="grid min-w-0 gap-2 rounded-lg border border-line bg-bg p-3" aria-label="Independent decision evaluation">
      <p className="font-semibold">Independent evaluation: baseline {result.baseline_correct}/{result.cases}; candidate {result.candidate_correct}/{result.cases}.</p>
      <ScoreComparison metric="Correct decisions" scale={result.cases!}
        scaleLabel={"Bars show correct decisions out of " + result.cases + " recorded cases. Higher is better."}
        rows={[{ label: "Baseline", value: result.baseline_correct!, text: result.baseline_correct + "/" + result.cases },
          { label: "Candidate", value: result.candidate_correct!, text: result.candidate_correct + "/" + result.cases }]} />
      <VerifiedReceipts baseline={result.baseline_receipt_sha256} candidate={result.candidate_receipt_sha256} />
    </div>}
    {verifiedNumeric && <NumericExecutionResult result={numeric} />}
    {revision && (revision.action === "revise" || revision.action === "stop") && <div className="grid gap-1 rounded-md bg-raised px-3 py-2">
      <p><strong>{revisionFailed ? "Revision outcome:" : "Revision decision:"}</strong>{" "}
        {revisionFailed ? "Did not complete" : revision.action === "revise" ? "Revise" : "Stop"}</p>
      {revisionReason && <p>{describeStopReason(revisionReason)}</p>}
      {nextRevision && <a href={"#" + nextRevision.anchor} className="w-fit text-ink underline underline-offset-4">
        Open revision in iteration {nextRevision.round}
      </a>}
    </div>}
    {iterationReason && <p><strong>Iteration stopping reason:</strong> {describeStopReason(iterationReason)}</p>}
    <ResourceUsage usage={iteration.resource_usage} />
    <details className="min-w-0 rounded-md border border-line px-3 py-2 text-xs text-muted">
      <summary className="cursor-pointer font-medium text-ink">Workspace versions</summary>
      <div className="mt-2 grid gap-1 break-all">
        <p>Candidate version SHA-256: <code>{iteration.candidate_version_sha256}</code></p>
        {recordedDigest(iteration.baseline_version_sha256) &&
          <p>Baseline version SHA-256: <code>{iteration.baseline_version_sha256}</code></p>}
        {revision && recordedDigest(revision.candidate_version_sha256) &&
          <p>Revised candidate version SHA-256: <code>{revision.candidate_version_sha256}</code></p>}
      </div>
    </details>
  </li>;
}

export function ExperimentHistory({ history, planId, routeHeading }: {
  history: ResearchExperimentHistory; planId?: string; routeHeading?: RefObject<HTMLHeadingElement | null>;
}) {
  const localId = useId();
  const prefix = "experiment-" + encodeURIComponent(planId ?? localId).replace(/%/g, "_");
  const initialHash = useRef(typeof window === "undefined" ? "" : window.location.hash);
  const iterations = (Array.isArray(history.iterations) ? history.iterations : [])
    .filter(item => !!item && Number.isSafeInteger(item.iteration) && item.iteration > 0 &&
      executionStatuses.has(item.status) && recordedDigest(item.candidate_version_sha256))
    .sort((a, b) => a.iteration - b.iteration);
  useEffect(() => {
    // A copied hash can arrive before this plan's iteration data. Honor it once,
    // without moving focus on subsequent polling or after the reader moves on.
    const hash = initialHash.current;
    if (!hash) return;
    const focus = document.activeElement;
    if (window.location.hash !== hash || (focus !== document.body && focus !== routeHeading?.current)) {
      initialHash.current = "";
      return;
    }
    const iteration = iterations.find(item => "#" + iterationAnchor(prefix, item) === hash);
    if (!iteration) return;
    const item = document.getElementById(iterationAnchor(prefix, iteration));
    if (!item) return;
    initialHash.current = "";
    item.scrollIntoView?.({ block: "start" });
    item.focus({ preventScroll: true });
  }, [iterations, prefix, routeHeading]);
  if (!iterations.length && !history.stopping_reason) return null;
  const measured = iterations.filter(({ status, result, numeric_result }) =>
    status === "completed" && hasIndependentExperimentResult({ status, result, numeric_result })).length;
  return <section aria-label="Experiment history" className="grid min-w-0 gap-4 rounded-lg border border-line bg-panel p-4 sm:p-5">
    <header className="grid gap-1">
      <p className="text-xs font-medium uppercase tracking-wide text-muted">Execution ledger</p>
      <h2 className="text-lg font-semibold tracking-tight">Experiment history</h2>
      {iterations.length > 0 && <p className="text-sm text-muted">{measured} of {iterations.length} {iterations.length === 1 ? "iteration has" : "iterations have"} a verified score.</p>}
    </header>
    {history.stopping_reason && <div className="border-l-2 border-line pl-3 text-sm">
      <p className="font-semibold">Experiment stopping reason:</p>
      <p className="mt-1 text-muted">{describeStopReason(history.stopping_reason)}</p>
    </div>}
    {iterations.length > 1 && <nav aria-label="Jump to experiment iteration" className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
      {iterations.map(item => <a key={iterationAnchor(prefix, item)} href={"#" + iterationAnchor(prefix, item)}
        className="rounded-sm font-medium underline decoration-line underline-offset-4 hover:decoration-ink">
        Iteration {item.iteration}
      </a>)}
    </nav>}
    {iterations.length > 0 && <ol>{iterations.map(item => {
      const next = item.revision_decision?.action === "revise"
        ? iterations.find(candidate => candidate.iteration > item.iteration &&
          candidate.candidate_version_sha256 === item.revision_decision?.candidate_version_sha256)
        : undefined;
      const anchor = iterationAnchor(prefix, item);
      return <ExperimentIteration key={anchor} iteration={item} anchor={anchor} historyReason={history.stopping_reason}
        nextRevision={next && { round: next.iteration, anchor: iterationAnchor(prefix, next) }} />;
    })}</ol>}
  </section>;
}
