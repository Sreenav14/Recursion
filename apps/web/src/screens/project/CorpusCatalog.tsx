import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { refreshAfterMutation, useCorpora, useMe } from "../../api/queries";
import { useSession } from "../../api/session";
import { Button } from "../../components/ui/Button";
import { Field, Input } from "../../components/ui/Input";
import { ProblemNotice } from "../../components/ui/Notice";
import { useIdempotentAction } from "../../lib/idempotency";
import type { ProjectScope, SourceVersionView } from "../../lib/types";

export function CorpusCatalog({
  scope, sources, archived, durable = false,
}: { scope: ProjectScope; sources: SourceVersionView[]; archived: boolean; durable?: boolean }) {
  const corpora = useCorpora(scope);
  const me = useMe();
  const { client } = useSession();
  const queryClient = useQueryClient();
  const action = useIdempotentAction();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [selected, setSelected] = useState<SourceVersionView[]>([]);
  const [created, setCreated] = useState("");
  const role = me.data?.workspace_roles?.[scope.workspaceId];
  const canCreate = !archived && (role === "developer" || role === "owner");

  const create = useMutation({
    mutationFn: () => {
      const versions = selected.map((source) => source.id).sort();
      return action.run(JSON.stringify(["corpus", scope.workspaceId, scope.projectId, name.trim(), versions]),
        (key) => client.createCorpus(scope, name.trim(), versions, key));
    },
    onSuccess: (row) => {
      setCreated(row.name);
      setOpen(false);
      setName("");
      setSelected([]);
      return Promise.all([
        refreshAfterMutation(queryClient, ["corpora", scope.workspaceId, scope.projectId]),
        ...(durable ? [refreshAfterMutation(queryClient, ["knowledge-corpora", scope.workspaceId, scope.projectId])] : []),
      ]);
    },
  });
  const options = [...sources, ...selected.filter((row) => !sources.some((source) => source.id === row.id))];
  return (
    <section aria-label="Saved corpora" className="grid gap-3 rounded-lg border border-line bg-panel p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-[15px] font-semibold">Saved corpora</h2>
        {canCreate && options.length > 0 && !open && <Button onClick={() => setOpen(true)}>Create corpus version</Button>}
      </div>
      {created && <p className="text-sm text-positive" role="status">{created} {durable
        ? "is available in the knowledge index selector." : "is available in campaign setup."}</p>}
      {corpora.isError ? <ProblemNotice error={corpora.error} /> : corpora.isPending ?
        <p className="text-sm text-muted">Loading corpora…</p> :
        corpora.data.items.length === 0 ? <p className="text-sm text-muted">Save a set of source revisions to reuse it in a campaign.</p> :
          <ul className="grid gap-2 text-sm">
            {corpora.data.items.map((row) => (
              <li key={row.id} className="flex flex-wrap justify-between gap-2">
                <span>{row.name}</span>
                <span className="text-muted">{row.documents.length} documents · {row.id.slice(0, 8)}</span>
              </li>
            ))}
          </ul>}
      {open && canCreate && (
        <form className="grid gap-3" onSubmit={(event) => {
          event.preventDefault();
          if (name.trim() && selected.length > 0 && !create.isPending) create.mutate();
        }}>
          <Field label="Corpus name" htmlFor="corpus-name">
            <Input id="corpus-name" value={name} maxLength={120} onChange={(event) => setName(event.target.value)} />
          </Field>
          <fieldset className="grid gap-2">
            <legend className="text-sm">Source revisions to pin</legend>
            {options.map((source) => (
              <label key={source.id} className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={selected.some((row) => row.id === source.id)}
                  onChange={(event) => {
                    const replacement = selected.filter((row) => row.source_id !== source.source_id);
                    setSelected(event.target.checked ? [...replacement, source] : replacement);
                  }} />
                <span>{source.name} · revision {source.revision}</span>
              </label>
            ))}
          </fieldset>
          {create.isError && <ProblemNotice error={create.error} />}
          <div className="flex flex-wrap gap-2">
            <Button disabled={create.isPending} onClick={() => setOpen(false)}>Cancel</Button>
            <Button type="submit" variant="primary" disabled={create.isPending || !name.trim() || selected.length === 0}>
              {create.isPending ? "Saving…" : "Save corpus version"}
            </Button>
          </div>
        </form>
      )}
    </section>
  );
}
