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
import { Link, navigate } from "../lib/router";
import type { CampaignReportView, CampaignScope } from "../lib/types";
import { ResearchRunHeader } from "./research/ResearchRunHeader";

type CampaignTab = "research" | "experiments" | "agents" | "resources" | "findings" | "report";

const TABS: { id: CampaignTab; label: string }[] = [
  { id: "research", label: "Activity" },
  { id: "experiments", label: "Experiments" },
  { id: "agents", label: "Agents" },
  { id: "resources", label: "Resources" },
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
    <section className="studio-panel grid gap-5 p-4 sm:p-5" aria-label="Retrieval report">
      <h2 className="studio-heading">Retrieval report</h2>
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
      <div className="table-scroll" tabIndex={0} role="region" aria-label="Report score comparison">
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
    </section>
  );
}

export function CampaignScreen({ scope }: { scope: CampaignScope }) {
  const queryClient = useQueryClient();
  const campaign = useCampaign(scope);
  const role = useMe().data?.workspace_roles?.[scope.workspaceId];
  const project = useProject(scope);
  const [tab, setTab] = useState<CampaignTab>(initialTab);
  const view = campaign.data?.view;
  const report = useCampaignReport(scope, (tab === "report" || tab === "findings") && view?.status === "completed");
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
  const experiments = useCampaignExperiments(scope, view && (tab === "experiments" || (tab === "research" && !view.durable))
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

  if (campaign.isPending) return <SkeletonRows rows={3} />;
  if (campaign.isError) return <ProblemNotice error={campaign.error} />;
  if (!view) return null;

  const writable = project.data?.status === "active" && (role === "owner" || role === "developer");
  const projectPath = `/w/${encodeURIComponent(scope.workspaceId)}/p/${encodeURIComponent(scope.projectId)}`;
  const reportContent = view.status !== "completed" ? (
    <Notice tone="info">{view.status === "failed" || view.status === "cancelled"
      ? "This campaign ended without a report." : "The report will appear after the campaign completes."}</Notice>
  ) : report.isPending ? <SkeletonRows rows={4} />
    : report.isError ? (report.error instanceof ApiError && report.error.code === "REPORT_PENDING"
      ? <Notice tone="info">The report is being published.</Notice>
      : <section aria-label="Report unavailable" className="studio-panel grid justify-items-start gap-3 p-4">
          <ProblemNotice error={report.error} />
          <Button disabled={report.isFetching} onClick={() => void report.refetch()}>Check report again</Button>
        </section>)
    : report.data ? <ReportView report={report.data} scope={scope} /> : null;

  return <div className="grid min-w-0 gap-5">
    <ResearchRunHeader scope={scope} label="Research run · Retrieval" objective={view.objective} hypothesis={view.hypothesis}>
      <div className="flex flex-wrap items-center gap-2">
        <span aria-live="polite" aria-atomic="true"><StatusChip status={view.status} /></span>
        {view.outcome && <OutcomeChip outcome={view.outcome}
          independentlyEvaluated={view.verification_status === "independently_evaluated"} />}
        {view.frozen && <Chip tone="info">Inputs frozen</Chip>}
      </div>
      {view.wait_reason && <p className="text-sm text-muted">{view.wait_reason}</p>}
      {writable && <CampaignCommands campaign={view} streamStale={stream.stale} onOpenReport={() => openTab("report")} />}
    </ResearchRunHeader>

    <Tabs tabs={TABS} active={tab} onChange={openTab} label="Research workspace" appearance="studio" manualActivation>
      <div hidden={tab !== "research"} className={tab === "research" ? "grid min-w-0 gap-5" : "hidden"}>
        <div className="grid min-w-0 items-start gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(14rem,20rem)]">
          <section className="min-w-0 rounded-xl border border-line bg-panel p-4 sm:p-5">
            <EventStreamPanel {...stream} />
          </section>
          <aside className="grid min-w-0 gap-3 rounded-xl border border-line bg-panel p-4 sm:p-5" aria-label="Research budget">
            <BudgetCommitment figures={{
              capMicros: budget.data?.limit_micros ?? view.budget_limit_micros,
              spentMicros: budget.data?.spent_micros, reservedMicros: budget.data?.reserved_micros,
              uncertainMicros: budget.data?.uncertain_micros,
            }} />
            {budget.isError && <ProblemNotice error={budget.error} />}
            {writable && <BudgetRequest scope={scope} campaign={view} stale={stream.stale} />}
          </aside>
        </div>
        {view.durable ? <DurableDraftReview scope={scope} draft={view.status === "draft"} writable={writable} />
          : !view.frozen && writable ? <FreezePanel campaign={view} streamStale={stream.stale} />
          : view.frozen && tab === "research" ? (experiments.isPending ? <SkeletonRows rows={3} /> :
            experiments.isError ? <ProblemNotice error={experiments.error} /> :
            <ValidationNotebook experiments={experiments.data.items} />) : null}
      </div>

      {tab === "experiments" && (experiments.isPending ? <SkeletonRows rows={3} />
        : experiments.isError ? <ProblemNotice error={experiments.error} />
        : <ExperimentComparison key={scope.campaignId} experiments={experiments.data.items} />)}
      {tab === "agents" && (view.durable
        ? <DurableCampaignActivity key="agents" scope={scope} live={view.status === "draft"} section="agents" />
        : <EmptyState title="No specialist records" description="This run uses the local retrieval workflow." />)}
      {tab === "resources" && <section className="grid gap-3 rounded-xl border border-line bg-panel p-4 sm:p-5">
        <h2 className="text-lg font-semibold">Evaluation inputs</h2>
        <p className="text-sm text-muted">{view.frozen ? "Inputs are frozen for this retrieval run." : "Inputs are still in draft."}</p>
        {view.protocol_id && <p className="break-all text-sm">Evaluation protocol · <code>{view.protocol_id}</code></p>}
        <div className="flex flex-wrap gap-4 text-sm">
          <Link className="text-brand underline" to={`${projectPath}?tab=knowledge`}>Project sources</Link>
          <Link className="text-brand underline" to={`${projectPath}?tab=benchmarks`}>Benchmarks and protocols</Link>
        </div>
      </section>}
      {tab === "findings" && <div className="grid gap-4">
        {view.durable && <DurableCampaignActivity key="findings" scope={scope} live={view.status === "draft"} section="findings" />}
        {reportContent}
      </div>}
      {tab === "report" && reportContent}
    </Tabs>
  </div>;
}
