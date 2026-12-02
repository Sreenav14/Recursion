import type { CampaignOutcome, CampaignStatus } from "../../lib/types";

type Tone = "neutral" | "info" | "warning" | "failure" | "positive" | "brand";

const TONES: Record<Tone, string> = {
  neutral: "text-muted",
  info: "text-info",
  warning: "text-warning",
  failure: "text-failure",
  positive: "text-positive",
  brand: "text-brand",
};

interface ChipProps {
  tone?: Tone;
  children: React.ReactNode;
}

/** Status is never color-only (§2/WCAG): the dot accompanies a text label. */
export function Chip({ tone = "neutral", children }: ChipProps) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded border border-line bg-raised px-2 py-0.5 text-[11px] font-semibold ${TONES[tone]}`}
    >
      <span aria-hidden className="h-1.5 w-1.5 flex-none rounded-full bg-current" />
      {children}
    </span>
  );
}

/**
 * Campaign lifecycle status — the full C-1 machine (11 states).
 * Brand marks the active operation, never a scientific result
 * (handoff §4); positive is reserved for a completed technical
 * operation, clearly labelled. The scientific verdict lives on the
 * outcome chip below, not here. `frozen` is not a status (it is a
 * property of a draft) and never appears here.
 */
const STATUS_TONES: Record<CampaignStatus, Tone> = {
  draft: "neutral",
  queued: "info",
  running: "brand",
  pausing: "warning",
  paused: "warning",
  awaiting_approval: "warning",
  finalizing: "info",
  cancelling: "warning",
  cancelled: "failure",
  completed: "positive",
  failed: "failure",
};

const STATUS_LABELS: Record<CampaignStatus, string> = {
  draft: "draft",
  queued: "queued",
  running: "running",
  pausing: "pausing",
  paused: "paused",
  awaiting_approval: "awaiting approval",
  finalizing: "finalizing",
  cancelling: "cancelling",
  cancelled: "cancelled",
  completed: "completed",
  failed: "failed",
};

export function StatusChip({ status }: { status: CampaignStatus }) {
  return <Chip tone={STATUS_TONES[status]}>{STATUS_LABELS[status]}</Chip>;
}

const OUTCOME_TONES: Record<CampaignOutcome, Tone> = {
  verified_improvement: "positive",
  no_verified_improvement: "neutral",
  inconclusive: "warning",
};

const OUTCOME_LABELS: Record<CampaignOutcome, string> = {
  verified_improvement: "development gain observed",
  no_verified_improvement: "no qualifying development gain",
  inconclusive: "inconclusive",
};

/** The local campaign outcome. Durable verification is a separate runtime gate. */
export function OutcomeChip({ outcome, independentlyEvaluated = false }: {
  outcome: CampaignOutcome; independentlyEvaluated?: boolean;
}) {
  const label = independentlyEvaluated && outcome !== "inconclusive"
    ? (outcome === "verified_improvement" ? "verified improvement" : "no verified improvement")
    : OUTCOME_LABELS[outcome];
  return <Chip tone={OUTCOME_TONES[outcome]}>{label}</Chip>;
}
