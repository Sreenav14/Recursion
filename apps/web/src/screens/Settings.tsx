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
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Settings</h1>
        <p className="mt-1 text-sm text-muted">Manage your session and review workspace access.</p>
      </div>

      <section aria-label="Session" className="grid gap-3 rounded-lg border border-line bg-panel p-5">
        <h2 className="text-[15px] font-semibold">Session</h2>
        {me.isPending ? (
          <SkeletonRows rows={2} />
        ) : me.isError ? (
          <ProblemNotice error={me.error} />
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
            <div className="flex justify-between gap-4">
              <dt className="text-subtle">API server</dt>
              <dd role="status" className="font-medium">
                {health.isPending ? "Checking…" : health.data ? "Ready" : "Unavailable"}
              </dd>
            </div>
          </dl>
        ) : null}
        <div>
          <Button variant="danger" onClick={signOut}>
            <LogOut size={15} /> Sign out
          </Button>
        </div>
      </section>
      <section aria-label="Workspace access" className="grid gap-2 rounded-lg border border-line bg-panel p-5">
        <h2 className="text-[15px] font-semibold">Workspace access</h2>
        <p className="text-sm text-muted">Workspace owners manage roles from the Members section of each workspace.</p>
        <Link to="/" className="w-fit text-sm font-medium text-brand">Open workspaces</Link>
      </section>
    </div>
  );
}
