/**
 * Budget display math (handoff §6, contract C-3). Money is integer USD
 * micros end to end and travels as a DECIMAL STRING in API responses,
 * so formatting here is BigInt-exact: no value ever passes through a
 * float. Conversion to a display string happens here and nowhere else.
 * The UI never sets authoritative spend — the server reserves/enforces.
 */

/** Parse a decimal-string micros value; throws on anything else. */
export function parseMicros(value: string): bigint {
  if (!/^-?\d+$/.test(value.trim())) {
    throw new RangeError(`not an integer micros string: ${JSON.stringify(value)}`);
  }
  return BigInt(value.trim());
}

function groupThousands(digits: string): string {
  return digits.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}

/** Format decimal-string micros as USD for display only, e.g. "1234567" -> "$1.23". */
export function formatMicros(value: string | number): string {
  const micros = typeof value === "number" ? BigInt(value) : parseMicros(value);
  const sign = micros < 0n ? "-" : "";
  const abs = micros < 0n ? -micros : micros;
  const dollars = abs / 1_000_000n;
  const cents = (abs % 1_000_000n) / 10_000n;
  return `${sign}$${groupThousands(dollars.toString())}.${cents.toString().padStart(2, "0")}`;
}

/** Exact micros value as text, for places where rounding would mislead. */
export function formatMicrosExact(value: string | number): string {
  const micros = typeof value === "number" ? BigInt(value) : parseMicros(value);
  return `${formatMicros(value)} (${groupThousands(micros.toString())} µ$)`;
}

/** Available = max(0, cap − spent − reserved), on decimal strings. */
export function availableMicros(cap: string, spent: string, reserved: string): string {
  const left = parseMicros(cap) - parseMicros(spent) - parseMicros(reserved);
  return (left > 0n ? left : 0n).toString();
}

/** Whole-percent share of `part` in `whole` (display bar widths only). */
export function microsPercent(part: string, whole: string): number {
  const w = parseMicros(whole);
  if (w <= 0n) return 0;
  const pct = Number((parseMicros(part) * 10_000n) / w) / 100;
  return Math.min(100, Math.max(0, pct));
}

/** Render decimal-string micros as an editable USD amount, e.g. "5000000" -> "5.00". */
export function microsToDollarsText(value: string): string {
  const micros = parseMicros(value);
  const dollars = micros / 1_000_000n;
  const frac = (micros % 1_000_000n).toString().padStart(6, "0").replace(/0+$/, "");
  return frac ? `${dollars.toString()}.${frac}` : dollars.toString();
}

/**
 * Parse a user-entered USD amount into integer micros for a request
 * body (the create/patch schemas declare a JSON integer). Returns null
 * when the text is not a valid non-negative safe-integer amount.
 */
export function dollarsToMicros(text: string): number | null {
  const trimmed = text.trim();
  if (!/^\d+(\.\d{1,6})?$/.test(trimmed)) return null;
  const [whole, frac = ""] = trimmed.split(".");
  const micros = Number(whole) * 1_000_000 + Number(frac.padEnd(6, "0"));
  return Number.isSafeInteger(micros) ? micros : null;
}
