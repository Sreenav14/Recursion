import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useSession } from "../api/session";
import type { WorkspaceMember, WorkspaceRole } from "../lib/types";
import { Button } from "./ui/Button";
import { Dialog } from "./ui/Dialog";
import { Field, Input } from "./ui/Input";
import { ProblemNotice } from "./ui/Notice";
import { Select } from "./ui/Select";

export function WorkspaceMembers({ workspace }: { workspace: string }) {
  const { client } = useSession();
  const cache = useQueryClient();
  const [subject, setSubject] = useState("");
  const [role, setRole] = useState<WorkspaceRole>("viewer");
  const [target, setTarget] = useState<WorkspaceMember>();
  const [cursor, setCursor] = useState<string>();
  const members = useQuery({
    queryKey: ["workspace-members", workspace, cursor],
    queryFn: () => client.workspaceMembers(workspace, cursor),
  });
  const changed = () => {
    void cache.invalidateQueries({ queryKey: ["workspace-members", workspace] });
    void cache.invalidateQueries({ queryKey: ["me"] });
    void cache.invalidateQueries({ queryKey: ["workspaces"] });
  };
  const assign = useMutation({
    mutationFn: () => client.assignWorkspaceMember(workspace, subject.trim(), role),
    onSuccess: () => { setSubject(""); setCursor(undefined); changed(); },
  });
  const remove = useMutation({
    mutationFn: (member: WorkspaceMember) => client.removeWorkspaceMember(workspace, member),
    onSuccess: () => { setTarget(undefined); setCursor(undefined); changed(); },
  });
  const failure = members.error ?? assign.error ?? remove.error;
  return (
    <section aria-label="Workspace members" className="grid gap-3 rounded-lg border border-line bg-panel p-4">
      <h2 className="font-semibold">Members</h2>
      {failure && <ProblemNotice error={failure} />}
      {members.isPending && <p role="status">Loading members…</p>}
      <ul className="grid gap-2">
        {members.data?.items.map(member => <li key={member.id} className="flex flex-wrap items-center gap-2 text-sm">
          <span className="min-w-0 flex-1 break-all">{member.user_id} · {member.role}</span>
          <Button onClick={() => { setSubject(member.user_id); setRole(member.role); }}>Edit role</Button>
          <Button onClick={() => { remove.reset(); setTarget(member); }}>Remove</Button>
        </li>)}
      </ul>
      {(cursor || members.data?.next_cursor) && <div className="flex gap-2">
        {cursor && <Button onClick={() => setCursor(undefined)}>First page</Button>}
        {members.data?.next_cursor && <Button onClick={() => setCursor(members.data?.next_cursor ?? undefined)}>Next page</Button>}
      </div>}
      <form className="flex flex-wrap items-end gap-2" onSubmit={event => {
        event.preventDefault();
        if (subject.trim() && !assign.isPending) assign.mutate();
      }}>
        <Field label="Account ID" htmlFor="member-subject" hint="The account must sign in before it can be added.">
          <Input id="member-subject" value={subject} onChange={event => setSubject(event.target.value)} />
        </Field>
        <Field label="Role" htmlFor="member-role">
          <Select id="member-role" value={role} onChange={event => setRole(event.target.value as WorkspaceRole)}>
            <option value="viewer">Viewer</option><option value="developer">Developer</option><option value="owner">Owner</option>
          </Select>
        </Field>
        <Button type="submit" disabled={!subject.trim() || assign.isPending}>Save role</Button>
      </form>
      <Dialog open={!!target} title="Remove workspace access?" onClose={() => setTarget(undefined)}
        footer={<><Button disabled={remove.isPending} onClick={() => setTarget(undefined)}>Keep member</Button>
          <Button variant="danger" disabled={remove.isPending || !target}
            onClick={() => target && remove.mutate(target)}>Remove member</Button></>}>
        <p className="break-all text-sm">{target?.user_id}</p>
        {remove.error && <ProblemNotice error={remove.error} />}
      </Dialog>
    </section>
  );
}
