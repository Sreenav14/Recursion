import { useState } from "react";
import type { ExperimentView } from "../lib/types";
import { TrajectoryChart } from "./TrajectoryChart";
import { Button } from "./ui/Button";
import { EmptyState } from "./ui/EmptyState";
import { Table, Td, THead, Th } from "./ui/Table";

function number(value: number | null | undefined) {
  return value == null ? "—" : value.toFixed(4);
}

function metric(row: ExperimentView, name: string) {
  return row.validation?.metrics.find((value) => value.name === name)?.value ?? null;
}

function label(row: ExperimentView, index: number) {
  return row.kind === "baseline" ? "Baseline" : `Candidate ${index}`;
}

export function ValidationNotebook({ experiments }: { experiments: ExperimentView[] }) {
  const [selectedId, setSelectedId] = useState("");
  const baseline = experiments.find((row) => row.kind === "baseline");
  const best = experiments.reduce<ExperimentView | undefined>((current, row) => {
    if (!row.validation?.passed) return current;
    const recall = metric(row, "recall_at_10");
    if (recall === null) return current;
    return !current || recall > (metric(current, "recall_at_10") ?? -1) ? row : current;
  }, undefined);
  const selected = experiments.find((row) => row.id === selectedId) ?? best ?? baseline;
  if (!selected || !experiments.some((row) => metric(row, "recall_at_10") !== null)) {
    return <EmptyState title="Waiting for validation evidence"
      description="Recorded Recall@10 will appear here as experiments finish." />;
  }
  return (
    <section className="grid min-w-0 gap-4" aria-label="Validation notebook">
      <TrajectoryChart title="Best eligible validation Recall@10"
        points={experiments.map((row, index) => ({
          label: label(row, index),
          recall: metric(row, "recall_at_10"),
          eligible: row.validation?.passed ?? false,
        }))} />
      <div className="grid gap-3 rounded-md border border-line p-4">
        <label className="grid gap-1 text-sm" htmlFor="notebook-run">
          Inspect an experiment
          <select id="notebook-run" className="w-full rounded-md border border-control bg-panel p-2"
            value={selected.id} onChange={(event) => setSelectedId(event.target.value)}>
            {experiments.map((row, index) => <option key={row.id} value={row.id}>{label(row, index)}</option>)}
          </select>
        </label>
        <ExperimentDetails row={selected} />
      </div>
    </section>
  );
}

function ExperimentDetails({ row }: { row: ExperimentView }) {
  const sample = row.validation?.minimum_query_result;
  const latency = row.validation?.p95_query_result;
  const errors = row.validation?.query_error_result;
  const cost = row.validation?.query_provider_cost_result;
  return (
    <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-3">
      {[
        ["Recall@10", number(metric(row, "recall_at_10"))],
        ["MRR@10", number(metric(row, "mrr_at_10"))],
        ["Validation attempt", row.latest_validation_attempt?.status ?? "Pending"],
        ...(sample ? [["Minimum queries", `${sample.observed} / ${sample.required} · ${sample.passed ? "Met" : "Ineligible"}`]] : []),
        ...(latency ? [["p95 query latency", `${latency.observed_ms.toFixed(2)} / ${latency.maximum_ms} ms · ${latency.passed ? "Met" : "Ineligible"}`]] : []),
        ...(errors ? [["Query errors", `${errors.failed_queries} failed · ${(errors.observed_rate * 100).toFixed(1)}% / ${(errors.maximum_rate * 100).toFixed(1)}%`]] : []),
        ...(cost ? [["Query provider cost", `${cost.observed_micros} / ${cost.maximum_micros} USD micros`]] : []),
        ["Chunk size", row.config.chunk_size],
        ["Overlap", row.config.chunk_overlap],
        ["BM25 b", row.config.bm25_b],
      ].map(([name, value]) => (
        <div key={name}><dt className="text-xs text-muted">{name}</dt><dd className="tnum">{value}</dd></div>
      ))}
    </dl>
  );
}

export function ExperimentComparison({ experiments }: { experiments: ExperimentView[] }) {
  const [expanded, setExpanded] = useState<string | null>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const baseline = experiments.find((row) => row.kind === "baseline");
  if (!baseline) {
    return <EmptyState title="No experiments yet" description="Freeze the campaign inputs to see the baseline and candidates." />;
  }
  const selected = experiments.filter((row) => row.id === baseline.id || selectedIds.includes(row.id));
  const baselineRecall = metric(baseline, "recall_at_10");
  function toggle(id: string) {
    setSelectedIds((ids) => ids.includes(id) ? ids.filter((item) => item !== id) : [...ids, id].slice(0, 4));
  }
  const measures: {
    label: string;
    value: (row: ExperimentView) => string | number;
    differs?: (row: ExperimentView) => boolean;
  }[] = [
    { label: "Recall@10", value: (row: ExperimentView) => number(metric(row, "recall_at_10")) },
    { label: "Δ Recall@10 vs baseline", value: (row: ExperimentView) => {
      const recall = metric(row, "recall_at_10");
      if (row.kind === "baseline" || recall === null || baselineRecall === null) return "—";
      const delta = recall - baselineRecall;
      return `${delta > 0 ? "+" : ""}${number(delta)}`;
    } },
    { label: "MRR@10", value: (row: ExperimentView) => number(metric(row, "mrr_at_10")) },
    { label: "Validation attempt", value: (row: ExperimentView) => row.latest_validation_attempt?.status ?? "Pending" },
    { label: "Retrieval mode", value: (row: ExperimentView) => row.config.retrieval_mode, differs: (row: ExperimentView) => row.config.retrieval_mode !== baseline.config.retrieval_mode },
    { label: "Chunk size", value: (row: ExperimentView) => row.config.chunk_size, differs: (row: ExperimentView) => row.config.chunk_size !== baseline.config.chunk_size },
    { label: "Overlap", value: (row: ExperimentView) => row.config.chunk_overlap, differs: (row: ExperimentView) => row.config.chunk_overlap !== baseline.config.chunk_overlap },
    { label: "BM25 b", value: (row: ExperimentView) => row.config.bm25_b, differs: (row: ExperimentView) => row.config.bm25_b !== baseline.config.bm25_b },
  ];
  if (selected.some((row) => row.config.rrf_k != null)) {
    measures.push({ label: "RRF k", value: (row) => row.config.rrf_k?.toString() ?? "—",
      differs: (row) => (row.config.rrf_k ?? null) !== (baseline.config.rrf_k ?? null) });
  }
  return (
    <div className="grid min-w-0 gap-5">
      <section aria-label="Validation comparison" className="grid min-w-0 gap-2">
        <h2 className="text-[15px] font-semibold">Validation comparison</h2>
        <p className="text-sm text-muted">Select up to four candidates to compare with the baseline.</p>
        {selected.length > 1 && (
          <div className="table-scroll min-w-0" tabIndex={0} role="region" aria-label="Side-by-side experiment comparison">
            <Table>
              <THead>
                <Th>Measure</Th>
                {selected.map((row) => <Th key={row.id}>{label(row, experiments.indexOf(row))}</Th>)}
              </THead>
              <tbody>
                {measures.map((measure) => (
                  <tr key={measure.label}>
                    <th scope="row" className="px-3 py-2 text-left font-medium">{measure.label}</th>
                    {selected.map((row) => (
                      <Td key={row.id}>
                        <span className="tnum">{measure.value(row)}</span>
                        {measure.differs?.(row) && <span className="ml-2 text-xs text-muted">Changed</span>}
                      </Td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </Table>
          </div>
        )}
      </section>
      <div className="grid gap-2">
        {experiments.map((row, index) => (
          <article key={row.id} className="rounded-md border border-line">
            <div className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
              <Button type="button" variant="ghost" aria-expanded={expanded === row.id}
                aria-controls={`experiment-${row.id}`}
                onClick={() => setExpanded(expanded === row.id ? null : row.id)}>
                {label(row, index)} <span className="capitalize text-muted">{row.status}</span>
              </Button>
              {row.kind === "candidate" && (
                <label className="flex min-h-8 items-center gap-2">
                  <input type="checkbox" checked={selectedIds.includes(row.id)}
                    disabled={selectedIds.length >= 4 && !selectedIds.includes(row.id)}
                    onChange={() => toggle(row.id)} />
                  <span>Compare<span className="sr-only"> {label(row, index)}</span></span>
                </label>
              )}
            </div>
            <div id={`experiment-${row.id}`} hidden={expanded !== row.id} className="border-t border-line p-3">
              {!row.validation && <p className="mb-2 text-sm text-muted">No validation results recorded.</p>}
              <ExperimentDetails row={row} />
            </div>
          </article>
        ))}
      </div>
    </div>
  );
}
