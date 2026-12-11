import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { sha256Hex } from "../../api/client";
import { refreshAfterMutation, useCorpora, useDatasets, useDatasetVersions, useMe, useProtocols } from "../../api/queries";
import { useSession } from "../../api/session";
import { Button } from "../../components/ui/Button";
import { Field, Input } from "../../components/ui/Input";
import { ProblemNotice } from "../../components/ui/Notice";
import { Chip } from "../../components/ui/Status";
import { Select } from "../../components/ui/Select";
import { useIdempotentAction } from "../../lib/idempotency";
import { Link } from "../../lib/router";
import type { ProjectScope } from "../../lib/types";
import { DevelopmentInputImportForm } from "./DevelopmentInputImportForm";

export function BenchmarksTab({ scope, archived, durable = false }: { scope: ProjectScope; archived: boolean; durable?: boolean }) {
  const { client } = useSession();
  const me = useMe();
  const queryClient = useQueryClient();
  const action = useIdempotentAction();
  const corpora = useCorpora(scope);
  const datasets = useDatasets(scope);
  const protocols = useProtocols(scope);
  const [name, setName] = useState("");
  const [existing, setExisting] = useState("");
  const [corpus, setCorpus] = useState("");
  const [classification, setClassification] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const [dataset, setDataset] = useState("");
  const [version, setVersion] = useState("");
  const [protocolName, setProtocolName] = useState("");
  const [gain, setGain] = useState("0.05");
  const [minimumQueries, setMinimumQueries] = useState("");
  const [maximumP95, setMaximumP95] = useState("");
  const [maximumQueryErrors, setMaximumQueryErrors] = useState("");
  const [maximumProviderCost, setMaximumProviderCost] = useState("");
  const [operator, setOperator] = useState<"bm25" | "semantic">("bm25");
  const versions = useDatasetVersions(scope, dataset);
  const role = me.data?.workspace_roles?.[scope.workspaceId];
  const writable = !archived && (role === "owner" || role === "developer");
  const scopeKey = [scope.workspaceId, scope.projectId];
  const importsKey = ["dataset-imports", ...scopeKey];
  const imports = useQuery({
    queryKey: importsKey,
    queryFn: () => client.listDatasetImports(scope),
    enabled: durable,
    refetchInterval: (query) => query.state.data?.some((row) => row.status === "queued") ? 2000 : false,
  });
  const readyImports = imports.data?.filter((row) => row.status === "ready").map((row) => row.id).join(",");
  useEffect(() => {
    if (!readyImports) return;
    void refreshAfterMutation(queryClient, ["datasets", scope.workspaceId, scope.projectId]);
    void refreshAfterMutation(queryClient, ["dataset-versions", scope.workspaceId, scope.projectId]);
  }, [queryClient, readyImports, scope.workspaceId, scope.projectId]);
  const datasetName = existing ? datasets.data?.items.find((item) => item.id === existing)?.name ?? "" : name.trim();
  const minimumGain = Number(gain);
  const queryFloor = durable && minimumQueries.trim() ? Number(minimumQueries) : undefined;
  const p95Limit = durable && maximumP95.trim() ? Number(maximumP95) : undefined;
  const errorLimit = durable && maximumQueryErrors.trim() ? Number(maximumQueryErrors) : undefined;
  const costLimit = durable && maximumProviderCost.trim() ? Number(maximumProviderCost) : undefined;
  const selectedVersion = versions.data?.items.find((item) => item.id === version);
  const selectedCorpus = corpora.data?.items.find((item) => item.id === corpus);

  const upload = useMutation({
    mutationFn: async (uploadFile: File) => {
      if (uploadFile.size > 2 * 1024 * 1024) throw new Error("Choose a JSONL file up to 2 MiB.");
      const form = new FormData();
      form.set("file", uploadFile);
      form.set("name", datasetName);
      form.set("corpus_version_id", corpus);
      form.set("data_classification", classification);
      if (existing) form.set("dataset_id", existing);
      const identity = JSON.stringify(["dataset", ...scopeKey, existing, datasetName, corpus, classification, await sha256Hex(uploadFile)]);
      return action.run(identity, (key) => client.importDataset(scope, form, key));
    },
    onSuccess: (row) => {
      setFile(null);
      if (fileInput.current) fileInput.current.value = "";
      if (!("splits" in row)) return refreshAfterMutation(queryClient, importsKey);
      setDataset(row.dataset_id);
      setVersion(row.id);
      void refreshAfterMutation(queryClient, ["dataset-versions", ...scopeKey, row.dataset_id]);
      return refreshAfterMutation(queryClient, ["datasets", ...scopeKey]);
    },
  });

  const create = useMutation({
    mutationFn: () => {
      const options = durable ? { operator, constraints: {
        minimum_queries: queryFloor, maximum_p95_query_ms: p95Limit,
        maximum_query_error_rate: errorLimit, maximum_query_provider_cost_micros: costLimit,
      } } : undefined;
      return action.run(JSON.stringify(["protocol", ...scopeKey, protocolName.trim(), version, minimumGain, options]),
        (key) => client.createProtocol(scope, protocolName.trim(), version, minimumGain, key, options));
    },
    onSuccess: () => {
      setProtocolName("");
      return refreshAfterMutation(queryClient, ["protocols", ...scopeKey]);
    },
  });
  const error = corpora.error ?? datasets.error ?? protocols.error ?? versions.error ?? imports.error;
  const canImport = !!(file && corpus && classification && datasetName) && !upload.isPending;
  const canCreate = !!(selectedVersion?.corpus_version_id && protocolName.trim() && gain.trim()) &&
    (queryFloor === undefined || (Number.isInteger(queryFloor) && queryFloor >= 1 && queryFloor <= 10000)) &&
    (p95Limit === undefined || (Number.isFinite(p95Limit) && p95Limit > 0 && p95Limit <= 120000)) &&
    (errorLimit === undefined || (Number.isFinite(errorLimit) && errorLimit >= 0 && errorLimit <= 1)) &&
    (costLimit === undefined || (Number.isInteger(costLimit) && costLimit >= 0 && costLimit <= 1e12)) &&
    Number.isFinite(minimumGain) && minimumGain >= 0 && minimumGain <= 1 && !create.isPending;

  return (
    <div className="grid min-w-0 gap-6">
      <header className="border-b border-line pb-4">
        <h2 className="text-[17px] font-semibold">Datasets and evaluation</h2>
        <p className="mt-1 text-sm text-muted">Browse versioned inputs for this project. Search benchmarks and general development datasets have different requirements.</p>
      </header>
      {error && <ProblemNotice error={error} />}
      {([
        ["corpora", corpora], ["datasets", datasets], ["protocols", protocols],
        ...(dataset ? [["dataset versions", versions] as const] : []),
        ...(durable ? [["dataset imports", imports] as const] : []),
      ] as const).map(([label, query]) => query.isError && (
        <section key={label} aria-label={`Could not load ${label}`} className="studio-panel grid justify-items-start gap-3 p-4">
          <ProblemNotice error={query.error} />
          <Button disabled={query.isFetching} onClick={() => void query.refetch()}>Retry {label}</Button>
        </section>
      ))}
      {durable && writable && <DevelopmentInputImportForm scope={scope} onQueued={() =>
        refreshAfterMutation(queryClient, importsKey)} />}
      <section className="studio-panel grid gap-3 p-4 sm:p-5" aria-label="Benchmark datasets">
        <h2 className="text-base font-semibold">Benchmark datasets</h2>
        <p className="text-sm text-muted">Use public or synthetic data. Search benchmarks pin a document corpus and three splits. Numeric development datasets do not require a corpus or a holdout.</p>
        {!!imports.data?.length && (
          <section aria-label="Recent dataset imports" className="grid gap-2">
            <h3 className="text-sm font-medium">Recent imports</h3>
            <ul aria-live="polite" className="divide-y divide-line border-y border-line">
              {imports.data.map(row => (
                <li key={row.id} className="grid gap-1 py-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="min-w-0 break-words text-sm">{row.name}</span>
                    <Chip tone={row.status === "ready" ? "positive" : row.status === "failed" ? "failure" : "neutral"}>
                      {row.status === "ready" ? "Dataset ready" : row.status === "queued" ? "Queued for preparation" : "Import failed"}
                    </Chip>
                  </div>
                  {row.status === "failed" && <p className="text-xs text-muted">Check that the project is active and the file matches the selected dataset format.</p>}
                </li>
              ))}
            </ul>
          </section>
        )}
        {writable && corpora.data?.items.length === 0 && <p className="text-sm text-muted">
          Save a corpus in <Link to={`/w/${scope.workspaceId}/p/${scope.projectId}?tab=knowledge`}>Knowledge</Link> before importing a search benchmark.
        </p>}
        {writable && !!corpora.data?.items.length && (
          <form className="grid min-w-0 gap-3" onSubmit={(event) => {
            event.preventDefault();
            if (canImport && file) upload.mutate(file);
          }}>
            <Field label="Dataset" htmlFor="benchmark-existing">
              <Select id="benchmark-existing" value={existing} onChange={(event) => setExisting(event.target.value)}>
                <option value="">Create a new dataset</option>
                {datasets.data?.items.filter((row) => row.latest.corpus_version_id).map((row) => <option key={row.id} value={row.id}>New version of {row.name}</option>)}
              </Select>
            </Field>
            {!existing && <Field label="Dataset name" htmlFor="benchmark-name">
              <Input id="benchmark-name" value={name} maxLength={120} onChange={(event) => setName(event.target.value)} />
            </Field>}
            <Field label="Corpus version" htmlFor="benchmark-corpus">
              <Select id="benchmark-corpus" value={corpus} onChange={(event) => setCorpus(event.target.value)}>
                <option value="">Choose the corpus used by the labels</option>
                {corpora.data?.items.map((row) => <option key={row.id} value={row.id}>{row.name} · {row.id.slice(0, 8)}</option>)}
              </Select>
            </Field>
            {selectedCorpus && (
              <details className="text-sm">
                <summary className="cursor-pointer">Document IDs in the selected corpus</summary>
                <ul className="mt-2 grid gap-1 break-all font-mono text-xs text-muted">
                  {selectedCorpus.documents.map((row) => <li key={row.document_id}>{row.document_id}</li>)}
                </ul>
              </details>
            )}
            <Field label="Data classification" htmlFor="benchmark-classification">
              <Select id="benchmark-classification" value={classification} onChange={(event) => setClassification(event.target.value)}>
                <option value="">Choose data classification</option><option value="synthetic">Synthetic</option><option value="public">Public</option>
              </Select>
            </Field>
            <Field label="Benchmark JSONL" htmlFor="benchmark-file" hint="Required fields per line: id, split, query, relevant_document_ids. Use source document IDs from the pinned corpus.">
              <Input ref={fileInput} id="benchmark-file" type="file" accept=".jsonl"
                onChange={(event) => setFile(event.target.files?.[0] ?? null)} />
            </Field>
            <div><Button variant="primary" type="submit" disabled={!canImport}>{upload.isPending ? "Importing…" : "Import benchmark"}</Button></div>
            {upload.isError && <ProblemNotice error={upload.error} />}
            {upload.isSuccess && "splits" in upload.data && (
              <p role="status" className="text-sm text-positive">Benchmark version imported.</p>
            )}
          </form>
        )}
        {datasets.isPending && <p role="status" className="text-sm text-muted">Loading datasets.</p>}
        {dataset && versions.isPending && <p role="status" className="text-sm text-muted">Loading dataset versions.</p>}
        <Field label="Browse dataset" htmlFor="benchmark-browse">
          <Select id="benchmark-browse" disabled={datasets.isPending || datasets.isError} value={dataset} onChange={(event) => {
            const selected = datasets.data?.items.find((row) => row.id === event.target.value);
            setDataset(selected?.id ?? "");
            setVersion(selected?.latest.id ?? "");
          }}>
            <option value="">Choose an imported dataset</option>
            {datasets.data?.items.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
          </Select>
        </Field>
        {dataset && <Field label="Dataset version" htmlFor="benchmark-version">
          <Select id="benchmark-version" disabled={versions.isPending || versions.isError} value={version} onChange={(event) => setVersion(event.target.value)}>
            <option value="">Choose a version</option>
            {versions.data?.items.map((row) => <option key={row.id} value={row.id}>{row.id.slice(0, 8)}</option>)}
          </Select>
        </Field>}
        {selectedVersion && <section aria-label="Selected dataset version" className="border-y border-line py-3">
          <h3 className="text-sm font-medium">{selectedVersion.corpus_version_id ? "Search benchmark" : "Development dataset"} version</h3>
          <ul className="divide-y divide-line">
            {selectedVersion.splits.map(split => (
              <li key={split.split} className="flex flex-wrap items-start justify-between gap-2 py-2 text-sm">
                <span className="capitalize">{split.split.replaceAll("_", " ")}</span>
                <span className="tnum">{split.question_count} {selectedVersion.corpus_version_id ? "questions" : "cases"}</span>
                <details className="w-full text-xs text-muted">
                  <summary className="w-fit cursor-pointer">Split checksum</summary>
                  <code className="mt-1 block break-all">{split.sha256}</code>
                </details>
              </li>
            ))}
          </ul>
        </section>}
      </section>
      <section className="studio-panel grid gap-3 p-4 sm:p-5" aria-label="Search evaluation protocols">
        <h2 className="text-base font-semibold">Search evaluation protocols</h2>
        <p className="text-sm text-muted">For retrieval campaigns only: pin one search benchmark version and a minimum Recall@10 gain. Other objectives use the evaluation setup in their research plan.</p>
        {writable && selectedVersion?.corpus_version_id && <form className="grid gap-3" onSubmit={(event) => {
          event.preventDefault();
          if (canCreate) create.mutate();
        }}>
          <Field label="Protocol name" htmlFor="protocol-name">
            <Input id="protocol-name" value={protocolName} maxLength={120} onChange={(event) => setProtocolName(event.target.value)} />
          </Field>
          <Field label="Minimum gain (0–1)" htmlFor="protocol-gain">
            <Input id="protocol-gain" inputMode="decimal" value={gain} onChange={(event) => setGain(event.target.value)} />
          </Field>
          {durable && <Field label="Minimum queries per evaluation (optional)" htmlFor="protocol-minimum-queries">
            <Input id="protocol-minimum-queries" type="number" min={1} max={10000} step={1}
              value={minimumQueries} onChange={(event) => setMinimumQueries(event.target.value)} />
          </Field>}
          {durable && <Field label="Retrieval operator" htmlFor="protocol-retrieval"
            hint="Semantic evaluation requires a verified local model on the ranking and evaluator workers.">
            <Select id="protocol-retrieval" value={operator}
              onChange={(event) => setOperator(event.target.value === "semantic" ? "semantic" : "bm25")}>
              <option value="bm25">BM25</option><option value="semantic">Local vector and hybrid</option>
            </Select>
          </Field>}
          {durable && <Field label="Maximum p95 query latency in ms (optional)" htmlFor="protocol-p95">
            <Input id="protocol-p95" type="number" min={0.001} max={120000} step="any"
              value={maximumP95} onChange={(event) => setMaximumP95(event.target.value)} />
          </Field>}
          {durable && <Field label="Maximum query error rate (optional)" htmlFor="protocol-error-rate"
            hint="Enter a fraction between 0 and 1. A value of 0 requires every query to succeed.">
            <Input id="protocol-error-rate" type="number" min={0} max={1} step="any"
              value={maximumQueryErrors} onChange={(event) => setMaximumQueryErrors(event.target.value)} />
          </Field>}
          {durable && <Field label="Maximum query provider cost in USD micros (optional)" htmlFor="protocol-query-cost"
            hint="Applies to provider fees for query serving. Local ranking has zero provider fees.">
            <Input id="protocol-query-cost" type="number" min={0} max={1e12} step={1}
              value={maximumProviderCost} onChange={(event) => setMaximumProviderCost(event.target.value)} />
          </Field>}
          <div><Button type="submit" variant="primary" disabled={!canCreate}>{create.isPending ? "Saving…" : "Save protocol"}</Button></div>
          {create.isError && <ProblemNotice error={create.error} />}
          {create.isSuccess && <p role="status" className="text-sm text-positive">Protocol saved and available in campaign setup.</p>}
        </form>}
        {writable && !selectedVersion && <p className="text-sm text-muted">Choose a search benchmark version to create a retrieval protocol.</p>}
        <ul className="grid gap-1 text-sm">
          {protocols.data?.items.map((row) => <li key={row.id}>{row.name} · Recall@10 · minimum gain {row.minimum_gain}
            {row.constraints?.minimum_queries != null && ` · minimum ${row.constraints.minimum_queries} queries`}
            {row.constraints?.maximum_p95_query_ms != null && ` · p95 ≤ ${row.constraints.maximum_p95_query_ms} ms`}
            {row.constraints?.maximum_query_error_rate != null && ` · max error rate ${row.constraints.maximum_query_error_rate}`}
            {row.constraints?.maximum_query_provider_cost_micros != null &&
              ` · max provider cost ${row.constraints.maximum_query_provider_cost_micros} micros`}</li>)}
        </ul>
      </section>
    </div>
  );
}
