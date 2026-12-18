import type { PythonPlanReview } from "../../lib/research";

type SetupCheck = {
  key: string;
  state: "ready" | "blocked" | "waiting";
  detail: string;
};

type ReviewWithChecks = PythonPlanReview & { setup_checks?: SetupCheck[] };

export function pendingSetupChecks(review?: ReviewWithChecks | null) {
  if (review?.status !== "pending" || !Array.isArray(review.setup_checks)) return [];
  return review.setup_checks;
}

const states = [
  { state: "blocked", label: "Blocked", tone: "text-warning" },
  { state: "waiting", label: "Waiting", tone: "text-muted" },
  { state: "ready", label: "Ready", tone: "text-positive" },
] as const;

export function SetupReadiness({ checks, review, hasProposedBaseline }: {
  checks: SetupCheck[];
  review?: PythonPlanReview | null;
  hasProposedBaseline?: boolean;
}) {
  if (!checks.length) return null;
  const groups = states.map(group => ({ ...group, items: checks.filter(check => check.state === group.state) }));
  return <section aria-label="Experiment readiness" className="grid gap-2 rounded-xl bg-raised p-3 text-sm">
    <div className="flex flex-wrap items-baseline justify-between gap-2">
      <h3 className="font-semibold">Experiment readiness</h3>
      <span role="status" className="text-xs text-muted">
        {groups.map(group => group.items.length + " " + group.state).join(" · ")}
      </span>
    </div>
    <p>{review?.evaluation_package_status === "unavailable"
      ? "Evaluation setup could not be checked. This does not establish that the objective is unsupported."
      : checks.some(item => item.state === "blocked")
        ? "Check the blocked items below before trying to start. A ready check does not authorize execution."
        : review?.evaluation_package_status === "package_requested"
          ? "Waiting for the independent evaluator’s decision. No action is needed on these checks while review is pending."
          : checks.some(item => item.state === "waiting")
            ? "Some requirements still need verification before execution. See the waiting items below."
            : "These checks are ready. Independent approval is still required before execution."}</p>
    <ul className="grid gap-2">
      {groups.map(({ label, tone, items }) => items.map(item => <li key={item.key}
        className="grid gap-x-3 sm:grid-cols-[6rem_1fr]">
        <span className={`font-medium ${tone}`}>{label}</span>
        <div className="min-w-0 break-words">
          <strong>{item.key.replace(/_/g, " ").replace(/^./, first => first.toUpperCase())}</strong>
          {" "}<span className="text-muted">{item.detail}</span>
          {item.key === "runtime" && item.state === "blocked" &&
            ["approved_runtime_required", "runtime_catalog_needs_review"].includes(review?.automatic_setup_blocker ?? "") &&
            <p>Ask the operator to check the approved environments for this project. This plan cannot run until a compatible environment is verified.</p>}
          {item.key === "baseline" && item.state === "blocked" && hasProposedBaseline &&
            <p>A baseline proposal is saved. The independent evaluator must verify and approve it before it can be used for scoring.</p>}
        </div>
      </li>))}
    </ul>
  </section>;
}
