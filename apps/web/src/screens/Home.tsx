import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, FlaskConical } from "lucide-react";
import { useState } from "react";
import { refreshAfterMutation, useMe, useWorkspaces } from "../api/queries";
import { useSession } from "../api/session";
import { ApiError } from "../lib/problem";
import { useIdempotentAction } from "../lib/idempotency";
import { Link, navigate } from "../lib/router";
import { Button, buttonClass } from "../components/ui/Button";
import { EmptyState } from "../components/ui/EmptyState";
import { Field, Input } from "../components/ui/Input";
import { ProblemNotice } from "../components/ui/Notice";
import { SkeletonRows } from "../components/ui/Skeleton";

/**
 * Home. First-run (no accessible workspace) explains the value, offers
 * the read-only sample, and gives one achievable first action: create a
 * workspace (handoff §5). Returning users get their workspaces.
 *
 */
export function Home() {
  const { client } = useSession();
  const me = useMe();
  const queryClient = useQueryClient();
  const catalog = useWorkspaces();
  const action = useIdempotentAction();
  const [name, setName] = useState("");
  const [createError, setCreateError] = useState<unknown>(null);

  const workspaces = catalog.data?.items ?? [];

  const createWorkspace = useMutation({
    mutationFn: () =>
      action.run(`create-workspace:${name.trim()}`, (key) => client.createWorkspace(name.trim(), key)),
    onSuccess: (workspace) => {
      void refreshAfterMutation(queryClient, ["workspaces"]);
      void refreshAfterMutation(queryClient, ["me"]);
      queryClient.setQueryData(["workspace", workspace.id], workspace);
      setName("");
      setCreateError(null);
      navigate(`/w/${workspace.id}`);
    },
    onError: (err) => setCreateError(err),
  });

  const fieldErrors = createError instanceof ApiError ? createError.fieldErrors() : {};

  return (
    <div className="grid gap-8">
      <div>
        <h1 className="text-[29px] font-semibold tracking-tight">
          {me.data?.display_name ? `Welcome back, ${me.data.display_name}` : "Research workspace"}
        </h1>
        <p className="mt-1 max-w-prose text-muted">
          Compare retrieval configurations and inspect their development scores.
        </p>
      </div>

      {me.isError ? <ProblemNotice error={me.error} /> : null}

      {catalog.isPending ? (
        <SkeletonRows rows={3} />
      ) : catalog.isError ? (
        <ProblemNotice error={catalog.error} />
      ) : workspaces.length > 0 ? (
        <section aria-label="Your workspaces" className="grid gap-3">
          <h2 className="text-[15px] font-semibold">Your workspaces</h2>
          {workspaces.map((workspace) => (
            <div
              key={workspace.id}
              className="flex flex-wrap items-center gap-3 rounded-lg border border-line bg-panel px-4 py-3.5"
            >
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium">{workspace.name}</p>
                <p className="tnum truncate font-mono text-[11px] text-subtle">{workspace.id}</p>
              </div>
              <Link to={`/w/${workspace.id}`} className={buttonClass()}>Open <ArrowRight size={15} aria-hidden /></Link>
            </div>
          ))}
        </section>
      ) : (
        <EmptyState
          title="Start with a workspace"
          description="A workspace holds your projects, sources and campaigns. Create one to begin — or explore the read-only sample first to see what a verified result looks like. The sample needs no setup and changes nothing."
          action={
            <Link to="/sample" className={buttonClass()}><FlaskConical size={15} aria-hidden /> Explore the sample</Link>
          }
        />
      )}

      <section aria-label="Create workspace" className="rounded-lg border border-line bg-panel p-5">
        <h2 className="text-[15px] font-semibold">Create a workspace</h2>
        <form
          className="mt-3 grid gap-3 sm:grid-cols-[1fr_auto] sm:items-end"
          onSubmit={(event) => {
            event.preventDefault();
            setCreateError(null);
            createWorkspace.mutate();
          }}
        >
          <Field label="Workspace name" htmlFor="workspace-name" error={fieldErrors.name}>
            <Input
              id="workspace-name"
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="e.g. Retrieval research"
              maxLength={120}
            />
          </Field>
          <Button type="submit" variant="primary" disabled={createWorkspace.isPending || !name.trim()}>
            {createWorkspace.isPending ? "Creating…" : "Create workspace"}
          </Button>
        </form>
        {createError ? (
          <div className="mt-3">
            <ProblemNotice error={createError} />
          </div>
        ) : null}
      </section>
    </div>
  );
}
