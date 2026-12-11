import { useInfiniteQuery, useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useMe } from "../../api/queries";
import { useSession } from "../../api/session";
import { Button } from "../../components/ui/Button";
import { Field, Input } from "../../components/ui/Input";
import { ProblemNotice } from "../../components/ui/Notice";
import { Select } from "../../components/ui/Select";
import { formatMicros } from "../../lib/budget";
import { Link } from "../../lib/router";
import type { ProjectScope } from "../../lib/types";

export function DurableKnowledgeTab({ scope, archived }: { scope: ProjectScope; archived: boolean }) {
  const { client } = useSession();
  const role = useMe().data?.workspace_roles?.[scope.workspaceId];
  const canBuild = !archived && (role === "owner" || role === "developer");
  const [selected, setSelected] = useState("");
  const [text, setText] = useState("");
  const [mode, setMode] = useState<"bm25" | "vector" | "hybrid">("vector");
  const [findingQuery, setFindingQuery] = useState("");
  const corpora = useInfiniteQuery({
    queryKey: ["knowledge-corpora", scope.workspaceId, scope.projectId],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) => client.listKnowledgeCorpusPage(scope, pageParam),
    getNextPageParam: page => page.next_cursor ?? undefined,
    retry: false,
  });
  const corpusItems = corpora.data?.pages.flatMap(page => page.items) ?? [];
  const corpus = corpusItems.find(item => item.id === selected)?.id ?? corpusItems[0]?.id;
  const index = useQuery({
    queryKey: ["knowledge-index", scope.workspaceId, scope.projectId, corpus],
    queryFn: () => client.knowledgeIndexStatus(scope, corpus!),
    enabled: Boolean(corpus),
    retry: false,
    refetchInterval: ({ state }) =>
      ["queued", "running", "reconciling"].includes(state.data?.status ?? "") ? 2000 : false,
  });
  const usage = useQuery({
    queryKey: ["knowledge-usage", scope.workspaceId, scope.projectId],
    queryFn: () => client.knowledgeUsage(scope),
    enabled: !!index.data && index.data.status !== "unconfigured",
    refetchInterval: ["queued", "running", "reconciling"].includes(index.data?.status ?? "") ? 5000 : false,
  });
  const build = useMutation({
    mutationFn: (id: string) => client.buildKnowledgeIndex(scope, id),
    onSuccess: async () => { await index.refetch(); void usage.refetch(); },
  });
  const search = useMutation({
    mutationFn: (input: { id: string; indexId: string; query: string; mode: typeof mode }) =>
      client.searchSources(scope, input.query, input.id, input.mode, input.indexId),
    onSettled: () => { void usage.refetch(); void index.refetch(); },
  });
  const findings = useMutation({ mutationFn: (query: string) => client.searchFindings(scope, query) });
  const busy = build.isPending || search.isPending;
  const readyIndex = index.data?.status === "ready" ? index.data : undefined;
  const supportedModes = index.data?.retrieval_modes ?? ["bm25", "vector", "hybrid"];
  const effectiveMode = supportedModes.includes(mode) ? mode : "bm25";
  const submitted = search.variables;
  const matchingSearch = !!submitted && submitted.id === corpus && submitted.indexId === readyIndex?.id
    && submitted.query === text.trim() && submitted.mode === effectiveMode;
  const matches = matchingSearch ? search.data : undefined;

  if (corpora.isPending) return <p role="status">Loading frozen corpora…</p>;
  if (corpora.isError && !corpora.data) return <ProblemNotice error={corpora.error} />;
  if (!corpus) return <p role="status">No frozen corpora are available in this project.</p>;

  return (
    <section aria-label="Knowledge search" className="studio-panel grid gap-4 p-4 sm:p-5">
      <header>
        <h2 className="text-[15px] font-semibold">Search indexed evidence</h2>
        <p className="mt-1 text-sm text-muted">Search the saved revisions in the selected corpus. An uploaded source is not searchable here until it is indexed.</p>
      </header>
      <Field label="Frozen corpus" htmlFor="knowledge-corpus">
        <Select id="knowledge-corpus" value={corpus} disabled={busy} onChange={(event) => {
          setSelected(event.target.value);
          build.reset();
          search.reset();
        }}>
          {corpusItems.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </Select>
      </Field>
      {corpora.hasNextPage && <div><Button disabled={corpora.isFetchingNextPage}
        onClick={() => void corpora.fetchNextPage()}>Load more corpora</Button></div>}
      {corpora.isFetchNextPageError && <ProblemNotice error={corpora.error} />}
      {index.isPending && <p role="status">Checking index…</p>}
      {index.isError && <div className="grid gap-2"><ProblemNotice error={index.error} />
        <div><Button onClick={() => void index.refetch()}>Retry index status</Button></div></div>}
      {index.data?.status === "unconfigured" && <p role="status">Knowledge indexing needs a configured OpenSearch service.</p>}
      {index.data?.status === "unbuilt" && <p role="status">This corpus has no index yet.</p>}
      {index.data?.status === "queued" && <p role="status">Waiting for an indexing worker.</p>}
      {index.data?.status === "running" && <p role="status">Indexing the frozen source revisions.</p>}
      {index.data?.status === "reconciling" && <p role="status">Recovering indexing after an interruption.</p>}
      {index.data?.status === "failed" && <p role="status">
        {index.data.error_code === "embedding_outcome_uncertain"
          ? "An interrupted embedding request needs operator reconciliation before indexing can continue."
          : index.data.error_code === "embedding_quota_exhausted"
            ? "The embedding route reached its daily limit. Retry after the quota resets."
            : index.data.error_code === "embedding_retry_exhausted"
              ? "The hosted embedding provider kept declining requests for this build."
            : index.data.error_code === "knowledge_source_no_vector_signal"
              ? "The local semantic profile could not represent a source chunk. Use a keyword-only index for this corpus."
              : "The indexing worker could not complete this build."}
      </p>}
      {canBuild && (index.data?.status === "unbuilt" || index.data?.status === "failed") && <div>
        <Button disabled={busy} onClick={() => { search.reset(); build.mutate(corpus); }}>
          {build.isPending ? "Queueing…" : index.data.status === "failed" ? "Retry index" : "Build index"}
        </Button>
      </div>}
      {readyIndex && <p role="status" className="text-sm text-muted">
        Index ready. <span className="tnum font-medium text-ink">{readyIndex.chunk_count.toLocaleString()}</span> {readyIndex.chunk_count === 1 ? "excerpt" : "excerpts"} indexed.
      </p>}
      {!!usage.data?.length && <details className="text-sm">
        <summary>Embedding usage</summary>
        <ul className="mt-2 grid gap-1">
          {usage.data.map(row => <li key={row.operation}>
            {row.operation === "indexing" ? "Indexing" : "Search"} · {row.calls} calls · {row.tokens} tokens · {formatMicros(row.spent_micros)}
            {row.unsettled_calls > 0 ? ` · ${row.unsettled_calls} unsettled (${formatMicros(row.reserved_micros)} reserved)` : ""}
          </li>)}
        </ul>
      </details>}
      {build.isError && <ProblemNotice error={build.error} />}
      {readyIndex && <form className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_minmax(8rem,10rem)_auto] sm:items-end" onSubmit={(event) => {
        event.preventDefault();
        if (!busy && text.trim()) search.mutate({ id: corpus, indexId: readyIndex.id, query: text.trim(), mode: effectiveMode });
      }}>
        <Field label="Search knowledge" htmlFor="knowledge-query">
          <Input id="knowledge-query" value={text} maxLength={1000} onChange={(event) => {
            setText(event.target.value);
            search.reset();
          }} />
        </Field>
        <Field label="Retrieval mode" htmlFor="knowledge-mode">
          <Select id="knowledge-mode" value={effectiveMode} disabled={busy} onChange={event => {
            setMode(event.target.value as typeof mode);
            search.reset();
          }}>
            {supportedModes.includes("vector") && <option value="vector">Semantic</option>}
            {supportedModes.includes("bm25") && <option value="bm25">Keyword</option>}
            {supportedModes.includes("hybrid") && <option value="hybrid">Hybrid</option>}
          </Select>
        </Field>
        <Button type="submit" disabled={busy || !text.trim()}>{search.isPending ? "Searching…" : "Search"}</Button>
      </form>}
      {search.isError && matchingSearch && <ProblemNotice error={search.error} />}
      {matches?.length === 0 && <p role="status">No matches found.</p>}
      {matches && matches.length > 0 && (
        <><p role="status">{matches.length} {matches.length === 1 ? "match" : "matches"} found.</p>
        <ul aria-label="Evidence excerpts" className="min-w-0 divide-y divide-line border-y border-line">
          {matches.map((hit) => <li key={hit.chunk_id} className="py-4">
            <blockquote className="whitespace-pre-wrap break-words text-sm">{hit.excerpt}</blockquote>
            <p className="mt-2 break-words text-xs font-semibold text-muted">{hit.source_name}</p>
            <details className="mt-1 text-xs text-muted">
              <summary className="w-fit cursor-pointer">Source version</summary>
              <code className="mt-1 block break-all">{hit.source_version_id}</code>
            </details>
          </li>)}
        </ul></>
      )}
      {index.data && index.data.status !== "unconfigured" && <details className="text-sm">
        <summary>Search research findings</summary>
        <form className="mt-2 grid gap-2 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-end" onSubmit={(event) => {
          event.preventDefault();
          if (findingQuery.trim() && !findings.isPending) findings.mutate(findingQuery.trim());
        }}>
          <Field label="Findings query" htmlFor="finding-query">
            <Input id="finding-query" value={findingQuery} maxLength={1000} onChange={(event) => {
              setFindingQuery(event.target.value);
              findings.reset();
            }} />
          </Field>
          <Button type="submit" disabled={!findingQuery.trim() || findings.isPending}>
            {findings.isPending ? "Searching…" : "Search findings"}
          </Button>
        </form>
        {findings.isError && <ProblemNotice error={findings.error} />}
        {findings.data?.length === 0 && <p role="status" className="mt-2">No findings matched.</p>}
        <ul className="mt-2 grid gap-2">
          {findings.data?.map(row => <li key={row.finding_id} className="break-words">
            <Link to={`/w/${scope.workspaceId}/p/${scope.projectId}/c/${row.campaign_id}`}
              className="font-semibold text-brand">{row.title}</Link>
            <p>{row.body}</p>
          </li>)}
        </ul>
      </details>}
    </section>
  );
}
