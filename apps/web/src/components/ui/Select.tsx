import { type SelectHTMLAttributes } from "react";

export function Select({ className = "", children, ...props }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select
      className={`min-h-9 w-full min-w-0 field-control rounded-lg border border-control bg-panel px-2.5 py-2 text-sm text-ink disabled:cursor-not-allowed disabled:opacity-55 ${className}`}
      {...props}
    >
      {children}
    </select>
  );
}
