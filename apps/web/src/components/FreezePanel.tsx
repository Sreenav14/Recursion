import { Plus, Snowflake, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useCorpora, useProtocols, useSources } from "../api/queries";
import { useSession } from "../api/session";
import { formatMicrosExact } from "../lib/budget";
import { Link } from "../lib/router";
import { ApiError } from "../lib/problem";
import type {
  CandidateConfigInput,
  CampaignView,
  CorpusView,
  FreezeRequestInput,
  ProtocolView,
} from "../lib/types";
import { Button } from "./ui/Button";
import { DraftEditor } from "./DraftEditor";
import { Dialog } from "./ui/Dialog";
import { Field, Input, Textarea } from "./ui/Input";
import { Notice, ProblemNotice } from "./ui/Notice";
import { Select } from "./ui/Select";
import { useCampaignCommand } from "./useCampaignCommand";

interface DocRow {
  name: string;
  text: string;
  sourceVersion?: string;
}

interface QueryRow {
  id: string;
  text: string;
  /** Comma-separated document ids this query should retrieve. */
  labels: string;
}

interface CandidateRow {
  chunk_size: string;
  chunk_overlap: string;
  bm25_b: string;
}

function parseConfig(row: CandidateRow, errors: Record<string, string>, key: string): CandidateConfigInput | null {
  const chunk = intInRange(row.chunk_size, 128, 2048);
  const overlap = intInRange(row.chunk_overlap, 0, 256);
  const b = Number(row.bm25_b);
  if (chunk === null) errors[key] = "Chunk size must be an integer 128–2048.";
  else if (overlap === null) errors[key] = "Overlap must be an integer 0–256.";
  else if (overlap >= chunk) errors[key] = "Overlap must be smaller than the chunk size.";
  else if (!row.bm25_b.trim() || !Number.isFinite(b) || b < 0 || b > 1) errors[key] = "BM25 b must be between 0 and 1.";
  else return { chunk_size: chunk, chunk_overlap: overlap, retrieval_mode: "bm25", bm25_b: b };
  return null;
}

const blankCandidate = (): CandidateRow => ({
  chunk_size: "512",
  chunk_overlap: "64",
  bm25_b: "0.75",
});

/** A tiny, fully editable corpus so the freeze path is exercisable end to end. */
function exampleRows(): {
  documents: DocRow[];
  validation: QueryRow[];
  holdout: QueryRow[];
  candidates: CandidateRow[];
} {
  return {
    documents: [
      { name: "reset-guide", text: "To reset your password, open Settings, choose Security, then Reset password and follow the email link." },
      { name: "refund-policy", text: "Refunds are issued to the original payment method within 30 days of purchase. Contact support with your order number." },
      { name: "shipping-faq", text: "Orders ship within two business days. Tracking is emailed when the parcel leaves the warehouse." },
    ],
    validation: [
      { id: "v1", text: "How do I reset my password?", labels: "reset-guide" },
      { id: "v2", text: "How long do refunds take?", labels: "refund-policy" },
    ],
    holdout: [
      { id: "h1", text: "When will my order ship?", labels: "shipping-faq" },
      { id: "h2", text: "Where do I change my password?", labels: "reset-guide" },
    ],
    candidates: [
      blankCandidate(),
      { ...blankCandidate(), chunk_size: "256", chunk_overlap: "32" },
    ],
  };
}

function intInRange(text: string, min: number, max: number): number | null {
  if (!/^\d+$/.test(text.trim())) return null;
  const value = Number(text);
  return value >= min && value <= max ? value : null;
}

/**
 * Validate the freeze payload client-side with the SAME rules the
 * server enforces (FreezeRequest + CandidateConfig): unique document
 * ids, labelled queries in both splits, labels naming real documents,
 * chunk 128–2048, overlap 0–256 and < chunk size, and BM25 b in 0..1. The server remains
 * authoritative — a 422 still renders its field errors.
 */
export function buildFreezeRequest(
  documents: DocRow[],
  validation: QueryRow[],
  holdout: QueryRow[],
  candidates: CandidateRow[],
  baseline: CandidateRow = blankCandidate(),
  candidateLimit = Number.MAX_SAFE_INTEGER,
  corpus?: CorpusView,
  protocol?: ProtocolView,
): { request: FreezeRequestInput | null; errors: Record<string, string> } {
  const errors: Record<string, string> = {};

  const docMap: Record<string, string> = Object.create(null);
  const sourceVersions: Record<string, string> = Object.create(null);
  const docIds = new Set(corpus?.documents.map((document) => document.document_id));
  (corpus || protocol ? [] : documents).forEach((doc, i) => {
    const name = doc.name.trim();
    if (!name) errors[`doc-${i}`] = "Document id is required.";
    else if (docIds.has(name)) errors[`doc-${i}`] = `Duplicate document id "${name}".`;
    else if (!doc.sourceVersion && !doc.text.trim()) errors[`doc-${i}`] = "Enter text or choose an uploaded source.";
    else {
      docIds.add(name);
      if (doc.sourceVersion) sourceVersions[name] = doc.sourceVersion;
      else docMap[name] = doc.text;
    }
  });
  if (!protocol && (corpus ? docIds.size === 0 : documents.length === 0)) errors.documents = "Add at least one document.";

  const buildSplit = (rows: QueryRow[], prefix: string) => {
    const queries: Record<string, string> = Object.create(null);
    const labels: Record<string, string[]> = Object.create(null);
    const seen = new Set<string>();
    rows.forEach((row, i) => {
      const id = row.id.trim();
      const key = `${prefix}-${i}`;
      if (!id) errors[key] = "Query id is required.";
      else if (seen.has(id)) errors[key] = `Duplicate query id "${id}".`;
      else if (!row.text.trim()) errors[key] = "Query text is required.";
      else {
        const labelIds = row.labels.split(",").map((s) => s.trim()).filter(Boolean);
        if (labelIds.length === 0) errors[key] = "Name at least one relevant document.";
        else {
          const unknown = labelIds.filter((label) => !docIds.has(label));
          if (unknown.length > 0)
            errors[key] = `Labels name unknown documents: ${unknown.join(", ")}.`;
          else {
            seen.add(id);
            queries[id] = row.text;
            labels[id] = labelIds;
          }
        }
      }
    });
    if (rows.length === 0) errors[prefix] = "Add at least one query.";
    return { queries, labels };
  };

  const v = protocol ? null : buildSplit(validation, "validation");
  const h = protocol ? null : buildSplit(holdout, "holdout");

  const baselineConfig = parseConfig(baseline, errors, "baseline");
  const configs = candidates.map((row, i) => parseConfig(row, errors, `candidate-${i}`))
    .filter((config): config is CandidateConfigInput => config !== null);
  if (candidates.length === 0) errors.candidates = "Add at least one candidate configuration.";
  if (candidates.length > candidateLimit) errors.candidates = `At most ${candidateLimit} candidates can run.`;

  if (!baselineConfig || Object.keys(errors).length > 0) return { request: null, errors };
  return {
    request: {
      documents: docMap,
      baseline_config: baselineConfig,
      ...(protocol ? { protocol_id: protocol.id } : {
        ...(corpus ? { corpus_version_id: corpus.id } : { source_versions: sourceVersions }),
        validation_queries: v?.queries,
        holdout_queries: h?.queries,
        validation_labels: v?.labels,
        holdout_labels: h?.labels,
      }),
      candidates: configs,
    },
    errors,
  };
}

interface FreezePanelProps {
  campaign: CampaignView;
  streamStale: boolean;
}

/**
 * Freeze surface (draft, not yet frozen). Freezing seals the corpus,
 * both evaluation splits and the candidate set into the campaign's
 * fingerprint; after it, the campaign can start and its inputs can no
 * longer change. The freeze command carries the FreezeRequest body
 * with the standard Idempotency-Key + If-Match gate.
 */
export function FreezePanel({ campaign, streamStale }: FreezePanelProps) {
  const scope = {
    workspaceId: campaign.workspace_id,
    projectId: campaign.project_id,
    campaignId: campaign.id,
  };
  const { run, pending, problem } = useCampaignCommand(scope);
  const editable = campaign.status === "draft" && !campaign.frozen;
  const sourceCatalog = useSources(scope, editable);
  const corpora = useCorpora(scope, editable);
  const protocols = useProtocols(scope, editable);
  const [protocol, setProtocol] = useState<ProtocolView>();
  const [corpus, setCorpus] = useState<CorpusView>();
  const [step, setStep] = useState(0);
  const stepHeading = useRef<HTMLHeadingElement>(null);
  const focusStep = useRef(false);
  const [documents, setDocuments] = useState<DocRow[]>([{ name: "", text: "" }]);
  const [validation, setValidation] = useState<QueryRow[]>([{ id: "", text: "", labels: "" }]);
  const [holdout, setHoldout] = useState<QueryRow[]>([{ id: "", text: "", labels: "" }]);
  const [candidates, setCandidates] = useState<CandidateRow[]>([blankCandidate()]);
  const [baseline, setBaseline] = useState<CandidateRow>(() => {
    const config = campaign.baseline_config;
    return config ? { chunk_size: String(config.chunk_size), chunk_overlap: String(config.chunk_overlap),
      bm25_b: String(config.bm25_b) } : blankCandidate();
  });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [confirming, setConfirming] = useState<{ view: CampaignView; request: FreezeRequestInput } | null>(null);
  const { client } = useSession();
  const queryClient = useQueryClient();
  const preview = useMutation({
    mutationFn: ({ protocolId, config }: { protocolId: string; config: CandidateConfigInput }) =>
      client.previewBaseline(scope, protocolId, config),
  });
  const proposal = useMutation({
    mutationFn: ({ protocolId, config, revision }: {
      protocolId: string; config: CandidateConfigInput; revision: string;
    }) => client.proposeCandidate(scope, protocolId, config, revision),
    onSettled: () => queryClient.invalidateQueries({
      queryKey: ["campaign-budget", scope.workspaceId, scope.projectId, scope.campaignId],
    }),
  });
  const comparison = useMutation({
    mutationFn: ({ protocolId, baseline, candidate }: {
      protocolId: string; baseline: CandidateConfigInput; candidate: CandidateConfigInput;
    }) => client.compareDevelopment(scope, protocolId, baseline, candidate),
  });

  useEffect(() => {
    if (focusStep.current) {
      stepHeading.current?.focus();
      focusStep.current = false;
    }
  }, [step]);
  if (!editable) return null;

  const serverFieldErrors =
    problem instanceof ApiError ? problem.fieldErrors() : {};

  const steps = ["Inputs", "Objective", "Limits", "Review"];
  const go = (next: number) => {
    if (step === next) return;
    focusStep.current = true;
    setStep(next);
  };
  const payload = (limit = campaign.candidate_limit) =>
    buildFreezeRequest(documents, validation, holdout, candidates, baseline, limit, corpus, protocol);
  const previewConfig = protocol ? parseConfig(baseline, {}, "baseline") : null;
  const currentPreview = preview.variables?.protocolId === protocol?.id
    && JSON.stringify(preview.variables?.config) === JSON.stringify(previewConfig);
  const currentProposal = proposal.variables?.protocolId === protocol?.id
    && proposal.variables?.revision === campaign.row_version
    && JSON.stringify(proposal.variables?.config) === JSON.stringify(previewConfig);
  const proposed = currentProposal ? proposal.data?.config : null;
  const currentComparison = comparison.variables?.protocolId === protocol?.id
    && JSON.stringify(comparison.variables?.baseline) === JSON.stringify(previewConfig)
    && JSON.stringify(comparison.variables?.candidate) === JSON.stringify(proposed);
  const alreadyListed = proposed && candidates.some((row) => {
    const config = parseConfig(row, {}, "");
    return config?.chunk_size === proposed.chunk_size && config?.chunk_overlap === proposed.chunk_overlap
      && config?.bm25_b === proposed.bm25_b;
  });
  const inputErrors = (messages: Record<string, string>) => Object.fromEntries(Object.entries(messages)
    .filter(([key]) => key.startsWith("doc") || key.startsWith("validation") || key.startsWith("holdout")));
  const continueInputs = () => {
    const local = inputErrors(payload().errors);
    setErrors(local);
    if (Object.keys(local).length === 0) go(1);
  };
  const continueLimits = (view: CampaignView) => {
    const result = payload(view.candidate_limit);
    setErrors(result.errors);
    if (result.request) go(3);
  };
  const attemptFreeze = () => {
    const { request, errors: local } = payload();
    setErrors(local);
    if (!request) {
      go(Object.keys(inputErrors(local)).length ? 0 : 2);
      return;
    }
    setConfirming({ view: campaign, request });
  };

  const doFreeze = async () => {
    if (!confirming || streamStale) return;
    setConfirming(null);
    await run("freeze", confirming.view, confirming.request);
  };

  const loadExample = () => {
    const ex = exampleRows();
    setProtocol(undefined);
    setCorpus(undefined);
    setDocuments(ex.documents);
    setValidation(ex.validation);
    setHoldout(ex.holdout);
    setCandidates(ex.candidates.slice(0, campaign.candidate_limit));
    setErrors({});
  };

  const configFields = (row: CandidateRow, key: string, onChange: (row: CandidateRow) => void) => (
    <div className="grid gap-2 sm:grid-cols-3">
      <Field label="Chunk size (characters)" htmlFor={`${key}-chunk`} error={errors[key]}>
        <Input id={`${key}-chunk`} inputMode="numeric" value={row.chunk_size}
          onChange={(e) => onChange({ ...row, chunk_size: e.target.value })} />
      </Field>
      <Field label="Overlap (characters)" htmlFor={`${key}-overlap`}>
        <Input id={`${key}-overlap`} inputMode="numeric" value={row.chunk_overlap}
          onChange={(e) => onChange({ ...row, chunk_overlap: e.target.value })} />
      </Field>
      <Field label="BM25 length weight" htmlFor={`${key}-b`}>
        <Input id={`${key}-b`} inputMode="decimal" value={row.bm25_b}
          onChange={(e) => onChange({ ...row, bm25_b: e.target.value })} />
      </Field>
    </div>
  );

  const querySection = (
    title: string,
    rows: QueryRow[],
    setRows: (rows: QueryRow[]) => void,
    prefix: string,
  ) => (
    <fieldset className="grid gap-3">
      <legend className="text-[13px] font-semibold">{title}</legend>
      {errors[prefix] ? (
        <p role="alert" className="text-xs text-failure">{errors[prefix]}</p>
      ) : null}
      {rows.map((row, i) => (
        <div key={i} className="grid gap-2 rounded-md border border-line p-3">
          <div className="grid grid-cols-[1fr_2fr] gap-2">
            <Field label="Query id" htmlFor={`${prefix}-id-${i}`} error={errors[`${prefix}-${i}`]}>
              <Input
                id={`${prefix}-id-${i}`}
                value={row.id}
                onChange={(e) => setRows(rows.map((r, j) => (j === i ? { ...r, id: e.target.value } : r)))}
                placeholder="q1"
              />
            </Field>
            <Field label="Query text" htmlFor={`${prefix}-text-${i}`}>
              <Input
                id={`${prefix}-text-${i}`}
                value={row.text}
                onChange={(e) => setRows(rows.map((r, j) => (j === i ? { ...r, text: e.target.value } : r)))}
                placeholder="What should this retrieve?"
              />
            </Field>
          </div>
          {corpus ? (
            <fieldset className="grid gap-1">
              <legend className="text-sm">Relevant corpus documents</legend>
              {corpus.documents.map((document) => {
                const ids = row.labels.split(",").map((value) => value.trim()).filter(Boolean);
                const label = sourceCatalog.data?.items.find((item) => item.source_id === document.document_id)?.name
                  ?? document.document_id;
                return (
                  <label key={document.document_id} className="flex items-center gap-2 text-sm">
                    <input type="checkbox" className="shrink-0" checked={ids.includes(document.document_id)}
                      onChange={(event) => {
                        const next = event.target.checked ? [...ids, document.document_id]
                          : ids.filter((id) => id !== document.document_id);
                        setRows(rows.map((r, j) => j === i ? { ...r, labels: next.join(",") } : r));
                      }} />
                    <span className="break-all">{label}</span>
                  </label>
                );
              })}
            </fieldset>
          ) : <Field
            label="Relevant document ids (comma-separated)"
            htmlFor={`${prefix}-labels-${i}`}
            hint="For local development, use public or synthetic labels."
          >
            <Input
              id={`${prefix}-labels-${i}`}
              value={row.labels}
              onChange={(e) => setRows(rows.map((r, j) => (j === i ? { ...r, labels: e.target.value } : r)))}
              placeholder="reset-guide"
            />
          </Field>}
          <div>
            <Button
              variant="ghost"
              disabled={rows.length <= 1}
              onClick={() => setRows(rows.filter((_, j) => j !== i))}
            >
              <Trash2 size={14} /> Remove query
            </Button>
          </div>
        </div>
      ))}
      <div>
        <Button onClick={() => setRows([...rows, { id: "", text: "", labels: "" }])}>
          <Plus size={14} /> Add query
        </Button>
      </div>
    </fieldset>
  );

  return (
    <section aria-label="Campaign setup" className="grid min-w-0 gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-[15px] font-semibold">Campaign setup</h2>
        {step === 0 && <Button variant="ghost" onClick={loadExample}>
          Load a tiny example
        </Button>}
      </div>
      <ol className="grid grid-cols-2 gap-2 text-sm sm:grid-cols-4" aria-label="Setup steps">
        {steps.map((title, index) => <li key={title} aria-current={index === step ? "step" : undefined}
          className={index === step ? "font-semibold text-brand" : "text-muted"}>{index + 1}. {title}</li>)}
      </ol>
      <h3 ref={stepHeading} tabIndex={-1} className="text-base font-semibold">{steps[step]}</h3>
      {problem && Object.keys(serverFieldErrors).length === 0 ? (
        <ProblemNotice error={problem} />
      ) : null}
      {Object.keys(serverFieldErrors).length > 0 ? (
        <Notice tone="failure">
          The server rejected the freeze payload:
          <ul className="mt-1 list-disc pl-5">
            {Object.entries(serverFieldErrors).map(([field, message]) => (
              <li key={field}>
                <span className="font-mono text-xs">{field}</span>: {message}
              </li>
            ))}
          </ul>
        </Notice>
      ) : null}

      {step === 0 && <>
      <p className="text-sm text-muted">Use public or synthetic queries and labels in this development workspace.</p>
      {protocols.isError && <ProblemNotice error={protocols.error} />}
      <Field label="Evaluation protocol" htmlFor="setup-protocol">
        <Select id="setup-protocol" value={protocol?.id ?? ""} onChange={(event) => {
          setProtocol(protocols.data?.items.find((item) => item.id === event.target.value));
          setErrors({});
        }}>
          <option value="">Configure evaluation inputs manually</option>
          {protocols.data?.items.map((item) => <option key={item.id} value={item.id}>{item.name} · {item.id.slice(0, 8)}</option>)}
        </Select>
      </Field>
      {protocol ? <p className="text-sm text-muted">
        {protocol.splits.map((split) => `${split.question_count} ${split.split}`).join(" · ")} queries · minimum gain {protocol.minimum_gain}
      </p> : <>
      {corpora.isError && <ProblemNotice error={corpora.error} />}
      {corpora.isPending && <p className="text-xs text-muted">Loading saved corpora…</p>}
      {!corpora.isPending && corpora.data?.items.length === 0 && (
        <p className="text-xs text-muted">Save a reusable set of revisions in{" "}
          <Link to={`/w/${scope.workspaceId}/p/${scope.projectId}?tab=knowledge`}>project Knowledge</Link>.
        </p>
      )}
      {((corpora.data?.items.length ?? 0) > 0 || corpus) && (
        <Field label="Corpus version" htmlFor="setup-corpus" hint="A saved corpus keeps the exact revisions selected in Knowledge.">
          <Select id="setup-corpus" value={corpus?.id ?? ""} onChange={(event) => {
            setCorpus(corpora.data?.items.find((item) => item.id === event.target.value));
            setValidation(validation.map((row) => ({ ...row, labels: "" })));
            setHoldout(holdout.map((row) => ({ ...row, labels: "" })));
            setErrors({});
          }}>
            <option value="">Enter documents or select revisions individually</option>
            {corpora.data?.items.map((item) => (
              <option key={item.id} value={item.id}>{item.name} · {item.documents.length} documents · {item.id.slice(0, 8)}</option>
            ))}
          </Select>
        </Field>
      )}
      {corpus && <p className="text-sm text-muted">{corpus.documents.length} pinned documents in {corpus.name}.</p>}
      {!corpus && <fieldset className="grid gap-3">
        <legend className="text-[13px] font-semibold">Documents</legend>
        {errors.documents ? (
          <p role="alert" className="text-xs text-failure">{errors.documents}</p>
        ) : null}
        {documents.map((doc, i) => (
          <div key={i} className="grid gap-2 rounded-md border border-line p-3">
            <Field label="Document id" htmlFor={`doc-name-${i}`} error={errors[`doc-${i}`]}>
              <Input
                id={`doc-name-${i}`}
                value={doc.name}
                onChange={(e) =>
                  setDocuments(documents.map((d, j) => (j === i ? { ...d, name: e.target.value } : d)))
                }
                placeholder="reset-guide"
              />
            </Field>
            {(doc.sourceVersion || (sourceCatalog.data?.items.length ?? 0) > 0) && (
              <Field label="Uploaded source revision" htmlFor={`doc-source-${i}`}>
                <Select id={`doc-source-${i}`} value={doc.sourceVersion ?? ""} onChange={(e) => {
                  const version = sourceCatalog.data?.items.find((item) => item.id === e.target.value);
                  setDocuments(documents.map((d, j) => j === i ? {
                    ...d, sourceVersion: version?.id, name: d.name || version?.source_id || "",
                  } : d));
                }}>
                  <option value="">Enter document text</option>
                  {doc.sourceVersion && !sourceCatalog.data?.items.some((item) => item.id === doc.sourceVersion) && (
                    <option value={doc.sourceVersion}>Previously selected revision</option>
                  )}
                  {sourceCatalog.data?.items.map((item) => (
                    <option key={item.id} value={item.id}>{item.name} · revision {item.revision}</option>
                  ))}
                </Select>
              </Field>
            )}
            {!doc.sourceVersion && <Field label="Document text" htmlFor={`doc-text-${i}`}>
              <Textarea
                id={`doc-text-${i}`}
                rows={3}
                value={doc.text}
                onChange={(e) =>
                  setDocuments(documents.map((d, j) => (j === i ? { ...d, text: e.target.value } : d)))
                }
                placeholder="The document's full text…"
              />
            </Field>}
            <div>
              <Button
                variant="ghost"
                disabled={documents.length <= 1}
                onClick={() => setDocuments(documents.filter((_, j) => j !== i))}
              >
                <Trash2 size={14} /> Remove document
              </Button>
            </div>
          </div>
        ))}
        <div>
          <Button onClick={() => setDocuments([...documents, { name: "", text: "" }])}>
            <Plus size={14} /> Add document
          </Button>
        </div>
      </fieldset>}

      {querySection("Validation queries", validation, setValidation, "validation")}
      {querySection("Holdout queries", holdout, setHoldout, "holdout")}
      </>}
      <div><Button variant="primary" onClick={continueInputs}>Continue to objective</Button></div>
      </>}

      {step === 2 && <>
      <fieldset className="grid gap-3">
        <legend className="text-[13px] font-semibold">Baseline BM25 configuration</legend>
        {configFields(baseline, "baseline", setBaseline)}
        {protocol && <>
          <div><Button disabled={!previewConfig || preview.isPending} onClick={() => {
            if (previewConfig) preview.mutate({ protocolId: protocol.id, config: previewConfig });
          }}>{preview.isPending ? "Checking baseline…" : "Check development queries"}</Button></div>
          {currentPreview && preview.isError && <ProblemNotice error={preview.error} />}
          {currentPreview && preview.data && <div className="grid gap-2 text-sm">
            <p>{preview.data.questions_with_misses} of {preview.data.questions_checked} checked queries missed a relevant document.
              The development split has {preview.data.development_questions} queries.</p>
            {preview.data.examples.map((example) => <details key={example.query_id}>
              <summary>{example.query}</summary>
              <p>Query ID {example.query_id}</p>
              {([["Missed", example.missed], ["Retrieved in rank order", example.retrieved]] as const)
                .map(([label, docs]) => <div key={label}>
                  <p>{label}</p>
                  {docs.length ? <ul>{docs.map((doc) => <li key={doc.document_id}>
                    {doc.name} · version <code>{doc.source_version_id}</code>
                  </li>)}</ul> : <p>No documents</p>}
                </div>)}
            </details>)}
          </div>}
          {currentPreview && !!preview.data?.examples.length && <div className="grid gap-2 text-sm">
            <p>Requesting a proposal sends the objective, sampled query text and document IDs to the configured model provider.</p>
            <div><Button disabled={proposal.isPending || !previewConfig} onClick={() => {
              if (previewConfig) proposal.mutate({ protocolId: protocol.id, config: previewConfig, revision: campaign.row_version });
            }}>{proposal.isPending ? "Requesting proposal…" : "Request candidate proposal"}</Button></div>
            {currentProposal && proposal.isError && <ProblemNotice error={proposal.error} />}
            {currentProposal && proposal.data && <>
              <p>{proposal.data.summary}</p>
              <p>Development queries supplied {proposal.data.evidence_query_ids.join(", ")}</p>
              {proposed ? <>
                <p>Chunk size {proposed.chunk_size} · overlap {proposed.chunk_overlap} · BM25 b {proposed.bm25_b}</p>
                <div><Button disabled={comparison.isPending || !previewConfig} onClick={() => {
                  if (previewConfig) comparison.mutate({ protocolId: protocol.id, baseline: previewConfig, candidate: proposed });
                }}>{comparison.isPending ? "Comparing…" : "Compare on development queries"}</Button></div>
                {currentComparison && comparison.isError && <ProblemNotice error={comparison.error} />}
                {currentComparison && comparison.data && <>
                  <p>Of {comparison.data.questions_checked} checked queries, {comparison.data.improved} retrieved more
                    relevant documents and {comparison.data.regressed} retrieved fewer.</p>
                  {comparison.data.examples.map((example) => <details key={example.query_id}>
                    <summary>{example.query}</summary>
                    {([["Gained", example.gained], ["Lost", example.lost]] as const).map(([label, docs]) =>
                      docs.length > 0 && <div key={label}><p>{label}</p><ul>
                        {docs.map((doc) => <li key={doc.document_id}>{doc.name} · version <code>{doc.source_version_id}</code></li>)}
                      </ul></div>)}
                  </details>)}
                </>}
                <div><Button disabled={!!alreadyListed} onClick={() => {
                  const row = { chunk_size: String(proposed.chunk_size), chunk_overlap: String(proposed.chunk_overlap),
                    bm25_b: String(proposed.bm25_b) };
                  setCandidates(candidates.length >= campaign.candidate_limit ? [row, ...candidates.slice(1)] : [...candidates, row]);
                }}>{candidates.length >= campaign.candidate_limit ? "Replace first candidate" : "Add proposed candidate"}</Button></div>
              </> : <p>The model returned no distinct BM25 candidate.</p>}
            </>}
          </div>}
        </>}
      </fieldset>

      <fieldset className="grid gap-3">
        <legend className="text-[13px] font-semibold">Candidate configurations</legend>
        {errors.candidates ? (
          <p role="alert" className="text-xs text-failure">{errors.candidates}</p>
        ) : null}
        {candidates.map((row, i) => (
          <div key={i} className="grid gap-2 rounded-md border border-line p-3">
            {configFields(row, `candidate-${i}`, (value) => {
              setCandidates(candidates.map((candidate, index) => index === i ? value : candidate));
            })}
            <div>
              <Button
                variant="ghost"
                disabled={candidates.length <= 1}
                onClick={() => setCandidates(candidates.filter((_, j) => j !== i))}
              >
                <Trash2 size={14} /> Remove candidate
              </Button>
            </div>
          </div>
        ))}
        <div>
          <Button disabled={candidates.length >= campaign.candidate_limit}
            onClick={() => setCandidates([...candidates, blankCandidate()])}>
            <Plus size={14} /> Add candidate
          </Button>
        </div>
      </fieldset>
      </>}

      {(step === 1 || step === 2) && <DraftEditor campaign={campaign}
        step={step === 1 ? "objective" : "limits"} blocked={streamStale}
        pinnedGain={protocol?.minimum_gain}
        onContinue={step === 1 ? () => go(2) : continueLimits} />}

      {step === 3 && <>
      <dl className="grid grid-cols-2 gap-3 rounded-md border border-line p-4 text-sm">
        {[
          ["Objective", campaign.objective],
          ["Hypothesis", campaign.hypothesis],
          ["Corpus", protocol?.corpus_version_id ?? (corpus ? `${corpus.name} · ${corpus.id}` : `${documents.length} documents`)],
          ["Evaluation", protocol ? `${protocol.name} · Recall@10` : `${validation.length} validation · ${holdout.length} holdout queries · Recall@10`],
          ["Budget cap", formatMicrosExact(campaign.budget_limit_micros)],
          ["Minimum gain", protocol?.minimum_gain ?? campaign.minimum_gain],
          ["Baseline BM25", `Chunk ${baseline.chunk_size} · overlap ${baseline.chunk_overlap} · b ${baseline.bm25_b}`],
          ["Candidates", `${candidates.length} of ${campaign.candidate_limit} allowed`],
        ].map(([label, value]) => (
          <div className="min-w-0" key={label}><dt className="text-xs text-muted">{label}</dt>
            <dd className="break-words">{value}</dd></div>
        ))}
      </dl>
      {protocol ? <p className="break-all text-sm text-muted">Benchmark version {protocol.dataset_version_id}</p> : <details className="text-sm">
        <summary className="cursor-pointer">Document references</summary>
        <ul className="mt-2 grid gap-1 text-muted">
          {corpus ? corpus.documents.map((document) => (
            <li key={document.document_id} className="break-all">
              {sourceCatalog.data?.items.find((item) => item.source_id === document.document_id)?.name ?? document.document_id}
              {" · revision "}{document.source_version_id}
            </li>
          )) : documents.map((document) => (
            <li key={document.name.trim()} className="break-all">
              {document.name.trim()}{document.sourceVersion ? ` · revision ${document.sourceVersion}` : " · inline text"}
            </li>
          ))}
        </ul>
      </details>}
      <ul className="grid gap-1 text-sm text-muted" aria-label="Candidate settings to freeze">
        {candidates.map((row, index) => <li key={index}>
          Candidate {index + 1} · chunk {row.chunk_size} · overlap {row.chunk_overlap} · BM25 b {row.bm25_b}
        </li>)}
      </ul>
      <div>
        <span
          title={
            streamStale
              ? "The event stream is stale; commands unlock once the snapshot reconciles."
              : undefined
          }
        >
          <Button variant="primary" disabled={streamStale || pending !== null} onClick={attemptFreeze}>
            <Snowflake size={15} /> {pending === "freeze" ? "Freezing…" : "Freeze campaign"}
          </Button>
        </span>
      </div>
      </>}
      {step > 0 && <div><Button variant="ghost" onClick={() => go(step - 1)}>Back</Button></div>}

      <Dialog
        open={confirming !== null}
        title="Freeze this campaign?"
        onClose={() => setConfirming(null)}
        footer={
          <>
            <Button onClick={() => setConfirming(null)}>Keep editing</Button>
            <Button variant="primary" disabled={streamStale} onClick={() => void doFreeze()}>
              Freeze inputs
            </Button>
          </>
        }
      >
        <p className="text-sm text-muted">
          The corpus, both query splits with their labels, and the{" "}
          {candidates.length} candidate configuration
          {candidates.length === 1 ? "" : "s"} are sealed into the
          campaign fingerprint. After freezing, you can start the campaign with these inputs.
        </p>
      </Dialog>
    </section>
  );
}
