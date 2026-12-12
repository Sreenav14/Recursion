import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { SessionProvider, useSession } from "./api/session";
import { AppShell } from "./components/AppShell";
import { BrandMark } from "./components/ui/BrandMark";
import { Button, buttonClass } from "./components/ui/Button";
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
import { ResearchHistory } from "./screens/research/ResearchHistory";
import type { ResearchDraft } from "./lib/research";

const ResearchScreen = lazy(async () => ({ default: (await import("./screens/research/ResearchScreen")).ResearchScreen }));

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // Retry transport failures (wrapped as status 0), not API responses.
      retry: (count, error) => count < 2 && (!(error instanceof ApiError) || error.status === 0),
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
  const pathname = usePathname();
  const isSample = pathname === "/sample";
  const metaLocalAccess = document.querySelector('meta[name="recursion-local-session"]') !== null;
  const [devLocalAccess, setDevLocalAccess] = useState(false);
  const localAccess = metaLocalAccess || devLocalAccess;
  const attempted = useRef(false);
  const probedDevSession = useRef(false);
  const pendingObjective = useRef<{ draft: ResearchDraft; session: string } | undefined>(undefined);
  useEffect(() => {
    pendingObjective.current = undefined;
  }, [token]);
  const [localState, setLocalState] = useState<"opening" | "idle" | "error">(metaLocalAccess ? "opening" : "idle");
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
    if (
      isSample ||
      metaLocalAccess ||
      token ||
      probedDevSession.current ||
      !import.meta.env.DEV ||
      import.meta.env.MODE === "test"
    ) {
      return;
    }
    const hostname = window.location.hostname;
    if (hostname !== "127.0.0.1" && hostname !== "localhost") {
      return;
    }
    let cancelled = false;
    const controller = new AbortController();
    fetch("/_local/session", {
      method: "GET",
      signal: controller.signal,
    })
      .then((response) => (response.ok ? response.json() : null))
      .then((payload) => {
        if (cancelled) return;
        probedDevSession.current = true;
        if (payload && payload.enabled === true) {
          setDevLocalAccess(true);
        }
      })
      .catch(() => {
        // Explicit dev local sign-in is disabled, API is not yet reachable,
        // or React StrictMode aborted the initial mount probe before remounting.
      });
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [isSample, metaLocalAccess, token]);

  useEffect(() => {
    if (!isSample && localAccess && !token && !attempted.current) {
      attempted.current = true;
      void openLocalSession();
    }
  }, [isSample, localAccess, openLocalSession, token]);

  // The sample is static and read-only: explorable before sign-in.
  if (isSample) {
    return token ? (
      <AppShell>
        <Sample />
      </AppShell>
    ) : (
      <SampleStandalone />
    );
  }

  if (localAccess && !token) {
    return (
      <main className="mx-auto grid min-h-dvh w-full max-w-md content-center gap-4 px-4">
        <div className="flex items-center gap-2.5 text-2xl font-bold tracking-tight">
          <BrandMark /> Recursion
        </div>
        {localState === "opening" ? (
          <p className="text-muted" role="status">Opening your local workspace…</p>
        ) : (
          <>
            {localState === "error" ? (
              <>
                <Notice tone="failure">
                  <h1 className="font-semibold">Could not open the local workspace.</h1>
                  <p className="mt-1 text-muted">Check that Recursion is running, then try again. The sample is available without connecting to your workspace.</p>
                </Notice>
                <div className="flex flex-wrap gap-2">
                  <Button variant="primary" onClick={() => void openLocalSession()}>Try again</Button>
                  <Link to="/sample" className={buttonClass()}>View sample workspace</Link>
                </div>
              </>
            ) : (
              <Button variant="primary" onClick={() => void openLocalSession()}>Open local workspace</Button>
            )}
          </>
        )}
      </main>
    );
  }

  if (!token) return <Login />;

  const campaign = matchPath("/w/:workspaceId/p/:projectId/c/:campaignId", pathname);
  const research = matchPath("/w/:workspaceId/p/:projectId/research/:planId", pathname)
    ?? matchPath("/w/:workspaceId/p/:projectId/research", pathname);
  const project = matchPath("/w/:workspaceId/p/:projectId", pathname);
  const workspace = matchPath("/w/:workspaceId", pathname);

  return (
    <AppShell>
      {pathname === "/" ? (
        <Home onContinue={draft => { pendingObjective.current = { draft, session: token }; }} />
      ) : pathname === "/projects" ? (
        <Home projectsOnly />
      ) : pathname === "/history" ? (
        <ResearchHistory />
      ) : pathname === "/inbox" ? (
        <InboxScreen />
      ) : pathname === "/journal" ? (
        <JournalScreen />
      ) : pathname === "/settings" ? (
        <SettingsScreen />
      ) : research ? (
        <Suspense fallback={<p role="status">Loading research…</p>}>
        <ResearchScreen
          key={`${research.workspaceId}/${research.projectId}`}
          scope={{ workspaceId: research.workspaceId!, projectId: research.projectId! }}
          planId={research.planId}
          initialObjective={pendingObjective.current?.session === token &&
            pendingObjective.current.draft.workspaceId === research.workspaceId &&
            pendingObjective.current.draft.projectId === research.projectId
            ? pendingObjective.current.draft.objective : undefined}
        />
        </Suspense>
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
