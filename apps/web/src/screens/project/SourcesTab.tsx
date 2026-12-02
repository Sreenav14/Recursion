import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useRef, useState } from "react";
import { useSession } from "../../api/session";
import { refreshAfterMutation, useMe, useSources, useSourceVersions } from "../../api/queries";
import { sha256Hex } from "../../api/client";
import { useIdempotentAction } from "../../lib/idempotency";
import type { ProjectScope } from "../../lib/types";
import { Button } from "../../components/ui/Button";
import { EmptyState } from "../../components/ui/EmptyState";
import { Field, Input } from "../../components/ui/Input";
import { ProblemNotice } from "../../components/ui/Notice";
import { Select } from "../../components/ui/Select";
import { Chip } from "../../components/ui/Status";
import { CorpusCatalog } from "./CorpusCatalog";

/**
 * Knowledge sources (handoff §5). Upload is UTF-8 text/Markdown only,
 * bounded at 10 MiB by the server (413/415/422 surface as problems).
 * The catalog belongs to the current project, including earlier uploads.
 */
export function SourcesTab({ scope, archived, semanticSearch }: {
  scope: ProjectScope; archived: boolean; semanticSearch?: ReactNode;
}) {
  const { client } = useSession();
  const role = useMe().data?.workspace_roles?.[scope.workspaceId];
  const canUpload = !archived && (role === "owner" || role === "developer");
  const queryClient = useQueryClient();
  const catalog = useSources(scope);
  const sources = catalog.data?.items ?? [];
  const [selectedSource, setSelectedSource] = useState<string | null>(null);
  const history = useSourceVersions(scope, selectedSource);
  const action = useIdempotentAction();

  const refresh = (sourceId: string) => {
    void refreshAfterMutation(queryClient, ["sources", scope.workspaceId, scope.projectId]);
    void refreshAfterMutation(queryClient, ["source-versions", scope.workspaceId, scope.projectId, sourceId]);
  };

  const [name, setName] = useState("");
  const [kind, setKind] = useState<"text" | "markdown">("text");
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [lookupId, setLookupId] = useState("");
  const [lookupError, setLookupError] = useState<unknown>(null);
  const [searchText, setSearchText] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  const search = useMutation({ mutationFn: (text: string) => client.searchSources(scope, text) });

  const upload = useMutation({
    mutationFn: async () => {
      const source = { file: file!, name: name.trim() || file!.name, kind };
      const identity = JSON.stringify([scope.workspaceId, scope.projectId, source.name, kind, await sha256Hex(source.file)]);
      return action.run(`upload-source:${identity}`, (key) => client.uploadSource(scope, source, key));
    },
    onSuccess: (view) => {
      refresh(view.source_id);
      setFile(null);
      setName("");
      setError(null);
      if (fileInput.current) fileInput.current.value = "";
    },
    onError: (err) => setError(err),
  });

  const newVersion = useMutation({
    mutationFn: async (input: { sourceId: string; file: File }) => {
      const identity = `${input.sourceId}:${await sha256Hex(input.file)}`;
      return action.run(`upload-version:${identity}`, (key) => client.uploadSourceVersion(scope, input.sourceId, input.file, key));
    },
    onSuccess: (view) => {
      refresh(view.source_id);
      setError(null);
    },
    onError: (err) => setError(err),
  });

  const lookup = useMutation({
    mutationFn: () => client.getSource(scope, lookupId.trim()),
    onSuccess: (view) => {
      setSelectedSource(view.source_id);
      setLookupError(null);
    },
    onError: (err) => setLookupError(err),
  });

  return (
    <div className="grid gap-8">
      {canUpload && <section aria-label="Upload source" className="rounded-lg border border-line bg-panel p-5">
        <h2 className="text-[15px] font-semibold">Upload a source</h2>
        <p className="mt-1 text-sm text-muted">
          UTF-8 text or Markdown, up to 10 MiB per document. An upload
          creates an immutable first revision; later uploads to the same
          source append revisions.
        </p>
        <form
          className="mt-4 grid gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            setError(null);
            if (file) upload.mutate();
          }}
        >
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Name (optional)" htmlFor="source-name">
              <Input
                id="source-name"
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="Defaults to the file name"
                maxLength={120}
              />
            </Field>
            <Field label="Kind" htmlFor="source-kind">
              <Select
                id="source-kind"
                value={kind}
                onChange={(event) => setKind(event.target.value as "text" | "markdown")}
              >
                <option value="text">text</option>
                <option value="markdown">markdown</option>
              </Select>
            </Field>
          </div>
          <Field label="File" htmlFor="source-file">
            <Input
              id="source-file"
              ref={fileInput}
              type="file"
              accept=".txt,.md,.markdown,text/plain,text/markdown"
              onChange={(event) => setFile(event.target.files?.[0] ?? null)}
            />
          </Field>
          <div>
            <Button type="submit" variant="primary" disabled={upload.isPending || !file}>
              {upload.isPending ? "Uploading…" : "Upload source"}
            </Button>
          </div>
        </form>
        {error ? (
          <div className="mt-3">
            <ProblemNotice error={error} />
          </div>
        ) : null}
      </section>}

      <section aria-label="Sources" className="grid gap-3">
        <h2 className="text-[15px] font-semibold">Project sources</h2>
        {catalog.isPending ? <p role="status">Loading sources…</p> : catalog.isError ? (
          <ProblemNotice error={catalog.error} />
        ) : sources.length === 0 ? (
          <EmptyState
            title="No sources in this project"
            description="Upload a text or Markdown document to use it in a campaign."
          />
        ) : (
          sources.map((source) => (
            <div
              key={source.source_id}
              className="flex flex-wrap items-center gap-3 rounded-lg border border-line bg-panel px-4 py-3.5"
            >
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium">{source.name}</p>
                <p className="tnum truncate font-mono text-[11px] text-subtle">
                  rev {source.revision} · {source.size_bytes.toLocaleString("en-US")} bytes ·
                  sha {source.content_sha256.slice(0, 12)}…
                </p>
              </div>
              <Chip>{source.kind}</Chip>
              <Chip tone="positive">{source.status}</Chip>
              <Button aria-label={`View revisions of ${source.name}`} onClick={() => setSelectedSource(source.source_id)}>Revisions</Button>
              {canUpload && <label className="inline-flex rounded-md focus-within:outline focus-within:outline-2 focus-within:outline-brand">
                <span className="inline-flex min-h-9 cursor-pointer items-center justify-center gap-2 whitespace-nowrap rounded-md border border-line bg-panel px-3 py-1.5 text-[13px] font-medium hover:bg-hover hover:border-control">
                  {newVersion.isPending ? "Uploading…" : "New version"}
                </span>
                <input
                  type="file"
                  className="sr-only"
                  aria-label={`Upload a new version of ${source.name}`}
                  accept=".txt,.md,.markdown,text/plain,text/markdown"
                  disabled={newVersion.isPending}
                  onChange={(event) => {
                    const next = event.target.files?.[0];
                    if (next) {
                      setError(null);
                      newVersion.mutate({ sourceId: source.source_id, file: next });
                    }
                    event.target.value = "";
                  }}
                />
              </label>}
            </div>
          ))
        )}
      </section>

      {!semanticSearch && <section aria-label="Search project sources" className="grid gap-3">
        <h2 className="text-[15px] font-semibold">Search current source revisions</h2>
        <form className="grid gap-2 sm:grid-cols-[1fr_auto] sm:items-end" onSubmit={(event) => {
          event.preventDefault();
          if (searchText.trim()) search.mutate(searchText.trim());
        }}>
          <Field label="Search text" htmlFor="source-search">
            <Input id="source-search" value={searchText} maxLength={1000} onChange={(e) => setSearchText(e.target.value)} />
          </Field>
          <Button type="submit" disabled={!searchText.trim() || search.isPending}>Search</Button>
        </form>
        {search.isPending ? <p role="status">Searching…</p> : search.isError ? <ProblemNotice error={search.error} /> :
          search.data?.length === 0 ? <p role="status">No matching source excerpts.</p> : null}
        {search.data?.length ? (
          <ul aria-label="Source matches" className="grid gap-2">
            {search.data.map((hit) => (
              <li key={hit.chunk_id} className="rounded-md border border-line p-3">
                <p className="font-semibold">{hit.source_name}</p>
                <p className="break-words text-sm text-muted">{hit.excerpt}</p>
                <Button variant="ghost" onClick={() => setSelectedSource(hit.source_id)}>View revisions</Button>
              </li>
            ))}
          </ul>
        ) : null}
      </section>}

      {selectedSource ? (
        <section aria-label="Source revisions" className="grid gap-2">
          <h2 className="text-[15px] font-semibold">Source revisions</h2>
          {history.isPending ? <p role="status">Loading revisions…</p> : history.isError ? (
            <ProblemNotice error={history.error} />
          ) : (
            <ul className="grid gap-2">
              {[...(history.data?.items ?? [])].reverse().map((version) => (
                <li key={version.id} className="rounded-md border border-line p-3">
                  <p>{version.name} · Revision {version.revision}</p>
                  <p className="break-all font-mono text-xs text-muted">{version.content_sha256}</p>
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}

      <CorpusCatalog scope={scope} archived={archived} durable={Boolean(semanticSearch)}
        sources={[...sources, ...(history.data?.items ?? []).filter((row) => !sources.some((source) => source.id === row.id))]} />

      {semanticSearch}

      <section aria-label="Fetch source by ID" className="rounded-lg border border-line bg-panel p-5">
        <h2 className="text-[15px] font-semibold">Fetch a source by ID</h2>
        <form
          className="mt-3 grid gap-3 sm:grid-cols-[1fr_auto] sm:items-end"
          onSubmit={(event) => {
            event.preventDefault();
            setLookupError(null);
            if (lookupId.trim()) lookup.mutate();
          }}
        >
          <Field label="Source ID" htmlFor="source-lookup">
            <Input
              id="source-lookup"
              value={lookupId}
              onChange={(event) => setLookupId(event.target.value)}
              placeholder="UUID of the source"
              className="font-mono text-xs"
              spellCheck={false}
            />
          </Field>
          <Button type="submit" disabled={lookup.isPending || !lookupId.trim()}>
            {lookup.isPending ? "Fetching…" : "Fetch source"}
          </Button>
        </form>
        {lookupError ? (
          <div className="mt-3">
            <ProblemNotice error={lookupError} />
          </div>
        ) : null}
      </section>
    </div>
  );
}
