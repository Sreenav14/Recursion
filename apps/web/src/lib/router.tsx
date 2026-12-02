import { type AnchorHTMLAttributes, type MouseEvent, useEffect, useState } from "react";

/**
 * Minimal history router. Routes carry workspace/project/campaign IDs in
 * the path; screens read them from here and use them verbatim in query
 * keys and API calls (handoff §3: scope is never inferred from labels).
 */

export function navigate(to: string): void {
  if (window.location.pathname + window.location.search === to) return;
  window.history.pushState(null, "", to);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

export function usePathname(): string {
  const [path, setPath] = useState(() => window.location.pathname);
  useEffect(() => {
    const onPop = () => setPath(window.location.pathname);
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  return path;
}

/** Match `/w/:workspaceId/p/:projectId` style patterns. */
export function matchPath(pattern: string, pathname: string): Record<string, string> | null {
  const want = pattern.split("/").filter(Boolean);
  const got = pathname.split("/").filter(Boolean);
  if (want.length !== got.length) return null;
  const params: Record<string, string> = {};
  for (let i = 0; i < want.length; i += 1) {
    const w = want[i]!;
    const g = got[i]!;
    if (w.startsWith(":")) {
      try { params[w.slice(1)] = decodeURIComponent(g); }
      catch { return null; }
    }
    else if (w !== g) return null;
  }
  return params;
}

interface LinkProps extends AnchorHTMLAttributes<HTMLAnchorElement> {
  to: string;
}

export function Link({ to, onClick, ...props }: LinkProps) {
  const handle = (event: MouseEvent<HTMLAnchorElement>) => {
    onClick?.(event);
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey ||
        event.altKey || event.currentTarget.hasAttribute("download") ||
        (event.currentTarget.target && event.currentTarget.target !== "_self") || !to.startsWith("/") || to.startsWith("//")) return;
    event.preventDefault();
    navigate(to);
  };
  return <a href={to} onClick={handle} {...props} />;
}
