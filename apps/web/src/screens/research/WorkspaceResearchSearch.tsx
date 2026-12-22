import { useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useWorkspaces } from "../../api/queries";
import { useSession } from "../../api/session";
import { Button } from "../../components/ui/Button";
import { Dialog } from "../../components/ui/Dialog";
import { Field, Input } from "../../components/ui/Input";
import { ProblemNotice } from "../../components/ui/Notice";
import { researchPath } from "../../lib/research";
import { Link } from "../../lib/router";

type SearchProps = { open: boolean; workspaceId?: string; onClose: () => void };

export function WorkspaceResearchSearch(props: SearchProps) {
  return <ScopedSearch key={props.workspaceId} {...props} />;
}

function ScopedSearch({ open, workspaceId, onClose }: SearchProps) {
  const { client } = useSession();
  const workspaces = useWorkspaces(open);
  const input = useRef<HTMLInputElement>(null);
  const [selected, setSelected] = useState(workspaceId);
  const [term, setTerm] = useState("");
  const [submitted, setSubmitted] = useState("");
  const available = workspaces.data?.items.filter(workspace => workspace.durable) ?? [];
  const workspace = available.find(item => item.id === selected);
  const scopeAvailable = workspaces.isSuccess && (!selected || Boolean(workspace));
  const results = useQuery({
    queryKey: ["workspace-research-search", workspace?.id, submitted],
    queryFn: ({ signal }) => client.searchResearch(workspace?.id, submitted, signal),
    enabled: Boolean(open && scopeAvailable && submitted),
    retry: false,
  });

  return <Dialog title="Search research plans" open={open} onClose={onClose} initialFocus={input}>
    {open && <>
    <form className="grid gap-3" onSubmit={event => {
      event.preventDefault();
      if (scopeAvailable && term.trim().length >= 2) setSubmitted(term.trim());
    }}>
      <Field label="Workspace" htmlFor="search-workspace">
        <select id="search-workspace" className="studio-select" value={selected ?? ""} disabled={workspaces.isPending}
          onChange={event => { setSelected(event.target.value); setSubmitted(""); }}>
          <option value="">{workspaces.isPending ? "Loading workspaces…" : "All accessible workspaces"}</option>
          {selected && !workspace && <option value={selected} disabled>
            {workspaces.isPending ? "Loading current workspace." : "Current workspace unavailable for search"}
          </option>}
          {available.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      </Field>
      <Field label="Objective or plan title" htmlFor="search-plans">
        <Input ref={input} id="search-plans" value={term} maxLength={200} onChange={event => setTerm(event.target.value)} />
      </Field>
      <div><Button type="submit" variant="primary" disabled={!scopeAvailable || term.trim().length < 2}>Search</Button></div>
    </form>
    {workspaces.error && <ProblemNotice error={workspaces.error} />}
    {scopeAvailable && results.isFetching && <p role="status" className="mt-3 text-sm text-muted">Searching research plans…</p>}
    {scopeAvailable && results.error && <div className="mt-3 grid gap-2"><ProblemNotice error={results.error} />
      <div><Button onClick={() => void results.refetch()}>Retry search</Button></div></div>}
    {scopeAvailable && results.data && !results.isError && <section className="mt-3" aria-label="Research search results">
      <p role="status" className="text-sm text-muted">
        {results.data.has_more ? "Refine your search to see additional matches." :
          `${results.data.items.length} ${results.data.items.length === 1 ? "match" : "matches"} for “${submitted}”`}
      </p>
      {!results.data.items.length && !results.data.has_more && <Button className="mt-2" onClick={() => { setTerm(""); setSubmitted(""); input.current?.focus(); }}>Clear search</Button>}
      <ul className="divide-y divide-line">{results.data.items.map(hit => {
        const scope = hit.workspace_id ?? workspace?.id;
        if (!scope) return null;
        return <li className="grid gap-1 py-2" key={`${scope}/${hit.project_id}/${hit.id}`}>
          <Link className="break-words text-sm font-medium text-brand underline"
            to={researchPath({ workspaceId: scope, projectId: hit.project_id }, hit.id)} onClick={onClose}>{hit.objective}</Link>
          <span className="break-words text-xs text-muted">{hit.workspace_name && `${hit.workspace_name} / `}
            {hit.project_name} · Revision {hit.revision}</span>
        </li>;
      })}</ul>
    </section>}
    </>}
  </Dialog>;
}
