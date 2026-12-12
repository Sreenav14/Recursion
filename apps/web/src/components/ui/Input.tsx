import {
  cloneElement,
  forwardRef,
  isValidElement,
  type InputHTMLAttributes,
  type ReactNode,
  type TextareaHTMLAttributes,
} from "react";

const CONTROL =
  "w-full min-w-0 field-control rounded-lg border border-control bg-panel px-3 py-2 text-sm text-ink placeholder:text-subtle disabled:cursor-not-allowed disabled:opacity-55";

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(
  function Input({ className = "", ...props }, ref) {
    return <input ref={ref} className={`${CONTROL} min-h-9 ${className}`} {...props} />;
  },
);

export function Textarea({ className = "", ...props }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea className={`${CONTROL} ${className}`} {...props} />;
}

interface FieldProps {
  label: string;
  htmlFor: string;
  error?: string;
  hint?: string;
  children: ReactNode;
}

/** Labelled control with field-specific error text (422s land here). */
export function Field({ label, htmlFor, error, hint, children }: FieldProps) {
  const messageId = `${htmlFor}-description`;
  const control = (error || hint) && isValidElement<{
    "aria-describedby"?: string; "aria-invalid"?: boolean | "true" | "false" | "grammar" | "spelling";
  }>(children) ? cloneElement(children, {
    "aria-describedby": [children.props["aria-describedby"], messageId].filter(Boolean).join(" "),
    "aria-invalid": error ? true : children.props["aria-invalid"],
  }) : children;
  return (
    <div className="grid min-w-0 gap-1.5">
      <label htmlFor={htmlFor} className="text-[13px] font-medium text-ink">
        {label}
      </label>
      {control}
      {error ? (
        <p id={messageId} role="alert" className="text-xs text-failure">
          {error}
        </p>
      ) : hint ? (
        <p id={messageId} className="text-xs text-subtle">{hint}</p>
      ) : null}
    </div>
  );
}
