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
  ChevronRight,
  PanelsTopLeft,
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
import { BrandMark } from "./ui/BrandMark";
import { Dialog } from "./ui/Dialog";

type Theme = "dark" | "light";

function focusHomeStart() {
  (document.getElementById("home-objective") ?? document.getElementById("home-research-access"))?.focus();
}

function useTheme(): [Theme, () => void] {
  const [theme, setTheme] = useState<Theme>(() =>
    typeof localStorage !== "undefined" &&
    localStorage.getItem("recursion-theme") === "dark"
      ? "dark"
      : "light",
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
      <ChevronRight size={15} aria-hidden className="shrink-0" />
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
      <p className="eyebrow mb-1 px-3">Project notebook</p>
      <Link to={projectHome} aria-current={pathname.replace(/\/$/, "") === projectHome ? "page" : undefined}
        className="rail-link text-[13px]">
        <FolderOpen size={15} className="shrink-0" aria-hidden /> Project overview
      </Link>
      {canDraft && <Link to={newPlan} aria-current={pathname.replace(/\/$/, "") === newPlan ? "page" : undefined}
        className="rail-link text-[13px]">
        <Plus size={15} className="shrink-0" aria-hidden /> Draft in this project
      </Link>}
    </nav>
    {project.data?.durable === true && <RecentResearch scope={scope} planId={planId} />}
  </div>;
}
function RecentResearch({ scope, planId }: { scope: ProjectScope; planId?: string }) {
  const history = useResearchHistory(scope);
  const firstPage = history.data?.pages[0]?.items ?? [];
  const current = firstPage.find(plan => plan.id === planId);
  const recent = firstPage.filter(plan => plan.id !== planId && !plan.superseded_by_id);
  const plans = (current ? [current, ...recent] : recent).slice(0, 4);
  return plans.length ? <nav aria-label="Recent research" className="grid min-w-0 gap-1">
    <p className="eyebrow mb-1 px-3">Recent research</p>
    {plans.map(plan => {
      const title = plan.objective;
      return <Link to={researchPath(scope, plan.id)} key={plan.id} title={title} aria-current={plan.id === planId ? "page" : undefined}
        className="rail-link text-[13px]">
        <FlaskConical size={14} className="shrink-0 text-brand" aria-hidden /><span className="truncate">{title}</span>
        {plan.revision > 1 && <span className="ml-auto shrink-0 text-xs text-subtle" aria-label={`Revision ${plan.revision}`}>r{plan.revision}</span>}</Link>;
    })}
  </nav> : null;
}

/**
 * App shell with a responsive rail and mobile drawer below 700px
 * (handoff §4). Navigation carries scope IDs in the URL; the fixture
 * identity of the prototype is replaced by the session response.
 */
export function AppShell({ children }: { children: ReactNode }) {
  const { signOut } = useSession();
  const me = useMe();
  const pathname = usePathname();
  const landing = pathname === "/";
  const [drawerOpen, setDrawerOpen] = useState(false);
  const focusObjectiveRequested = useRef(false);
  const sidebarToggle = useRef<HTMLButtonElement>(null);
  const drawerToggle = useRef<HTMLButtonElement>(null);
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

  useLayoutEffect(() => {
    if (landing && focusObjectiveRequested.current && !drawerOpen && !document.querySelector("dialog[open]")) {
      focusObjectiveRequested.current = false;
      focusHomeStart();
    }
  }, [landing, drawerOpen]);

  useEffect(() => {
    setDrawerOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (!drawerOpen) return;
    const desktop = window.matchMedia?.("(min-width: 700px)");
    if (!desktop) return;
    const closeOnDesktop = () => {
      if (desktop.matches) setDrawerOpen(false);
    };
    desktop.addEventListener("change", closeOnDesktop);
    return () => desktop.removeEventListener("change", closeOnDesktop);
  }, [drawerOpen]);

  const destinations = [
    { to: "/", label: "Home", icon: Home },
    { to: "/projects", label: "Projects", icon: FolderOpen },
    { to: "/history", label: "Research history", icon: History },
    { to: "/journal", label: "Journal", icon: NotebookPen },
    { to: "/inbox", label: "Inbox", icon: Inbox },
  ];
  const section = destinations.find(item => item.to === pathname)?.label ??
    (pathname === "/settings" ? "Settings" : "Recursion");
  const pageTitle = research ? "Research study" : project?.campaignId ? "Research campaign"
    : matchPath("/w/:workspaceId/p/:projectId/research", pathname) ? "New research" : project ? "Project" : searchWorkspaceId ? "Workspace"
    : pathname === "/sample" ? "Sample workspace" : section;
  useEffect(() => {
    const originalTitle = document.title;
    document.title = pageTitle === "Recursion" ? "Recursion" : pageTitle + " · Recursion";
    return () => { document.title = originalTitle; };
  }, [pageTitle]);

  const accountName = me.data?.display_name || me.data?.id || "Signed in";
  const initials = accountName.trim().split(/\s+/).slice(0, 2).map(word => word[0]).join("").toUpperCase();
  const railBody = (narrow: boolean) => {
    const nav = (
      <nav aria-label="Workspace" className="grid gap-1">
        {destinations.map(({ to, label, icon: Icon }) => {
          const inSection = pathname === to || (to === "/projects" && pathname.startsWith("/w/"));
          return <Link key={to} to={to} title={narrow ? label : undefined} aria-label={label}
            aria-current={inSection ? (pathname === to ? "page" : "location") : undefined}
            className="rail-link">
            <Icon size={18} aria-hidden /> {!narrow && label}
          </Link>;
        })}
      </nav>
    );

    return (
      <div className={`flex h-full min-h-0 flex-col gap-5 overflow-y-auto ${narrow ? "rail-mini px-2 py-4" : "p-4"}`}>
        <div className="flex min-h-9 items-center gap-2.5 px-1">
          <BrandMark className="size-9 shrink-0" />
          {!narrow && <span className="text-[21px] font-bold tracking-[-0.045em]">Recursion</span>}
        </div>
        {pathname === "/" ? <Button variant="primary" className="rail-new" aria-label="New research" title={narrow ? "New research" : undefined}
          onClick={() => {
            if (drawerOpen) {
              focusObjectiveRequested.current = true;
              setDrawerOpen(false);
            } else {
              focusHomeStart();
            }
          }}><Plus size={16} aria-hidden />{!narrow && "New research"}</Button> :
          <Link to="/" aria-label="New research" onClick={event => {
            if (!event.defaultPrevented && event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
              focusObjectiveRequested.current = true;
            }
          }} title={narrow ? "New research" : undefined} className={buttonClass("primary", "rail-new")}><Plus size={16} aria-hidden />{!narrow && "New research"}</Link>}
        <div className="grid gap-1">
          {!narrow && <p className="eyebrow mb-1 px-3">Workspace</p>}
          {nav}
        </div>
        {!narrow && project?.workspaceId && project.projectId && <ProjectNavigation
          scope={{ workspaceId: project.workspaceId, projectId: project.projectId }} planId={research} pathname={pathname} role={me.data?.workspace_roles?.[project.workspaceId]} />}
        <div className="mt-auto grid min-w-0 gap-1">
          <Link to="/sample" aria-label="Sample" title={narrow ? "Sample" : undefined} className="rail-link">
            <PanelsTopLeft size={18} aria-hidden />{!narrow && "Sample"}
          </Link>
          <Link to="/settings" aria-label="Settings" title={narrow ? "Settings" : undefined}
            aria-current={pathname === "/settings" ? "page" : undefined} className="rail-link">
            <Settings size={18} aria-hidden />{!narrow && "Settings"}
          </Link>
          <div className="mt-2 border-t border-line pt-3">
            {!narrow && <div className="rail-profile grid min-w-0 items-center gap-x-2.5 px-1">
              <span aria-hidden className="icon-tile teal row-span-2 rounded-full text-sm font-semibold">{initials}</span>
              <p className="truncate text-[13px] font-semibold" title={me.data?.id}>{accountName}</p>
              <button type="button" onClick={signOut} className="justify-self-start text-xs text-muted hover:text-brand hover:underline">Sign out</button>
            </div>}
            {narrow && <button type="button" onClick={signOut} className="rail-link w-full" aria-label="Sign out" title="Sign out">
              <LogOut size={18} aria-hidden />
            </button>}
          </div>
        </div>
      </div>
    );
  };

  return (
    <div data-landing={landing || undefined} style={collapsed ? { "--railw": "64px" } as CSSProperties : undefined}
      className="grid h-dvh grid-cols-1 overflow-hidden bg-bg text-ink min-[700px]:grid-cols-[var(--railw)_minmax(0,1fr)]">
      <a href="#main-content" className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:bg-panel focus:p-3">Skip to content</a>
      <aside className="hidden min-h-0 border-r border-line bg-rail min-[700px]:block">{railBody(collapsed)}</aside>

      <Dialog open={drawerOpen} title="Navigation" onClose={() => setDrawerOpen(false)}
        onAfterClose={() => {
          if (focusObjectiveRequested.current) {
            focusObjectiveRequested.current = false;
            focusHomeStart();
          } else if (drawerToggle.current?.getClientRects().length) {
            drawerToggle.current.focus({ preventScroll: true });
          } else if (sidebarToggle.current?.getClientRects().length) {
            sidebarToggle.current.focus({ preventScroll: true });
          }
        }}>
        {drawerOpen && railBody(false)}
      </Dialog>
      <WorkspaceResearchSearch open={searchOpen} workspaceId={searchWorkspaceId}
        onClose={() => setSearchOpen(false)} />

      <div className="flex min-h-0 min-w-0 flex-col">
        <header className="flex h-16 flex-none items-center gap-2 border-b border-line bg-rail px-3 sm:gap-3 sm:px-6">
          <Button
            variant="ghost"
            ref={drawerToggle}
            aria-label={drawerOpen ? "Close navigation" : "Open navigation"}
            aria-expanded={drawerOpen}
            aria-haspopup="dialog"
            className="shell-touch-control justify-center px-2 min-[700px]:hidden"
            onClick={() => setDrawerOpen((open) => !open)}
          >
            {drawerOpen ? <X size={18} /> : <Menu size={18} />}
          </Button>
          <Button ref={sidebarToggle} variant="ghost" className="hidden shrink-0 px-2 min-[700px]:inline-flex"
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            title={collapsed ? "Expand sidebar" : "Collapse sidebar"} onClick={() => {
              setCollapsed(!collapsed);
              localStorage.setItem("recursion-rail", collapsed ? "expanded" : "collapsed");
            }}>
            {collapsed ? <PanelLeftOpen size={18} aria-hidden /> : <PanelLeftClose size={18} aria-hidden />}
          </Button>
          <span aria-hidden className="hidden h-5 w-px shrink-0 bg-line min-[700px]:block" />
          {searchWorkspaceId ? <ScopeBreadcrumb /> : <span className="truncate font-semibold">{section}</span>}
          <div className="ml-auto flex shrink-0 items-center gap-1 sm:gap-3">
            <Button variant="ghost" aria-label="Search research plans" title="Search research plans (Ctrl or Cmd + Shift + K)"
              aria-keyshortcuts="Control+Shift+K Meta+Shift+K"
              className="shell-search shell-touch-control" onClick={() => setSearchOpen(true)}>
              <Search size={16} aria-hidden />
              <span className="hidden min-[900px]:inline">Search research</span>
              <kbd aria-hidden className="ml-auto hidden rounded border border-line bg-panel px-1.5 font-sans text-[11px] text-subtle min-[1050px]:inline">Ctrl Shift K</kbd>
            </Button>
            <Button
              variant="ghost"
              aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
              className="shell-touch-control justify-center px-2"
              title={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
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
