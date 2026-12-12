import { useLayoutEffect, useRef } from "react";
import { buttonClass } from "../components/ui/Button";
import { Link } from "../lib/router";

export function NotFound() {
  const heading = useRef<HTMLHeadingElement>(null);
  useLayoutEffect(() => { heading.current?.focus(); }, []);
  return (
    <div className="mx-auto grid max-w-prose gap-4">
      <p className="text-xs font-medium text-muted">Navigation</p>
      <h1 ref={heading} tabIndex={-1} className="workspace-title">Page not found</h1>
      <p className="max-w-prose text-muted">
        This address does not match a Recursion page. Open Projects to find a workspace or project you can access.
      </p>
      <div className="flex flex-wrap gap-2">
        <Link to="/projects" className={buttonClass("primary")}>Open Projects</Link>
        <Link to="/" className={buttonClass("ghost")}>Go home</Link>
      </div>
    </div>
  );
}
