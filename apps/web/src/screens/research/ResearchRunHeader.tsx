import type { ReactNode, Ref } from "react";
import { FlaskConical } from "lucide-react";
import { researchPath } from "../../lib/research";
import { Link } from "../../lib/router";
import type { ProjectScope } from "../../lib/types";

export function ResearchRunHeader({ scope, label, title, objective, summary, hypothesis, headingRef, actions, children, compact = false }: {
  scope: ProjectScope; label: string; title?: string | null; objective: string; hypothesis?: string | null;
  summary?: string; headingRef?: Ref<HTMLHeadingElement>; actions?: ReactNode; children?: ReactNode; compact?: boolean;
}) {
  return <header className="studio-header surface-card grid min-w-0 gap-3">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <p className="studio-kicker flex items-center gap-2"><FlaskConical size={14} aria-hidden />{label}</p>
      <div className="flex flex-wrap items-center gap-2">
        {!compact && <>
          <Link className="text-xs text-brand underline"
            to={researchPath(scope).replace(/\/research$/, "")}>Project overview</Link>
          <Link className="text-xs text-brand underline" to={researchPath(scope)}>New objective</Link>
        </>}
        {actions}
      </div>
    </div>
    <h1 ref={headingRef} tabIndex={-1} className="studio-title">{title ?? (objective.length > 90 ? "Research objective" : objective)}</h1>
    {summary && <p className="line-clamp-2 max-w-[100ch] break-words text-sm text-muted">{summary}</p>}
    {!compact && (title || objective.length > 90) && <details open={objective.length <= 280}>
      <summary className="cursor-pointer text-sm font-medium">Original objective</summary>
      <p className="mt-2 max-w-3xl whitespace-pre-wrap break-words text-sm">{objective}</p>
    </details>}
    {hypothesis && <p className="max-w-3xl break-words text-muted">{hypothesis}</p>}
    {children}
  </header>;
}
