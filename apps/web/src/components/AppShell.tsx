import {
  FolderOpen,
  FlaskConical,
  Home,
  History,
  Inbox,
  NotebookPen,
  LogOut,
  Menu,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Repeat2,
  Search,
  Settings,
  Sun,
  X,
} from "lucide-react";
import { type CSSProperties, type ReactNode, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useMe, useProject, useWorkspace } from "../api/queries";
import { useSession } from "../api/session";
import { researchPath } from "../lib/research";
import { Link, matchPath, usePathname } from "../lib/router";
import type { ProjectScope, WorkspaceRole } from "../lib/types";
import { useResearchHistory } from "../screens/research/ResearchHistory";
import { WorkspaceResearchSearch } from "../screens/research/WorkspaceResearchSearch";
import { Button, buttonClass } from "./ui/Button";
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
      <Link to={`/w/${encodeURIComponent(workspaceId)}/p/${encodeURIComponent(projectId)}`} className="truncate hover:text-ink">
        {projectData.data?.name ?? "Project"}
      </Link>
    </>
  );
}

function ScopeNames({ workspaceId, projectId }: { workspaceId: string; projectId?: string }) {
  const workspace = useWorkspace(workspaceId);
  return (
    <nav aria-label="Scope" className="flex min-w-0 items-center gap-1.5 text-[13px] text-muted">
      <Link to={`/w/${encodeURIComponent(workspaceId)}`} className="truncate hover:text-ink">
        {workspace.data?.name ?? "Workspace"}
      </Link>
      {projectId ? <ProjectCrumb workspaceId={workspaceId} projectId={projectId} /> : null}
    </nav>
  );
}

function projectRoute(pathname: string) {
  return matchPath("/w/:workspaceId/p/:projectId", pathname) ??
    matchPath("/w/:workspaceId/p/:projectId/research", pathname) ??
    matchPath("/w/:workspaceId/p/:projectId/research/:planId", pathname) ??
    matchPath("/w/:workspaceId/p/:projectId/c/:campaignId", pathname);
}

function ScopeBreadcrumb() {
  const pathname = usePathname();
  const project = projectRoute(pathname);
  const workspaceOnly = matchPath("/w/:workspaceId", pathname);
  const workspaceId = project?.workspaceId ?? workspaceOnly?.workspaceId;
  if (!workspaceId) return null;
  return <ScopeNames workspaceId={workspaceId} projectId={project?.projectId} />;
}

function ProjectNavigation({ scope, planId, pathname, role }: { scope: ProjectScope; planId?: string; pathname: string; role?: WorkspaceRole }) {
  const project = useProject(scope);
  const canDraft = project.data?.durable === true && project.data.status === "active" && (role === "owner" || role === "developer");
  const projectHome = "/w/" + encodeURIComponent(scope.workspaceId) + "/p/" + encodeURIComponent(scope.projectId);
  const newPlan = researchPath(scope);
  return <div className="grid min-w-0 gap-3 border-t border-line pt-3">
    <nav aria-label="Project notebook" className="grid min-w-0 gap-1">
      <p className="studio-kicker px-2">Project notebook</p>
      <Link to={projectHome} aria-current={pathname.replace(/\/$/, "") === projectHome ? "page" : undefined}
        className="flex min-h-9 items-center gap-2 rounded-md px-2 text-sm text-muted hover:bg-hover aria-[current=page]:bg-select aria-[current=page]:text-ink">
        <FolderOpen size={15} className="shrink-0" aria-hidden /> Project overview
      </Link>
      {canDraft && <Link to={newPlan} aria-current={pathname.replace(/\/$/, "") === newPlan ? "page" : undefined}
        className="flex min-h-9 items-center gap-2 rounded-md px-2 text-sm text-muted hover:bg-hover aria-[current=page]:bg-select aria-[current=page]:text-ink">
        <Plus size={15} className="shrink-0" aria-hidden /> Draft in this project
      </Link>}
    </nav>
    <RecentResearch scope={scope} planId={planId} />
  </div>;
}
function RecentResearch({ scope, planId }: { scope: ProjectScope; planId?: string }) {
  const history = useResearchHistory(scope);
  const firstPage = history.data?.pages[0]?.items ?? [];
  const current = firstPage.find(plan => plan.id === planId);
  const recent = firstPage.filter(plan => plan.id !== planId && !plan.superseded_by_id);
  const plans = (current ? [current, ...recent] : recent).slice(0, 4);
  return plans.length ? <nav aria-label="Recent research" className="grid min-w-0 gap-1">
    <p className="px-2 text-xs font-medium text-subtle">Recent research</p>
    {plans.map(plan => {
      const title = plan.objective;
      return <Link to={researchPath(scope, plan.id)} key={plan.id} title={title} aria-current={plan.id === planId ? "page" : undefined}
        className="flex min-h-9 min-w-0 items-center gap-2 rounded-md px-2 text-sm text-muted hover:bg-hover aria-[current=page]:bg-select aria-[current=page]:text-ink">
        <FlaskConical size={14} className="shrink-0 text-brand" aria-hidden /><span className="truncate">{title}</span>
        {plan.revision > 1 && <span className="ml-auto shrink-0 text-xs text-subtle" aria-label={`Revision ${plan.revision}`}>r{plan.revision}</span>}</Link>;
    })}
  </nav> : null;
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
  const focusObjectiveAfterDrawer = useRef(false);
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem("recursion-rail") === "collapsed");
  const [theme, toggleTheme] = useTheme();
  const [searchOpen, setSearchOpen] = useState(false);
  const project = projectRoute(pathname);
  const searchWorkspaceId = project?.workspaceId ?? matchPath("/w/:workspaceId", pathname)?.workspaceId;
  const research = project?.planId;

  useLayoutEffect(() => {
    const open = (event: KeyboardEvent) => {
      if (!event.defaultPrevented && !event.isComposing && !event.repeat && !event.altKey &&
          (event.ctrlKey || event.metaKey) && event.shiftKey && event.key.toLowerCase() === "k" &&
          !document.activeElement?.closest("dialog[open]")) {
        event.preventDefault();
        setSearchOpen(true);
      }
    };
    window.addEventListener("keydown", open);
    return () => window.removeEventListener("keydown", open);
  }, []);

  useEffect(() => {
    setDrawerOpen(false);
  }, [pathname]);

  const destinations = [
    { to: "/", label: "Home", icon: Home },
    { to: "/projects", label: "Projects", icon: FolderOpen },
    { to: "/history", label: "Research history", icon: History },
    { to: "/journal", label: "Journal", icon: NotebookPen },
    { to: "/inbox", label: "Inbox", icon: Inbox },
  ];
  const railBody = (narrow: boolean) => {
    const nav = (
      <nav aria-label="Workspace" className="grid gap-1">
        {destinations.map(({ to, label, icon: Icon }) => {
          const inSection = pathname === to || (to === "/projects" && pathname.startsWith("/w/"));
          return <Link key={to} to={to} title={narrow ? label : undefined} aria-label={label}
            aria-current={inSection ? (pathname === to ? "page" : "location") : undefined}
            className={`flex min-h-10 items-center gap-2.5 rounded-md px-2.5 text-sm font-medium ${inSection
              ? "bg-select text-ink" : "text-muted hover:bg-hover hover:text-ink"}`}>
            <Icon size={16} className="shrink-0" aria-hidden /> {!narrow && label}
          </Link>;
        })}
      </nav>
    );

    return (
      <div className={`flex h-full min-h-0 flex-col gap-5 overflow-y-auto ${narrow ? "p-2" : "p-3"}`}>
        <div className="flex items-center gap-2.5 px-1">
          <span className="grid size-8 shrink-0 place-items-center text-brand" aria-hidden><Repeat2 size={22} /></span>
          {!narrow && <span className="text-xl font-semibold tracking-tight">Recursion</span>}
        </div>
        {pathname === "/" ? <Button variant="primary" aria-label="New research" title={narrow ? "New research" : undefined}
          onClick={() => {
            if (drawerOpen) {
              focusObjectiveAfterDrawer.current = true;
              setDrawerOpen(false);
            } else {
              document.getElementById("home-objective")?.focus();
            }
          }}><Plus size={16} aria-hidden />{!narrow && "New research"}</Button> :
          <Link to="/" aria-label="New research" title={narrow ? "New research" : undefined} className={buttonClass("primary", narrow ? "px-1" : "justify-start")}><Plus size={16} aria-hidden />{!narrow && "New research"}</Link>}
        <div className="grid gap-1">
          {!narrow && <p className="px-2 text-xs font-medium text-subtle">Workspace</p>}
          {nav}
        </div>
        {!narrow && project?.workspaceId && project.projectId && <ProjectNavigation
          scope={{ workspaceId: project.workspaceId, projectId: project.projectId }} planId={research} pathname={pathname} role={me.data?.workspace_roles?.[project.workspaceId]} />}
        <div className="mt-auto grid gap-1 border-t border-line pt-3">
          <Link to="/settings" aria-label="Settings" title={narrow ? "Settings" : undefined}
            className={buttonClass("ghost", "justify-start px-2.5")}><Settings size={16} aria-hidden />{!narrow && "Settings"}</Link>
          {!narrow && <>
          <div className="flex flex-wrap gap-x-3 px-1 text-xs text-muted">
            <Link className="hover:underline" to="/sample">Sample</Link>
          </div>
          <p className="truncate px-1 text-xs text-muted" title={me.data?.id}>
            {me.data?.display_name ?? me.data?.id ?? "Signed in"}
          </p>
          </>}
          <Button variant="ghost" onClick={signOut} className="justify-start px-2.5" aria-label="Sign out" title={narrow ? "Sign out" : undefined}>
            <LogOut size={15} aria-hidden /> {!narrow && "Sign out"}
          </Button>
          <Button variant="ghost" className="hidden justify-start px-2.5 min-[700px]:inline-flex" aria-label={narrow ? "Expand sidebar" : "Collapse sidebar"}
            title={narrow ? "Expand sidebar" : undefined} onClick={() => {
              setCollapsed(!narrow);
              localStorage.setItem("recursion-rail", narrow ? "expanded" : "collapsed");
            }}>
            {narrow ? <PanelLeftOpen size={16} aria-hidden /> : <><PanelLeftClose size={16} aria-hidden /> Collapse sidebar</>}
          </Button>
        </div>
      </div>
    );
  };

  return (
    <div style={collapsed ? { "--railw": "56px" } as CSSProperties : undefined}
      className="grid h-dvh grid-cols-1 overflow-hidden bg-bg text-ink min-[700px]:grid-cols-[var(--railw)_minmax(0,1fr)]">
      <a href="#main-content" className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:bg-panel focus:p-3">Skip to content</a>
      <aside className="hidden min-h-0 border-r border-line bg-rail min-[700px]:block">{railBody(collapsed)}</aside>

      <Dialog open={drawerOpen} title="Navigation" onClose={() => setDrawerOpen(false)}
        onAfterClose={() => {
          if (focusObjectiveAfterDrawer.current) {
            focusObjectiveAfterDrawer.current = false;
            document.getElementById("home-objective")?.focus();
          }
        }}>
        {drawerOpen && railBody(false)}
      </Dialog>
      <WorkspaceResearchSearch open={searchOpen} workspaceId={searchWorkspaceId}
        onClose={() => setSearchOpen(false)} />

      <div className="flex min-h-0 min-w-0 flex-col">
        <header className="flex h-14 flex-none items-center gap-3 border-b border-line bg-rail px-4 sm:px-7">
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
          <div className="ml-auto flex items-center gap-1">
            <Button variant="ghost" aria-label="Search research plans" title="Search research plans (Ctrl or Cmd + Shift + K)"
              aria-keyshortcuts="Control+Shift+K Meta+Shift+K"
              className="min-h-9 px-2" onClick={() => setSearchOpen(true)}><Search size={17} aria-hidden /></Button>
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
          <div className="workspace-surface mx-auto w-full max-w-[1440px] px-4 py-5 sm:px-7 sm:py-6">{children}</div>
        </main>
      </div>
    </div>
  );
}
