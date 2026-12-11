import { AlertTriangle, CheckCircle2, Info, XCircle } from "lucide-react";
import type { ReactNode } from "react";
import { ApiError } from "../../lib/problem";

type Tone = "info" | "warning" | "failure" | "positive";

const STYLES: Record<Tone, { classes: string; Icon: typeof Info }> = {
  info: { classes: "border-info/50 text-info", Icon: Info },
  warning: { classes: "border-warning/50 text-warning", Icon: AlertTriangle },
  failure: { classes: "border-failure/50 text-failure", Icon: XCircle },
  positive: { classes: "border-positive/50 text-positive", Icon: CheckCircle2 },
};

export function Notice({ tone, children }: { tone: Tone; children: ReactNode }) {
  const { classes, Icon } = STYLES[tone];
  return (
    <div
      role={tone === "failure" ? "alert" : "status"}
      className={`flex items-start gap-2.5 rounded-md border bg-panel px-3.5 py-3 text-sm ${classes}`}
    >
      <Icon size={16} className="mt-0.5 flex-none" aria-hidden />
      <div className="min-w-0 text-ink">{children}</div>
    </div>
  );
}

/**
 * Render an API failure as a safe user-facing notice (handoff §6):
 * the problem detail, its stable code and the request ID for support —
 * never a stack trace or secret.
 */
export function ProblemNotice({ error }: { error: unknown }) {
  if (error instanceof ApiError) {
    const { problem } = error;
    return (
      <Notice tone={problem.status === 404 ? "warning" : "failure"}>
        <p className="font-medium">{problem.title}</p>
        <p className="text-muted">{problem.detail}</p>
        <p className="mt-1 font-mono text-[11px] text-subtle">
          {problem.code}{problem.request_id && problem.request_id !== "unavailable" && ` · request ${problem.request_id}`}
        </p>
      </Notice>
    );
  }
  return (
    <Notice tone="failure">
      <p className="font-medium">Something went wrong</p>
      <p className="text-muted">{error instanceof Error ? error.message : String(error)}</p>
    </Notice>
  );
}
