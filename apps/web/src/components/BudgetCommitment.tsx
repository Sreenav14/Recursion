import { availableMicros, formatMicros, microsPercent } from "../lib/budget";

export interface BudgetDisplay {
  /** Authorization cap, decimal-string USD micros (contract C-3). */
  capMicros: string;
  /** Undefined when current ledger figures are unavailable. */
  spentMicros?: string;
  reservedMicros?: string;
  uncertainMicros?: string;
}

/**
 * Budget panel (handoff §6): integer USD micros as decimal strings,
 * formatted for display only (BigInt-exact). Available = max(0, cap −
 * spent − reserved). Uncertain usage is called out within spent.
 */
export function BudgetCommitment({ figures }: { figures: BudgetDisplay }) {
  const { capMicros, spentMicros, reservedMicros, uncertainMicros } = figures;
  const hasSpend = spentMicros !== undefined && reservedMicros !== undefined;
  const available = hasSpend ? availableMicros(capMicros, spentMicros, reservedMicros) : null;
  const spentPct = hasSpend ? microsPercent(spentMicros, capMicros) : 0;
  const reservedPct = hasSpend ? microsPercent(reservedMicros, capMicros) : 0;

  return (
    <section aria-label="Budget commitment" className="grid gap-3">
      <div className="flex items-baseline justify-between">
        <h2 className="text-[15px] font-semibold">Budget commitment</h2>
        <span className="tnum font-mono text-xs text-muted">
          cap {formatMicros(capMicros)}
        </span>
      </div>
      <div
        role="img"
        aria-label={
          hasSpend
            ? `Spent ${formatMicros(spentMicros)}, reserved ${formatMicros(reservedMicros)}, available ${formatMicros(available!)}`
            : `Budget cap ${formatMicros(capMicros)}, ledger totals unavailable`
        }
        className="flex h-2.5 w-full overflow-hidden rounded bg-raised"
      >
        <span style={{ width: `${spentPct}%` }} className="bg-positive" />
        <span style={{ width: `${reservedPct}%` }} className="bg-warning" />
      </div>
      <dl className="grid grid-cols-3 gap-3">
        <div>
          <dt className="text-xs text-subtle">Spent</dt>
          <dd className="tnum text-sm font-semibold">
            {hasSpend ? formatMicros(spentMicros) : "—"}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-subtle">Reserved</dt>
          <dd className="tnum text-sm font-semibold text-warning">
            {hasSpend ? formatMicros(reservedMicros) : "—"}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-subtle">Available</dt>
          <dd className="tnum text-sm font-semibold">
            {available !== null ? formatMicros(available) : "—"}
          </dd>
        </div>
      </dl>
      {!hasSpend ? (
        <p className="text-xs text-muted">
          Current ledger totals are unavailable.
        </p>
      ) : null}
      {uncertainMicros && uncertainMicros !== "0" ? (
        <p className="text-xs text-muted">
          Spent includes {formatMicros(uncertainMicros)} awaiting reconciliation.
        </p>
      ) : null}
      <p className="text-xs text-subtle">
        The cap authorizes spend; it is not a cost estimate. Reservations
        cover admitted work and protect final verification capacity.
      </p>
    </section>
  );
}
