import { useId } from "react";
import { ArrowRight, Check, Circle, Clock3, LockKeyhole } from "lucide-react";
import type { PythonPlanReview, ResearchLane, ResearchRun } from "../../lib/research";
import { Link } from "../../lib/router";
import { decisionMeasurement, hasIndependentExperimentResult, hasVerifiedNumericResult, records, revisionFailureDetail } from "./ObjectiveRunViews";
import { researchRecordPath } from "./ResearchExperimentStudio";

type State = "done" | "active" | "waiting" | "blocked" | "failed" | "stopped" | "paused";
type Step = { label: string; state: State; detail: string; headline?: string; view?: "agents" | "experiments" | "sandboxes" };

const markerTone: Record<State, string> = {
  done: "text-positive", active: "text-brand", waiting: "text-muted", blocked: "text-warning",
  failed: "text-failure", stopped: "text-muted", paused: "text-warning",
};
const icons = { done: Check, active: Clock3, waiting: Circle, blocked: LockKeyhole, failed: LockKeyhole, stopped: Circle, paused: Clock3 };
const stateLabel = { done: "Complete", active: "In progress", waiting: "Not started", blocked: "Blocked", failed: "Failed", stopped: "Stopped", paused: "Paused" };
const laneStatus: Record<ResearchLane["status"], State> = {
  queued: "active", running: "active", reconciling: "active", succeeded: "done", failed: "failed", cancelled: "stopped",
};
const laneCopy: Record<ResearchLane["status"], string> = {
  queued: "Waiting for a worker", running: "Worker is active", reconciling: "Checking after an interruption",
  succeeded: "Results saved", failed: "Worker reported a failure", cancelled: "Work canceled",
};

function laneFailureDetail(error: ResearchLane["error"]): string | undefined {
  switch (error) {
    case "objective_project_evidence_unavailable":
      return "A project source this investigation relied on could no longer be verified. Check the project's sources before retrying."
    case "objective_model_runtime_unavailable":
      return "The research worker has no approved model runtime available. Check the worker setup before retrying.";
    case "objective_model_outcome_uncertain":
      return "The model call's outcome and usage could not be confirmed. Check its receipt before retrying.";
    case "objective_model_provider_configuration_rejected":
      return "The model route could not run with the current provider configuration. Check the configured provider and account before retrying.";
    case "objective_model_provider_request_or_response_rejected":
      return "The model request failed or the reply was unusable. Inspect the investigation before retrying.";
    case "objective_model_route_or_provider_failed":
      return "The worker could not complete a usable model response. Inspect the investigation before retrying.";
  }
}

function describeLane(lane?: ResearchLane | null): Pick<Step, "state" | "detail"> {
  if (!lane) return { state: "waiting", detail: "No recorded activity" };
  const detail = (lane.status === "failed" ? laneFailureDetail(lane.error) : undefined) ?? laneCopy[lane.status];
  return { state: laneStatus[lane.status], detail };
}

const scoreFormat = new Intl.NumberFormat("en-US", { maximumSignificantDigits: 7, useGrouping: false });

function latestVerifiedComparison(run: ResearchRun | null) {
  const rounds = run?.experiment_history?.iterations ?? [];
  const latest = rounds.reduce<(typeof rounds)[number] | undefined>((found, round) =>
    round.status === "completed" && hasIndependentExperimentResult({ ...round, status: round.status }) &&
      (!found || round.iteration > found.iteration) ? round : found, undefined);
  const execution = latest ?? (rounds.length === 0 ? run?.restricted_execution : undefined);
  if (!hasIndependentExperimentResult(execution && execution.status === "completed"
    ? { ...execution, status: execution.status } : undefined)) return;
  const numeric = execution?.numeric_result;
  if (numeric && hasVerifiedNumericResult(numeric)) {
    return {
      iteration: latest?.iteration,
      metric: numeric.metric === "mae" ? "MAE" : numeric.metric === "rmse" ? "RMSE" :
        (numeric.metric === "recall_at_k" ? "Recall@" : "NDCG@") + numeric.k,
      baseline: scoreFormat.format(numeric.baseline_score),
      candidate: scoreFormat.format(numeric.candidate_score),
      note: numeric.samples + (numeric.samples === 1 ? " sample" : " samples") +
        " · " + (numeric.direction === "minimize" ? "Lower" : "Higher") + " is better",
    };
  }
  const decision = execution?.result;
  const measured = decisionMeasurement(decision ? { ...decision, case_count: decision.cases } : undefined);
  if (measured) {
    return { iteration: latest?.iteration, metric: "Correct decisions", baseline: measured.baseline + " / " + measured.size,
      candidate: measured.candidate + " / " + measured.size, note: "Higher is better" };
  }
}

function preSandboxBlocker(run: ResearchRun | null | undefined): { headline: string; detail: string } {
  switch (run?.restricted_execution?.reason_code) {
    case "object_candidate_missing":
    case "objective_workspace_incomplete": {
      const recordedLimit = records(run?.investigation.evidence?.model_limits)
        .some(limit => limit.reason === "model_budget_reached");
      return { headline: "No executable candidate admitted",
        detail: (run?.restricted_execution.reason_code === "object_candidate_missing"
          ? "The investigation did not produce executable code."
          : "No generated candidate passed the pre-sandbox checks.")
          + (recordedLimit ? " The investigation also recorded an approved model limit." : "") };
    }
    case "object_evaluation_proposal_missing":
      return { headline: "Evaluation proposal missing", detail: "The investigation did not produce a valid evaluation proposal. No sandbox experiment was queued." };
    case "object_review_candidate_unapproved":
      return { headline: "Waiting for independent approval",
        detail: "The sandbox has not started. Independent approval is required before execution." };
    case "object_evaluation_review_required":
    case "evaluator_binding_missing":
      return { headline: "Independent approval required",
        detail: "The exact comparison is not approved for execution. No sandbox experiment was queued." };
    default:
      return { headline: "Sandbox run blocked", detail: "Execution requirements aren't met" };
  }
}

function latestExperimentRound(run?: ResearchRun | null) {
  const rounds = run?.experiment_history?.iterations ?? [];
  return rounds.reduce<(typeof rounds)[number] | undefined>((max, item) =>
    !max || item.iteration > max.iteration ? item : max, undefined);
}

function executionSteps(run?: ResearchRun | null): [Step, Step] {
  const latest = latestExperimentRound(run);
  const execution = latest ?? run?.restricted_execution;
  const status = execution?.status;
  const result = hasIndependentExperimentResult(execution ? { ...execution, status: execution.status === "reconciling" ? "running" : execution.status } : undefined);
  const registeredPending = run?.registered_experiment_pending;
  const cleanupPending = run?.registered_experiment_cleanup_pending === true;
  const blocker = status === "blocked" && !latest ? preSandboxBlocker(run) : undefined;
  const sandbox: Step = { label: "Sandbox run", view: "sandboxes", headline: blocker?.headline ?? (status === "queued" ? "Sandbox run queued" :
      status === "reconciling" ? "Checking sandbox run after an interruption" : undefined),
    state: status === "completed" || status === "scoring" ? "done" :
      status === "failed" ? "failed" : status === "blocked" ? "blocked" : status === "cancelled" ? "stopped" :
      status === "running" || status === "queued" || status === "reconciling" ? "active" : "waiting",
    detail: cleanupPending ? "Cancellation accepted; waiting for sandbox cleanup" : status === "completed" || status === "scoring" ? "Execution recorded" :
      status === "running" ? "Candidate is running" : status === "queued" ? "Waiting for a sandbox worker" :
      status === "reconciling" ? "Checking execution state" : status === "blocked" ? (blocker?.detail ?? "Execution requirements are not met") :
      status === "failed" ? "The experiment failed" : status === "cancelled" ? "Experiment canceled" :
      status === "eligible" || registeredPending ? "Waiting for admission" : "No sandbox run recorded",
  };
  // A failed combined phase may have failed during scoring. Do not assign it to the evaluator without a receipt/status.
  const evaluation: Step = { label: "Independent score", view: "experiments",
    state: result ? "done" : status === "scoring" ? "active" : "waiting",
    detail: result ? "Evaluator result recorded" : status === "scoring" ? "Evaluator is processing results" : "No verified score yet",
  };
  return [sandbox, evaluation];
}

export function RunJourney({ run, review, setupDetail, path, experimentRequested, modelBlocked = false, stale = false }: {
  run: ResearchRun | null; review?: PythonPlanReview | null; setupDetail?: string; path: string; experimentRequested: boolean; modelBlocked?: boolean; stale?: boolean;
}) {
  const titleId = useId();
  const prep: Step = { label: "Evaluation setup",
    state: review?.status === "approved" ? "done" : review?.status === "declined" || review?.status === "approval_stale" ? "blocked" :
      review?.project_has_review_profile === false ? "blocked" : review?.status === "pending" ? "active" : "waiting",
    detail: review?.status === "approved" ? "Evaluator approved this plan" :
      review?.status === "approval_stale" ? "Previous approval expired or is invalid" :
      review?.status === "declined" ? "Evaluator did not approve these inputs" :
      review?.evaluation_package_status === "package_requested" ? "Package sent to evaluator" :
      review?.status === "pending" && review.automatic_setup_blocker ? (setupDetail || "See independent plan review for the next action") :
      review?.project_has_review_profile === false ? "Needs an approved dataset and baseline" :
      review?.status === "pending" ? "Review request saved" : "No evaluator approval recorded",
  };
  if (review?.evaluation_package_status === "package_requested" && review.status === "pending") prep.state = "active";
  const setup = !run && experimentRequested && review?.status === "pending" ? review.dataset_setup : null;
  if (setup) {
    prep.state = setup.successor_plan_id ? "done" : setup.status === "failed" ? "failed" : "active";
    prep.label = "Dataset preparation";
    prep.detail = setup.successor_plan_id ? "New revision saved. Open the revised plan for independent review."
      : setup.status === "failed" ? "Check the failed import under Project resources → Benchmarks."
        : setup.status === "ready" ? "Dataset registered. Waiting for the revised plan."
          : "Waiting for the importer. This page checks for updates automatically.";
  }
  const studyEvidence = run?.investigation.evidence;
  const invalidPlanner = run?.investigation.status === "succeeded" &&
    studyEvidence?.research_status === "awaiting_guidance" &&
    studyEvidence.proposal_origin !== "approved_package_builder_fallback" &&
    records(studyEvidence.model_limits).some(limit => limit.stage === "planning" &&
      (limit.reason === "invalid_structure" || limit.reason === "invalid_json"));
  const study: Step = { label: "Investigation", view: "agents", ...describeLane(run?.investigation),
    ...(invalidPlanner ? { state: "blocked", headline: "Investigation stopped: invalid model response",
      detail: "The planner did not return a usable response. Inspect the saved investigation before retrying." } : {}) };
  const criteria = { label: "Criteria review", view: "experiments" as const, ...describeLane(run?.experiment) };
  const [sandbox, score] = executionSteps(run);
  // Older registered routes don't have Python review rows. An observed admitted
  // execution is useful setup evidence, but is not a Python package approval.
  if (!review && (sandbox.state === "done" || sandbox.state === "active")) {
    prep.state = "done";
    prep.detail = "Experiment admission recorded";
  }
  const steps: Step[] = [
    { label: "Plan", state: "done", detail: "Research objective saved" },
    ...(experimentRequested ? [prep] : []),
    study,
    ...(experimentRequested ? [sandbox, score] : [criteria]),
  ];
  if (!experimentRequested && run?.confirmation) {
    steps.push({ label: "Independent confirmation", view: "experiments", ...describeLane(run.confirmation) });
  }
  const state = run?.control_state;
  const interrupted = state === "paused" || state === "cancelled";
  const current = interrupted ? undefined : steps.find(step => step.state === "active");
  const failure = steps.find(step => step.state === "failed" || step.state === "blocked");
  const latestRound = latestExperimentRound(run);
  const verifiedStop = experimentRequested && score.state === "done" &&
    latestRound?.status === "completed" && /^[a-f0-9]{64}$/.test(latestRound.candidate_version_sha256) &&
    run?.registered_experiment_pending !== true &&
    Boolean(latestRound.stopping_reason || latestRound.revision_decision?.action === "stop");
  const partialReview = !experimentRequested && !current && !failure && !interrupted &&
    study.state === "done" && run?.investigation.evidence?.research_status === "partial";
  const incompleteRevision = verifiedStop &&
    revisionFailureDetail(latestRound?.revision_decision?.reason ?? latestRound?.stopping_reason ?? run?.experiment_history?.stopping_reason);
  const cleanupPending = run?.registered_experiment_cleanup_pending === true;
  const title = cleanupPending ? "Cancellation accepted; sandbox cleanup pending" : state === "cancelled" ? "Run canceled" : state === "paused" ? "Run paused" :
    current ? current.headline ?? current.label + " in progress" : failure ? (failure.state === "failed" ? "Work stopped during " + failure.label.toLowerCase() : failure.headline ?? failure.label + " blocked") :
    setup?.successor_plan_id ? "Revised plan available" : incompleteRevision ? "Revision did not complete" : verifiedStop ? "Experiment complete" :
    experimentRequested && run?.registered_experiment_pending === true ? "Experiment work pending" :
    run?.stop_reason === "stage_limit" ? "Work stage limit reached" : run?.stop_reason === "wall_time_limit" ? "Run time limit reached" :
    !run && modelBlocked ? "Execution blocked" : !run ? "Not started" :
    score.state === "done" && experimentRequested ? "Independent results available" :
    partialReview ? "Partial research results" : study.state === "done" ? "Investigation recorded" : "Waiting for work";
  const rounds = run?.experiment_history?.iterations ?? [];
  const verifiedRounds = rounds.filter(round => hasIndependentExperimentResult({ ...round,
    status: round.status === "reconciling" ? "running" : round.status })).length;
  const metrics: { label: string; value: string | number }[] = [];
  if (run?.agent_activity) metrics.push({ label: "Recorded agent assignments", value: run.agent_activity.length });
  if (run?.workspace_checks?.length) metrics.push({ label: "Recorded development checks", value: run.workspace_checks.length });
  if (rounds.length) metrics.push({ label: "Iterations with a verified score", value: verifiedRounds + " / " + rounds.length });
  if (run?.model_steps?.length) metrics.push({ label: "Recorded model operations", value: run.model_steps.length });
  const comparison = experimentRequested ? latestVerifiedComparison(run) : undefined;
  const finishedReview = !experimentRequested && !current && !failure && !interrupted && study.state === "done";
  const evidence = run?.investigation.evidence;
  const liveReview = evidence?.review_kind === "live_objective_study";
  const ideas = records(evidence?.hypotheses).length;
  const summary = finishedReview
    ? partialReview ? "The investigation saved partial results. Some findings or the final answer could not be completed."
      : liveReview ? ideas ? "Your team proposed " + ideas + (ideas === 1 ? " idea" : " ideas") + ". No experiment was run."
      : "Open the findings to see what the team established and what remains uncertain."
      : "The review checked the project's existing records."
    : setup ? "Preparation does not start research or authorize model calls."
    : !run && failure === prep && review?.status === "pending" && review.automatic_setup_blocker
    ? "Your plan is saved. Investigation and experiments are waiting for independent review."
    : !run && modelBlocked
    ? "The current model route cannot start under the spending policy. Preparing the evaluation does not run code."
    : !run ? "This is a saved plan, not an execution."
      : !interrupted && !current && !failure && incompleteRevision
        ? "The previous comparison has a verified score. " + incompleteRevision
      : verifiedStop ? "The latest experiment has a verified score and a recorded decision to stop."
        : !current && !interrupted && failure === study && run && laneFailureDetail(run.investigation.error)
          ? study.detail
        : experimentRequested ? "Planning, running code, and independently scoring it are separate steps."
        : "Reviewing criteria is not the same as measuring an experiment.";
  const focusStage = !interrupted ? current ?? failure : undefined;
  const next = stale ? "Check the connection before acting on this last recorded status."
    : finishedReview ? (partialReview ? "Open findings to review available evidence and what remains unresolved." : liveReview ? "Check which ideas have supporting evidence." : "Review the saved findings before planning more work.")
    : state === "paused" ? "Resume from the run controls when you're ready."
    : cleanupPending ? "Wait for the sandbox cleanup receipt. Earlier verified results remain available." : state === "cancelled" ? "Review the saved stages. No further work is scheduled."
    : setup || (focusStage === prep && prep.state === "blocked") ? prep.detail
      : focusStage?.view ? (current ? "Follow the stage that's active now." : "Inspect the blocked stage before requesting another run.")
        : comparison ? incompleteRevision ? "Inspect the last verified scores and execution receipts. No new run is needed to view them."
          : "Review the measured result and its receipts before drawing conclusions."
          : !run && modelBlocked ? "Review the model route requirements before starting."
            : !run && prep.state === "waiting" ? "Review the plan and its setup requirements."
              : prep.state === "active" ? "Check the evaluation review for its decision."
                : "Check the recorded stages before treating the work as complete.";
  return <section aria-labelledby={titleId} className="run-journey studio-panel studio-content grid min-w-0 gap-4">
    <header className="grid min-w-0 gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,17rem)] sm:items-start">
      <div className="min-w-0">
        <p className="studio-kicker">{stale ? "Last recorded status" : "Run at a glance"}</p>
        {stale && <p role="status" className="text-sm text-warning">
          Could not refresh this run. The stage and scores below are from the last successful check.
        </p>}
        <h2 id={titleId} aria-live="polite" aria-atomic="true" className="break-words text-xl font-semibold">{title}</h2>
        <p className="mt-1 max-w-prose text-sm text-muted">{summary}</p>
      </div>
      <div className="research-next-step min-w-0">
        <p className="studio-kicker">Next step</p>
        <p className="mt-1 text-sm text-ink">{next}</p>
        {finishedReview && <Link className="mt-2 inline-flex items-center gap-2 text-sm font-semibold" to={researchRecordPath(path, "findings")}>
          Open findings <ArrowRight size={15} aria-hidden />
        </Link>}
        {!interrupted && !focusStage && comparison && <Link to={researchRecordPath(path, "experiments")}
          className="inline-flex min-h-11 items-center gap-1 text-sm font-medium underline underline-offset-2">
          {incompleteRevision ? "Review last scored comparison" : "View experiment evidence"}<ArrowRight size={13} aria-hidden="true" />
        </Link>}
        {focusStage?.view && <Link to={researchRecordPath(path, focusStage.view)}
          className="inline-flex min-h-11 items-center gap-1 text-sm font-medium underline underline-offset-2">
          {focusStage === sandbox && sandbox.state === "blocked" ? "Inspect sandbox requirements" :
            (stale ? "Inspect last recorded " : current ? "Follow " : "Inspect ") + focusStage.label.toLowerCase()}<ArrowRight size={13} aria-hidden="true" />
        </Link>}
      </div>
    </header>
    {comparison && <div className="grid min-w-0 gap-2 border-t border-line pt-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h3 className="text-sm font-semibold">Latest verified comparison{comparison.iteration !== undefined ? " · Iteration " + comparison.iteration : ""}</h3>
        {(interrupted || focusStage) && <Link to={researchRecordPath(path, "experiments")} className="text-sm font-medium underline underline-offset-2">View experiment evidence</Link>}
      </div>
      <p className="text-xs text-muted">{comparison.metric} · {comparison.note}</p>
      <dl aria-label="Latest verified scores" className="grid grid-cols-2 gap-3">
        <div><dt className="text-xs text-muted">Baseline</dt><dd className="text-lg font-semibold tabular-nums">{comparison.baseline}</dd></div>
        <div><dt className="text-xs text-muted">Candidate</dt><dd className="text-lg font-semibold tabular-nums">{comparison.candidate}</dd></div>
      </dl>
    </div>}
    <details className="study-disclosure" open={finishedReview ? undefined : true}>
      <summary>{incompleteRevision ? "Last scored comparison" : "Progress"} · {steps.filter(step => step.state === "done").length} of {steps.length} stages complete</summary>
    <div className="stage-rail">
      <h3 className="studio-kicker">Stage journal</h3>
      <ol aria-label="Research stages" className="min-w-0 divide-y divide-line border-y border-line">
        {steps.map((step, index) => {
          const stageState = interrupted && step.state === "active" ? (state === "paused" ? "paused" : "stopped") : step.state;
          const Icon = icons[stageState];
          const active = step === current;
          return <li key={step.label} aria-current={active ? "step" : undefined}
            className={"grid min-w-0 grid-cols-[1.6rem_minmax(0,1fr)] items-start gap-x-2 gap-y-0.5 py-2 sm:grid-cols-[1.6rem_minmax(0,1fr)_minmax(0,8rem)]" + (active ? " bg-panel" : "")}>
            <span aria-hidden="true" className="pt-0.5 text-xs text-muted tabular-nums">{String(index + 1).padStart(2, "0")}</span>
            <div className="min-w-0 break-words text-ink">
              {step.view && run ? <Link to={researchRecordPath(path, step.view)}
                className="inline-flex min-h-6 items-center gap-1 text-sm font-semibold underline-offset-2 hover:underline focus-visible:underline">
                {step.label}<ArrowRight size={13} aria-hidden="true" className="shrink-0" />
              </Link> : <p className="text-sm font-semibold">{step.label}</p>}
              <p className="text-xs text-muted">{stageState !== step.state ? "Last recorded: " + step.detail : step.detail}</p>
            </div>
            <span className={"col-start-2 flex min-w-0 items-center gap-1.5 text-xs font-medium sm:col-start-3 sm:justify-self-end sm:pt-0.5 " + markerTone[stageState]}>
              <Icon size={14} aria-hidden="true" className="shrink-0" />{stateLabel[stageState]}
            </span>
          </li>;
        })}
      </ol>
    </div>
    {metrics.length > 0 && <dl aria-label="Recorded run metrics" className="grid grid-cols-2 gap-3 border-t border-line pt-3 sm:grid-cols-4">
      {metrics.map(metric => <div key={metric.label}><dt className="text-xs text-muted">{metric.label}</dt>
        <dd className="text-lg font-semibold tabular-nums">{metric.value}</dd></div>)}
    </dl>}
    </details>
  </section>;
}
