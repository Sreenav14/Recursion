import {
  FlaskConical,
  FolderOpen,
  Home,
  Inbox,
  LogOut,
  Menu,
  Moon,
  NotebookPen,
  Settings,
  Sun,
  X,
} from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { useMe, useProject, useWorkspace } from "../api/queries";
import { useSession } from "../api/session";
import { Link, matchPath, usePathname } from "../lib/router";
import { Button } from "./ui/Button";
import { Dialog } from "./ui/Dialog";

type Theme = "dark" | "light";

function useTheme(): [Theme, () => void] {
  const [theme, setTheme] = useState<Theme>(() =>
    typeof localStorage !== "undefined" &&
    localStorage.getItem("recursion-theme") === "light"
      ? "light"
      : "dark",
  );
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    // UI preference only — never research data, never a credential (§4).
    localStorage.setItem("recursion-theme", theme);
  }, [theme]);
  return [theme, () => setTheme((t) => (t === "dark" ? "light" : "dark"))];
}

function ProjectCrumb({ workspaceId, projectId }: { workspaceId: string; projectId: string }) {
  const projectData = useProject({ workspaceId, projectId });
  return (
    <>
      <span aria-hidden>/</span>
      <Link to={`/w/${workspaceId}/p/${projectId}`} className="truncate hover:text-ink">
        {projectData.data?.name ?? "Project"}
      </Link>
    </>
  );
}

function ScopeNames({ workspaceId, projectId }: { workspaceId: string; projectId?: string }) {
  const workspace = useWorkspace(workspaceId);
  return (
    <nav aria-label="Scope" className="flex min-w-0 items-center gap-1.5 text-[13px] text-muted">
      <Link to={`/w/${workspaceId}`} className="truncate hover:text-ink">
        {workspace.data?.name ?? "Workspace"}
      </Link>
      {projectId ? <ProjectCrumb workspaceId={workspaceId} projectId={projectId} /> : null}
    </nav>
  );
}

function ScopeBreadcrumb() {
  const pathname = usePathname();
  const project = matchPath("/w/:workspaceId/p/:projectId", pathname) ??
    matchPath("/w/:workspaceId/p/:projectId/c/:campaignId", pathname);
  const workspaceOnly = matchPath("/w/:workspaceId", pathname);
  const workspaceId = project?.workspaceId ?? workspaceOnly?.workspaceId;
  if (!workspaceId) return null;
  return <ScopeNames workspaceId={workspaceId} projectId={project?.projectId} />;
}

/**
 * App shell: 220px rail, 56px header, mobile drawer below 700px
 * (handoff §4). Navigation carries scope IDs in the URL; the fixture
 * identity of the prototype is replaced by the session response.
 */
export function AppShell({ children }: { children: ReactNode }) {
  const { signOut } = useSession();
  const me = useMe();
  const pathname = usePathname();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [theme, toggleTheme] = useTheme();

  useEffect(() => {
    setDrawerOpen(false);
  }, [pathname]);

  const workspaceMatch =
    matchPath("/w/:workspaceId", pathname) ??
    matchPath("/w/:workspaceId/p/:projectId", pathname) ??
    matchPath("/w/:workspaceId/p/:projectId/c/:campaignId", pathname);

  const nav = (
    <nav aria-label="Workspace" className="grid gap-1">
      <Link
        to="/"
        aria-current={pathname === "/" ? "page" : undefined}
        className={`flex items-center gap-2.5 rounded-md px-2.5 py-2 text-[13px] font-medium ${
          pathname === "/" ? "bg-select text-ink" : "text-muted hover:bg-hover hover:text-ink"
        }`}
      >
        <Home size={16} aria-hidden /> Home
      </Link>
      <Link
        to="/inbox"
        aria-current={pathname === "/inbox" ? "page" : undefined}
        className={`flex items-center gap-2.5 rounded-md px-2.5 py-2 text-[13px] font-medium ${
          pathname === "/inbox" ? "bg-select text-ink" : "text-muted hover:bg-hover hover:text-ink"
        }`}
      >
        <Inbox size={16} aria-hidden /> Inbox
      </Link>
      <Link
        to="/journal"
        aria-current={pathname === "/journal" ? "page" : undefined}
        className={`flex items-center gap-2.5 rounded-md px-2.5 py-2 text-[13px] font-medium ${
          pathname === "/journal" ? "bg-select text-ink" : "text-muted hover:bg-hover hover:text-ink"
        }`}
      >
        <NotebookPen size={16} aria-hidden /> Journal
      </Link>
      {workspaceMatch ? (
        <Link
          to={`/w/${workspaceMatch.workspaceId}`}
          aria-current={pathname === `/w/${workspaceMatch.workspaceId}` ? "page" : undefined}
          className={`flex items-center gap-2.5 rounded-md px-2.5 py-2 text-[13px] font-medium ${
            pathname === `/w/${workspaceMatch.workspaceId}`
              ? "bg-select text-ink"
              : "text-muted hover:bg-hover hover:text-ink"
          }`}
        >
          <FolderOpen size={16} aria-hidden /> Projects
        </Link>
      ) : null}
      <Link
        to="/sample"
        aria-current={pathname === "/sample" ? "page" : undefined}
        className={`flex items-center gap-2.5 rounded-md px-2.5 py-2 text-[13px] font-medium ${
          pathname === "/sample" ? "bg-select text-ink" : "text-muted hover:bg-hover hover:text-ink"
        }`}
      >
        <FlaskConical size={16} aria-hidden /> Sample workspace
      </Link>
      <Link
        to="/settings"
        aria-current={pathname === "/settings" ? "page" : undefined}
        className={`flex items-center gap-2.5 rounded-md px-2.5 py-2 text-[13px] font-medium ${
          pathname === "/settings" ? "bg-select text-ink" : "text-muted hover:bg-hover hover:text-ink"
        }`}
      >
        <Settings size={16} aria-hidden /> Settings
      </Link>
    </nav>
  );

  const sidebarBody = (
    <div className="flex h-full flex-col gap-6 p-4">
      <div className="flex items-center justify-between px-1">
        <span className="text-[17px] font-semibold tracking-tight">Recursion</span>
        <span className="font-mono text-[10px] uppercase tracking-wider text-subtle">
          research
        </span>
      </div>
      {nav}
      <div className="mt-auto grid gap-2 border-t border-line pt-3">
        <p className="truncate px-1 text-xs text-muted" title={me.data?.id}>
          {me.data?.display_name ?? me.data?.id ?? "Signed in"}
        </p>
        <Button variant="ghost" onClick={signOut} className="justify-start">
          <LogOut size={15} aria-hidden /> Sign out
        </Button>
      </div>
    </div>
  );

  return (
    <div className="grid h-dvh grid-cols-1 overflow-hidden bg-bg text-ink min-[700px]:grid-cols-[var(--railw)_minmax(0,1fr)]">
      <a href="#main-content" className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:bg-panel focus:p-3">Skip to content</a>
      <aside className="hidden border-r border-line bg-rail min-[700px]:block">{sidebarBody}</aside>

      <Dialog open={drawerOpen} title="Navigation" onClose={() => setDrawerOpen(false)}>
        {sidebarBody}
      </Dialog>

      <div className="flex min-h-0 min-w-0 flex-col">
        <header className="flex h-14 flex-none items-center gap-3 border-b border-line px-4">
          <Button
            variant="ghost"
            aria-label={drawerOpen ? "Close navigation" : "Open navigation"}
            aria-expanded={drawerOpen}
            aria-haspopup="dialog"
            className="min-h-9 px-2 min-[700px]:hidden"
            onClick={() => setDrawerOpen((open) => !open)}
          >
            {drawerOpen ? <X size={18} /> : <Menu size={18} />}
          </Button>
          <ScopeBreadcrumb />
          <div className="ml-auto">
            <Button
              variant="ghost"
              aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
              className="min-h-9 px-2"
              onClick={toggleTheme}
            >
              {theme === "dark" ? <Sun size={17} /> : <Moon size={17} />}
            </Button>
          </div>
        </header>
        <main id="main-content" tabIndex={-1} className="min-h-0 min-w-0 flex-1 overflow-y-auto">
          <div className="mx-auto w-full max-w-5xl px-4 py-6 sm:px-6">{children}</div>
        </main>
      </div>
    </div>
  );
}
