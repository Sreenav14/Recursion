import { LogOut } from "lucide-react";
import { useHealth, useMe } from "../api/queries";
import { useSession } from "../api/session";
import { Button } from "../components/ui/Button";
import { ProblemNotice } from "../components/ui/Notice";
import { SkeletonRows } from "../components/ui/Skeleton";
import { Link } from "../lib/router";

export function SettingsScreen() {
  const { signOut } = useSession();
  const me = useMe();
  const health = useHealth();

  return (
    <div className="grid max-w-2xl gap-6">
      <header className="border-b border-line pb-4">
        <p className="text-xs font-medium text-muted">Account</p>
        <h1 className="workspace-title">Settings</h1>
        <p className="mt-1 text-sm text-muted">Manage your session and review workspace access.</p>
      </header>

      <section aria-label="Session" className="grid gap-3 border-b border-line pb-5">
        <h2 className="text-[15px] font-semibold">Session</h2>
        {me.isPending ? (
          <div role="status" className="grid gap-2">
            <p className="text-sm text-muted">Checking your session</p>
            <SkeletonRows rows={2} />
          </div>
        ) : me.isError ? (
          <div className="grid gap-3">
            <ProblemNotice error={me.error} />
            <Button className="w-fit" disabled={me.isFetching} onClick={() => void me.refetch()}>Retry session check</Button>
          </div>
        ) : me.data ? (
          <dl className="grid gap-2 text-sm">
            <div className="flex justify-between gap-4">
              <dt className="text-subtle">Signed in as</dt>
              <dd className="min-w-0 break-words text-right font-medium">{me.data.display_name ?? me.data.id}</dd>
            </div>
            <div className="flex justify-between gap-4">
              <dt className="text-subtle">User ID</dt>
              <dd className="break-all font-mono text-xs">{me.data.id}</dd>
            </div>
            <div className="flex justify-between gap-4">
              <dt className="text-subtle">Workspaces</dt>
              <dd className="tnum font-medium">{me.data.workspace_ids.length}</dd>
            </div>
          </dl>
        ) : null}
        <div>
          <Button variant="danger" onClick={signOut}>
            <LogOut size={15} aria-hidden /> Sign out
          </Button>
        </div>
      </section>
      <section aria-label="Connection" className="grid gap-3 border-b border-line pb-5">
        <h2 className="text-[15px] font-semibold">Connection</h2>
        <p role="status" className="text-sm text-muted">
          {health.isFetching || health.isPending
            ? "Checking API readiness."
            : health.isError || health.data !== true
              ? "API readiness could not be confirmed."
              : "The API is ready."}
        </p>
        {(health.isError || health.data === false) && (
          <Button className="w-fit" disabled={health.isFetching} onClick={() => void health.refetch()}>
            Check connection
          </Button>
        )}
      </section>
      <section aria-label="Workspace access" className="grid gap-2">
        <h2 className="text-[15px] font-semibold">Workspace access</h2>
        <p className="text-sm text-muted">Workspace owners manage roles from the Members section of each workspace.</p>
        <Link to="/projects" className="w-fit text-sm font-medium text-brand underline-offset-4 hover:underline">Open workspaces</Link>
      </section>
    </div>
  );
}
