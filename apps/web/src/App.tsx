import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import { SessionProvider, useSession } from "./api/session";
import { AppShell } from "./components/AppShell";
import { Button } from "./components/ui/Button";
import { Notice } from "./components/ui/Notice";
import { ApiError } from "./lib/problem";
import { Link, matchPath, usePathname } from "./lib/router";
import { CampaignScreen } from "./screens/CampaignScreen";
import { Home } from "./screens/Home";
import { InboxScreen } from "./screens/Inbox";
import { JournalScreen } from "./screens/Journal";
import { Login } from "./screens/Login";
import { NotFound } from "./screens/NotFound";
import { ProjectScreen } from "./screens/ProjectScreen";
import { Sample } from "./screens/Sample";
import { SettingsScreen } from "./screens/Settings";
import { WorkspaceScreen } from "./screens/WorkspaceScreen";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // Never retry an authoritative API answer (4xx problem); retry
      // only transient failures, twice.
      retry: (count, error) => !(error instanceof ApiError) && count < 2,
    },
    mutations: { retry: false },
  },
});

function SampleStandalone() {
  return (
    <main className="mx-auto w-full max-w-5xl px-4 py-6 sm:px-6">
      <p className="mb-6 text-[17px] font-semibold tracking-tight">
        Recursion{" "}
        <Link to="/" className="ml-3 text-sm font-medium text-muted hover:text-ink">
          ← Back to sign in
        </Link>
      </p>
      <Sample />
    </main>
  );
}

function Routes() {
  const { token, signIn } = useSession();
  const localAccess = document.querySelector('meta[name="recursion-local-session"]') !== null;
  const attempted = useRef(false);
  const [localState, setLocalState] = useState<"opening" | "idle" | "error">(localAccess ? "opening" : "idle");
  const openLocalSession = useCallback(async () => {
    setLocalState("opening");
    try {
      const response = await fetch("/_local/session", {
        method: "POST",
        headers: { "X-Recursion-Local-Session": "1" },
        signal: AbortSignal.timeout(10000),
      });
      if (!response.ok) throw new Error("Local session unavailable");
      const { token: candidate } = await response.json();
      if (typeof candidate !== "string" || !candidate) throw new Error("Local session unavailable");
      await signIn(candidate);
      setLocalState("idle");
    } catch {
      setLocalState("error");
    }
  }, [signIn]);

  useEffect(() => {
    if (localAccess && !attempted.current) {
      attempted.current = true;
      void openLocalSession();
    }
  }, [localAccess, openLocalSession]);
  const pathname = usePathname();

  if (localAccess && !token) {
    return (
      <main className="mx-auto grid min-h-dvh w-full max-w-md content-center gap-4 px-4">
        {localState === "opening" ? (
          <p role="status">Opening your local workspace…</p>
        ) : (
          <>
            {localState === "error" && <Notice tone="failure">Could not open the local workspace.</Notice>}
            <Button onClick={() => void openLocalSession()}>
              {localState === "error" ? "Try again" : "Open local workspace"}
            </Button>
          </>
        )}
      </main>
    );
  }

  // The sample is static and read-only: explorable before sign-in.
  if (pathname === "/sample") {
    return token ? (
      <AppShell>
        <Sample />
      </AppShell>
    ) : (
      <SampleStandalone />
    );
  }

  if (!token) return <Login />;

  const campaign = matchPath("/w/:workspaceId/p/:projectId/c/:campaignId", pathname);
  const project = matchPath("/w/:workspaceId/p/:projectId", pathname);
  const workspace = matchPath("/w/:workspaceId", pathname);

  return (
    <AppShell>
      {pathname === "/" ? (
        <Home />
      ) : pathname === "/inbox" ? (
        <InboxScreen />
      ) : pathname === "/journal" ? (
        <JournalScreen />
      ) : pathname === "/settings" ? (
        <SettingsScreen />
      ) : campaign ? (
        <CampaignScreen
          key={campaign.campaignId}
          scope={{
            workspaceId: campaign.workspaceId!,
            projectId: campaign.projectId!,
            campaignId: campaign.campaignId!,
          }}
        />
      ) : project ? (
        <ProjectScreen
          key={project.projectId}
          scope={{ workspaceId: project.workspaceId!, projectId: project.projectId! }}
        />
      ) : workspace ? (
        <WorkspaceScreen key={workspace.workspaceId} workspaceId={workspace.workspaceId!} />
      ) : (
        <NotFound />
      )}
    </AppShell>
  );
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <SessionProvider>
        <Routes />
      </SessionProvider>
    </QueryClientProvider>
  );
}
