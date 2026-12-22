import { useState } from "react";
import { ChevronDown, Files } from "lucide-react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useDevelopmentInputAvailability } from "../../api/queries";
import { useSession } from "../../api/session";
import { Button } from "../../components/ui/Button";
import { Input } from "../../components/ui/Input";
import { ProblemNotice } from "../../components/ui/Notice";
import type { ProjectScope, SourceVersionView } from "../../lib/types";

import { ApiError } from "../../lib/problem";
import type { ResearchPlan } from "../../lib/research";

export function SavedStudyInputs({ plan }: { plan: ResearchPlan }) {
  const data = plan.development_dataset;
  const reference = plan.python_reference_baseline;
  const documents = plan.source_version_ids ?? [];
  const grouping = plan.objective_understanding?.interpretation.dataset_group_features ?? [];
  if (!data && !reference && !documents.length && !plan.repo_context_id && !plan.snapshot_id && !grouping.length) return null;
  return <section aria-label="Saved plan inputs" className="grid min-w-0 gap-1 text-sm">
    {data && <p className="text-muted break-words">
      Development dataset: {data.name} (version {data.version_id.slice(0, 8)})
    </p>}
    {data?.verified_source && <p className="break-words">Verified source: {data.verified_source}</p>}
    {grouping.length > 0 && <div className="grid min-w-0 gap-1">
      <p className="font-medium">Reviewed dataset grouping</p>
      <ul aria-label="Grouping features" className="flex flex-wrap gap-x-4 gap-y-1">
        {grouping.map(feature => <li key={feature} className="min-w-0 [overflow-wrap:anywhere]"><code>{feature}</code></li>)}
      </ul>
      <p className="text-muted">Keep rows with the same values for these features in the same split. This requirement does not verify that the data was split or that evaluation is ready.</p>
    </div>}
    {reference && <p className="text-muted break-words">Saved reference baseline: <code>{reference.artifact_sha256.slice(0, 12)}</code>. This is a proposal, not an evaluation approval or score.</p>}
    {(data || reference || documents.length > 0 || plan.repo_context_id || plan.snapshot_id) && <details>
      <summary className="cursor-pointer font-medium">Saved inputs for revision {plan.revision}</summary>
      <p className="mt-1 text-muted">These versions are attached to the plan. Attachment alone is not evidence of use in a run.</p>
      <dl className="mt-2 grid gap-2 break-all">
        {reference && <><div><dt>Reference artifact ID</dt><dd><code>{reference.artifact_id}</code></dd></div>
          <div><dt>Reference object version</dt><dd><code>{reference.object_version}</code></dd></div>
          <div><dt>Reference SHA-256</dt><dd><code>{reference.artifact_sha256}</code></dd></div></>}
        {documents.map((id, index) => <div key={id}><dt>Document {index + 1} version</dt><dd><code>{id}</code></dd></div>)}
        {plan.repo_context_id && <div><dt>Repository context (metadata only)</dt><dd><code>{plan.repo_context_id}</code></dd></div>}
        {plan.snapshot_id && <div><dt>Source snapshot</dt><dd><code>{plan.snapshot_id}</code></dd></div>}
        {data && <><div><dt>Dataset version</dt><dd><code>{data.version_id}</code></dd></div>
          <div><dt>Dataset manifest SHA-256</dt><dd><code>{data.manifest_sha256}</code></dd></div></>}
      </dl>
    </details>}
  </section>;
}

export function StudyInputs({scope, python, disabled, onDocuments, onDataset, onPending}: {
  scope: ProjectScope; python: boolean; disabled: boolean;
  onDocuments: (ids: string[]) => void; onDataset: (id: string) => Promise<void>;
  onPending: (pending: boolean) => void;
}) {
  const {client} = useSession();
  const [open, setOpen] = useState(false);
  const importer = useDevelopmentInputAvailability(scope, python && open);
  const [picked, setPicked] = useState<SourceVersionView[]>([]);
  const [prepared, setPrepared] = useState(false);
  const catalog = useQuery({
    queryKey: ["study-documents", scope.workspaceId, scope.projectId],
    queryFn: () => client.listSources(scope), enabled: open,
  });
  function choose(rows: SourceVersionView[]) {
    setPicked(rows);
    setPrepared(false);
    onDocuments([]);
    onPending(rows.length > 0);
  }
  const operation = useMutation({
    mutationFn: async (input: File[] | File | "prepare") => {
      onPending(true);
      const wait = () => new Promise(resolve => setTimeout(resolve, 1500));
      if (input === "prepare") {
        const ids = picked.map(row => row.id);
        const corpus = await client.createCorpus(scope, "Study · " + picked[0]!.name.slice(0, 80), ids, crypto.randomUUID());
        let build = await client.buildKnowledgeIndex(scope, corpus.id);
        for (let i = 0; i < 80; i++) {
          if (build.status === "ready") {
            onDocuments(ids);
            setPrepared(true);
            onPending(false);
            return;
          }
          if (["unconfigured", "failed"].includes(build.status)) throw new Error("Document indexing is unavailable. Check project knowledge settings.");
          await wait();
          build = await client.knowledgeIndexStatus(scope, corpus.id);
        }
        throw new Error("Indexing is still pending. Check Project resources before retrying.");
      }
      if (Array.isArray(input)) {
        if (picked.length + input.length > 10) throw new Error("Select up to 10 documents.");
        const next = [...picked];
        for (const file of input) {
          if (!/\.(md|markdown|txt|csv|json|py|ts|js|yaml|yml|log)$/i.test(file.name) ||
              !file.size || file.size > 10 * 1024 * 1024) throw new Error("Choose nonempty UTF-8 text files up to 10 MiB each.");
          const markdown = /\.(md|markdown)$/i.test(file.name);
          const copy = new File([file], file.name, {type: markdown ? "text/markdown" : "text/plain"});
          const row = await client.uploadSource(scope, {file: copy, kind: markdown ? "markdown" : "text"}, crypto.randomUUID());
          if (!next.some(item => item.id === row.id)) next.push(row);
          choose([...next]);
        }
        void catalog.refetch();
        return;
      }
      if (!input.size || input.size > 256 * 1024) throw new Error("Choose a nonempty JSON development bundle up to 256 KiB.");
      const data = new FormData();
      data.set("name", input.name.slice(0,120));
      data.set("file", input);
      let job = await client.importDevelopmentInputs(scope, data, crypto.randomUUID());
      for (let i = 0; i < 80 && job.status === "queued"; i++) {
        await wait();
        job = await client.getDatasetImport(scope, job.id);
      }
      if (job.status !== "ready") throw new Error("Dataset import " + job.status + ". Check Project resources → Benchmarks.");
      await onDataset(job.id);
      onPending(Boolean(picked.length && !prepared));
    },
    onError: () => onPending(Boolean(picked.length && !prepared)),
  });
  const locked = disabled || operation.isPending;
  return <details className="research-options" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary><Files size={17} aria-hidden />Project documents{python ? " and dataset" : ""}
      {picked.length ? " · " + picked.length + (prepared ? " ready" : " to prepare") : ""}<ChevronDown size={16} aria-hidden /></summary>
    <div className="mt-3 grid min-w-0 grid-cols-1 gap-3">
      <p className="text-sm">Choose up to 10 documents. Selecting files uploads them to this project immediately. Use UTF-8 text or Markdown, up to 10 MiB per file.</p>
      <p className="text-sm text-muted">Preparing documents builds a search index and may use configured embedding services. Approved research may send excerpts to the model. Keep private scoring labels out of documents.</p>
      <Input type="file" multiple aria-label="Upload project documents" disabled={locked}
        accept=".md,.markdown,.txt,.csv,.json,.py,.ts,.js,.yaml,.yml,.log" onChange={e => {
          const files = Array.from(e.target.files ?? []); e.target.value = "";
          if (files.length) operation.mutate(files);
        }} />
      {catalog.isPending && open && <p role="status">Checking project documents…</p>}
      {catalog.error && <ProblemNotice error={catalog.error} />}
      <div className="grid max-h-48 gap-2 overflow-auto">
        {[...picked, ...(catalog.data?.items ?? []).filter(row => !picked.some(item => item.id === row.id))].map(row => {
          const checked = picked.some(item => item.id === row.id);
          return <label key={row.id}><input type="checkbox" checked={checked} disabled={locked || (!checked && picked.length >= 10)}
            onChange={() => choose(checked ? picked.filter(item => item.id !== row.id) : [...picked,row])} /> {row.name} · v{row.revision}</label>;
        })}
      </div>
      {!!picked.length && !prepared && <Button disabled={locked} onClick={() => operation.mutate("prepare")}>Prepare selected documents</Button>}
      {python && open && (importer.isError ? <div>
        <ProblemNotice error={importer.error} />
        <Button disabled={importer.isFetching} onClick={() => void importer.refetch()}>Check importer again</Button>
      </div> : importer.data !== true ? <p role="status">
        {importer.data === false
          ? "This project cannot import datasets yet. Check the trusted importer under Project resources → Benchmarks."
          : "Checking whether this project can import datasets."}
      </p> : <label>Upload development bundle (JSON, 256 KiB max)
        <Input disabled={locked} type="file" accept=".json" onChange={e => {
          const file = e.target.files?.[0]; e.target.value = "";
          if (file) operation.mutate(file);
        }} />
        <span className="block text-sm">Include source, feature_schema, features and development_cases. The evaluator keeps scoring answers separate.</span>
      </label>)}
      {operation.isPending && <p role="status">Preparing project inputs…</p>}
      {operation.error && <ProblemNotice error={operation.error} />}
      {operation.error instanceof ApiError && operation.error.code === "WORKSPACE_KNOWLEDGE_UNAVAILABLE" &&
        <p>Ask the local operator to check project knowledge storage and indexing before retrying. You can continue without documents if the objective allows it.</p>}
    </div>
  </details>;
}
