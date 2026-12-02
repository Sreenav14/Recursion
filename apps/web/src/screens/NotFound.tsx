import { buttonClass } from "../components/ui/Button";
import { Link } from "../lib/router";

export function NotFound() {
  return (
    <div className="grid gap-4">
      <h1 className="text-[29px] font-semibold tracking-tight">Page not found</h1>
      <p className="max-w-prose text-muted">
        This route does not exist. If you followed a link into a workspace
        or project, it may have been mistyped — access problems are shown
        on the workspace and project pages themselves, never hidden here.
      </p>
      <div>
        <Link to="/" className={buttonClass()}>Go home</Link>
      </div>
    </div>
  );
}
