import { type ButtonHTMLAttributes, forwardRef } from "react";

type Variant = "primary" | "default" | "ghost" | "danger";

const VARIANTS: Record<Variant, string> = {
  primary:
    "bg-[var(--primary)] text-onbrand border-[var(--primary)] font-semibold hover:bg-[var(--primary-hover)]",
  default: "bg-panel text-ink border-line hover:bg-hover hover:border-control",
  ghost: "bg-transparent text-muted border-transparent hover:bg-hover hover:text-ink",
  danger: "bg-panel text-failure border-failure hover:bg-hover",
};

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
}

export function buttonClass(variant: Variant = "default", className = "") {
  return `action-${variant} inline-flex min-h-9 items-center justify-center gap-2 max-w-full whitespace-normal [overflow-wrap:anywhere] rounded-[var(--radius)] border px-3 py-1.5 text-[13px] font-medium transition-colors duration-[var(--feedback)] disabled:cursor-not-allowed disabled:opacity-50 ${VARIANTS[variant]} ${className}`;
}

/** 36–40px buttons, 6–10px corners, distinguishable boundaries (§4). */
export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  ({ variant = "default", className = "", type = "button", ...props }, ref) => (
    <button
      ref={ref}
      type={type}
      className={buttonClass(variant, className)}
      {...props}
    />
  ),
);
Button.displayName = "Button";
