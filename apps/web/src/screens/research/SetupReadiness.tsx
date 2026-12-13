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

export function SetupReadiness({ checks }: { checks: SetupCheck[] }) {
  if (!checks.length) return null;
  const groups = states.map(group => ({ ...group, items: checks.filter(check => check.state === group.state) }));
  return <section aria-label="Experiment readiness" className="grid gap-2 rounded-xl bg-raised p-3 text-sm">
    <div className="flex flex-wrap items-baseline justify-between gap-2">
      <h3 className="font-semibold">Experiment readiness</h3>
      <span role="status" className="text-xs text-muted">
        {groups.map(group => group.items.length + " " + group.state).join(" · ")}
      </span>
    </div>
    <p>{checks.some(item => item.state === "blocked")
      ? "Address the blocked items below. Independent checks can proceed in parallel."
      : checks.some(item => item.state === "waiting")
        ? "Some requirements still need verification. Independent review is pending."
        : "These checks are ready. Independent approval is still required before execution."}</p>
    <ul className="grid gap-2">
      {groups.map(({ label, tone, items }) => items.map(item => <li key={item.key}
        className="grid gap-x-3 sm:grid-cols-[6rem_1fr]">
        <span className={`font-medium ${tone}`}>{label}</span>
        <div className="min-w-0 break-words">
          <strong>{item.key.replace(/_/g, " ").replace(/^./, first => first.toUpperCase())}</strong>
          {" "}<span className="text-muted">{item.detail}</span>
        </div>
      </li>))}
    </ul>
  </section>;
}
