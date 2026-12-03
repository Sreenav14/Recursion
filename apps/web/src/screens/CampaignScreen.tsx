import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";
import { saveVerifiedDownload } from "../api/client";
import {
  useCampaign, useCampaignBudget, useCampaignExperiments, useCampaignReport, useMe, useProject,
} from "../api/queries";
import { useSession } from "../api/session";
import { BudgetCommitment } from "../components/BudgetCommitment";
import { BudgetRequest } from "../components/BudgetRequest";
import { CampaignCommands } from "../components/CampaignCommands";
import { DurableDraftReview } from "../components/DurableDraftReview";
import { DurableCampaignActivity } from "../components/DurableCampaignActivity";
import { EventStreamPanel } from "../components/EventStreamPanel";
import { ExperimentComparison, ValidationNotebook } from "../components/ExperimentEvidence";
import { FreezePanel } from "../components/FreezePanel";
import { useCampaignEvents } from "../components/useCampaignEvents";
import { Button } from "../components/ui/Button";
import { EmptyState } from "../components/ui/EmptyState";
import { Notice, ProblemNotice } from "../components/ui/Notice";
import { SkeletonRows } from "../components/ui/Skeleton";
import { Chip, OutcomeChip, StatusChip } from "../components/ui/Status";
import { Tabs } from "../components/ui/Tabs";
import { formatMicros } from "../lib/budget";
import { ApiError } from "../lib/problem";
import { navigate } from "../lib/router";
import type { CampaignReportView, CampaignScope } from "../lib/types";

type CampaignTab = "research" | "experiments" | "agents" | "findings" | "report";

const TABS: { id: CampaignTab; label: string }[] = [
  { id: "research", label: "Research" },
  { id: "experiments", label: "Experiments" },
  { id: "agents", label: "Agents" },
  { id: "findings", label: "Findings" },
  { id: "report", label: "Report" },
];

function initialTab(): CampaignTab {
  const tab = new URLSearchParams(window.location.search).get("tab");
  return TABS.some((t) => t.id === tab) ? (tab as CampaignTab) : "research";
}

function score(value: number | null): string {
  return value === null ? "—" : value.toFixed(4);
}

function ReportView({ report, scope }: { report: CampaignReportView; scope: CampaignScope }) {
  const { client } = useSession();
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState<unknown>(null);
  async function download() {
    setDownloading(true);
    setDownloadError(null);
    try {
      await saveVerifiedDownload(await client.downloadCampaignReport(scope), `campaign-${scope.campaignId}.json`);
    } catch (error) { setDownloadError(error); }
    finally { setDownloading(false); }
  }
  const hasHoldout = report.baseline_holdout_recall_at_10 !== null;
  const validationBaseline = report.baseline_validation_recall_at_10 ??
    (hasHoldout ? null : report.baseline_recall_at_10);
  return (
    <div className="grid gap-5">
      <div className="flex flex-wrap items-center gap-2">
        <OutcomeChip outcome={report.outcome} independentlyEvaluated={report.verification_status === "independently_evaluated"} />
        <span className="text-sm text-muted">
          report revision {report.revision} · fingerprint{" "}
          <span className="break-all font-mono text-xs">{report.fingerprint}</span>
        </span>
        <Button onClick={() => void download()} disabled={downloading}>
          {downloading ? "Downloading…" : "Download JSON report"}
        </Button>
      </div>
      {downloadError ? <ProblemNotice error={downloadError} /> : null}
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-sm">
          <caption className="pb-2 text-left text-[13px] font-semibold">
            Recall@10 — the predeclared metric
          </caption>
          <thead>
            <tr className="border-b border-line text-left text-xs text-subtle">
              <th scope="col" className="py-1.5 pr-3 font-medium">Split</th>
              <th scope="col" className="py-1.5 pr-3 font-medium">Baseline</th>
              <th scope="col" className="py-1.5 font-medium">Selected candidate</th>
            </tr>
          </thead>
          <tbody>
            <tr className="border-b border-line">
              <th scope="row" className="py-2 pr-3 text-left font-medium">Validation</th>
              <td className="tnum py-2 pr-3">{score(validationBaseline)}</td>
              <td className="tnum py-2">{score(report.winner_validation_recall_at_10)}</td>
            </tr>
            <tr>
              <th scope="row" className="py-2 pr-3 text-left font-medium">
                Holdout
              </th>
              <td className="tnum py-2 pr-3">{score(report.baseline_holdout_recall_at_10)}</td>
              <td className="tnum py-2">{score(report.winner_holdout_recall_at_10)}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        <div>
          <dt className="text-xs text-subtle">Minimum gain required</dt>
          <dd className="tnum text-sm font-semibold">{report.minimum_gain}</dd>
        </div>
        <div>
          <dt className="text-xs text-subtle">Settled spend</dt>
          <dd className="tnum text-sm font-semibold">
            {formatMicros(String(report.spent_micros))}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-subtle">Campaign</dt>
          <dd className="break-all font-mono text-xs">{report.campaign_id}</dd>
        </div>
      </dl>
      {report.outcome_reason === "confirmed_gain" && <p>The candidate met the gain requirement on confirmation.</p>}
      {report.outcome_reason === "confirmation_gain_below_threshold" && <p>Retain the baseline. Confirmation did not exceed the gain threshold.</p>}
      {report.outcome_reason === "confirmation_constraints_failed" && <p>Retain the baseline. The comparison failed a frozen confirmation constraint.</p>}
      {report.outcome_reason === "validation_did_not_select_candidate" && <p>Retain the baseline. Validation produced no eligible candidate above the gain threshold.</p>}
      {report.outcome_reason === "evaluation_inconclusive" && <p>Retain the baseline. Evaluation was inconclusive.</p>}
      {report.confirmation_sample_counts && (
        <p>Confirmation queries evaluated: {report.confirmation_sample_counts.baseline} for the baseline and {report.confirmation_sample_counts.candidate} for the candidate.</p>
      )}
      {report.recommended_config && (
        <details className="text-sm">
          <summary>Recommended configuration</summary>
          <pre className="overflow-x-auto rounded-md border border-line bg-raised p-3 font-mono text-xs">
            {JSON.stringify(report.recommended_config, null, 2)}
          </pre>
        </details>
      )}
      {report.winner_config ? (
        <div>
          <h4 className="pb-1.5 text-[13px] font-semibold">Selected candidate configuration</h4>
          <pre className="overflow-x-auto rounded-md border border-line bg-raised p-3 font-mono text-xs">
            {JSON.stringify(report.winner_config, null, 2)}
          </pre>
        </div>
      ) : (
        <p className="text-sm text-muted">
          No candidate configuration was selected.
        </p>
      )}
      {report.retrieval_backend && <p className="text-sm">Retrieval backend {report.retrieval_backend}</p>}
      {report.reproducibility && (
        <details className="text-sm">
          <summary>Reproducibility manifest</summary>
          <pre className="overflow-x-auto rounded-md border border-line bg-raised p-3 font-mono text-xs">
            {JSON.stringify(report.reproducibility, null, 2)}
          </pre>
        </details>
      )}
      {report.verification_status === "development_only" && (
        <p className="text-xs text-subtle">
          Development evidence from splits supplied at freeze. Use public or synthetic data in this workspace.
        </p>
      )}
    </div>
  );
}

export function CampaignScreen({ scope }: { scope: CampaignScope }) {
  const queryClient = useQueryClient();
  const campaign = useCampaign(scope);
  const role = useMe().data?.workspace_roles?.[scope.workspaceId];
  const project = useProject(scope);
  const [tab, setTab] = useState<CampaignTab>(initialTab);
  const view = campaign.data?.view;
  const published = view?.verification_status === "independently_evaluated";
  const report = useCampaignReport(scope, (published || tab === "report") && view?.status === "completed");
  const status = view?.status;
  const budget = useCampaignBudget(scope, tab === "research" || view?.durable ? view?.row_version : undefined,
    status === "running" || status === "finalizing" || status === "pausing" || (view?.durable === true && status === "draft"));

  const reconcile = useCallback(async () => {
    await queryClient.refetchQueries({
      queryKey: ["campaign", scope.workspaceId, scope.projectId, scope.campaignId],
    }, { throwOnError: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queryClient, scope.workspaceId, scope.projectId, scope.campaignId]);

  const stream = useCampaignEvents(scope, reconcile, !!view);
  const experiments = useCampaignExperiments(scope, view && (tab === "research" || tab === "experiments" || view.durable)
    ? view.row_version : undefined);
  useEffect(() => {
    const sync = () => setTab(initialTab());
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, []);

  const openTab = (next: CampaignTab) => {
    const query = new URLSearchParams(window.location.search);
    if (next === "research") query.delete("tab");
    else query.set("tab", next);
    navigate(window.location.pathname + (query.size ? `?${query}` : ""));
  };

  return (
    <div className="grid min-w-0 grid-cols-1 gap-6">
      <header className="grid gap-2">
        <p className="font-mono text-xs text-subtle">campaign {scope.campaignId}</p>
        {campaign.isPending ? (
          <SkeletonRows rows={2} />
        ) : campaign.isError ? (
          <ProblemNotice error={campaign.error} />
        ) : view ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-xl font-semibold">{view.objective}</h1>
              <span aria-live="polite" aria-atomic="true"><StatusChip status={view.status} /></span>
              {view.outcome ? <OutcomeChip outcome={view.outcome}
                independentlyEvaluated={view.verification_status === "independently_evaluated"} /> : null}
              {view.frozen ? <Chip tone="info">inputs frozen</Chip> : null}
            </div>
            <p className="max-w-prose break-words text-sm text-muted">{view.hypothesis}</p>
            {view.updated_at && <p className="text-xs text-subtle">
              Updated <time dateTime={view.updated_at}>{new Date(view.updated_at).toLocaleString()}</time>
            </p>}
          </>
        ) : null}
      </header>

      {published ? (
        report.isPending ? <SkeletonRows rows={4} /> :
          report.isError ? <ProblemNotice error={report.error} /> :
          report.data ? <ReportView report={report.data} scope={scope} /> : null
      ) : view?.durable ? (
        <section aria-label="Campaign progress" className="grid gap-3">
          {project.data?.status === "active" && (role === "owner" || role === "developer") && (
            <CampaignCommands campaign={view} streamStale={stream.stale} onOpenReport={() => openTab("report")} />
          )}
          <Notice tone={view.status === "failed" ? "failure" : "info"}>
            {view.status === "queued" && "Waiting for a worker to start the campaign."}
            {view.status === "running" && "Experiments are running or awaiting evaluation."}
            {view.status === "finalizing" && "Checking the result and preparing the report."}
            {view.status === "awaiting_approval" && "Waiting for a budget decision."}
            {view.status === "pausing" && "Waiting for active work to settle."}
            {view.status === "paused" && "Campaign paused."}
            {view.status === "cancelling" && "Cancelling remaining work."}
            {view.status === "cancelled" && "Campaign cancelled."}
            {view.status === "failed" && "Campaign failed."}
            {view.status === "draft" && "Campaign draft."}
            {view.status === "completed" && "The report is being published."}
          </Notice>
          {view.wait_reason && <p className="text-sm text-muted">{view.wait_reason}</p>}
          <BudgetCommitment figures={{
            capMicros: budget.data?.limit_micros ?? view.budget_limit_micros,
            spentMicros: budget.data?.spent_micros, reservedMicros: budget.data?.reserved_micros,
            uncertainMicros: budget.data?.uncertain_micros,
          }} />
          {budget.isError && <ProblemNotice error={budget.error} />}
          {project.data?.status === "active" && <BudgetRequest scope={scope} campaign={view} stale={stream.stale} />}
        </section>
      ) : view ? (
        <Tabs tabs={TABS} active={tab} onChange={openTab} label="Campaign sections">
            <div hidden={tab !== "research"} className={tab === "research" ? "grid min-w-0 gap-6" : "hidden"}>
              <CampaignCommands campaign={view} streamStale={stream.stale} onOpenReport={() => openTab("report")} />
              <div className="grid min-w-0 items-start gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(14rem,19rem)]">
                <div className="min-w-0">
                  {!view.frozen ? <FreezePanel campaign={view} streamStale={stream.stale} /> :
                    experiments.isPending ? <SkeletonRows rows={3} /> :
                    experiments.isError ? <ProblemNotice error={experiments.error} /> :
                    <ValidationNotebook experiments={experiments.data.items} />}
                </div>
                <aside className="grid min-w-0 gap-4 rounded-lg border border-line bg-panel p-4" aria-label="Campaign budget">
                  <BudgetCommitment figures={{
                    capMicros: budget.data?.limit_micros ?? view.budget_limit_micros,
                    spentMicros: budget.data?.spent_micros,
                    reservedMicros: budget.data?.reserved_micros,
                    uncertainMicros: budget.data?.uncertain_micros,
                  }} />
                  {budget.isError && <ProblemNotice error={budget.error} />}
                  <BudgetRequest scope={scope} campaign={view} stale={stream.stale} />
                </aside>
              </div>
              <EventStreamPanel
                events={stream.events}
                state={stream.state}
                stale={stream.stale}
                lastConfirmedStatus={stream.lastConfirmedStatus}
              />
            </div>

          {tab === "experiments" ? (
            experiments.isPending ? <SkeletonRows rows={3} /> :
              experiments.isError ? <ProblemNotice error={experiments.error} /> :
              <ExperimentComparison key={scope.campaignId} experiments={experiments.data.items} />
          ) : null}

          {tab === "agents" ? (
            <EmptyState
              title="No agent-activity surface in this API slice yet"
              description="Campaign activity is available on Research. Validation attempts are under Experiments."
            />
          ) : null}

          {tab === "findings" ? (
            <EmptyState
              title="No findings surface in this API slice yet"
              description="The report contains the development outcome and split scores once the campaign completes."
            />
          ) : null}

          {tab === "report" ? (
            view.status !== "completed" ? (
              <Notice tone="info">{view.status === "failed" || view.status === "cancelled" ?
                "This campaign ended without a report." : "The report will appear after the campaign completes."}</Notice>
            ) : report.isPending ? (
              <SkeletonRows rows={4} />
            ) : report.isError ? (
              report.error instanceof ApiError && report.error.code === "REPORT_PENDING" ? (
                <Notice tone="info">
                  The report is being published.
                </Notice>
              ) : (
                <ProblemNotice error={report.error} />
              )
            ) : report.data ? (
              <ReportView report={report.data} scope={scope} />
            ) : null
          ) : null}
        </Tabs>
      ) : null}
      {view?.durable && <DurableDraftReview scope={scope} draft={view.status === "draft"}
        writable={project.data?.status === "active" && (role === "owner" || role === "developer")} />}
      {view?.durable && <DurableCampaignActivity scope={scope} live={view.status === "draft"} />}
      {view?.durable && (experiments.isError ? <ProblemNotice error={experiments.error} /> :
        experiments.data && <ExperimentComparison key={scope.campaignId} experiments={experiments.data.items} />)}
      {view?.durable && <EventStreamPanel {...stream} />}
    </div>
  );
}
