/** Nested open loops converge on a single point. */
export function BrandMark({ className = "size-9" }: { className?: string }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 40 40" fill="none" className={className}>
      <rect width="40" height="40" rx="9" fill="var(--primary)" />
      <g strokeLinecap="round" strokeWidth="3">
        <path stroke="var(--on)" d="M31.6 20A11.6 11.6 0 1 0 20 31.6" />
        <path stroke="var(--on)" strokeOpacity=".78" d="M13.5 20A6.5 6.5 0 1 0 20 13.5" />
      </g>
      <circle cx="20" cy="20" r="2.55" fill="var(--on)" />
    </svg>
  );
}
