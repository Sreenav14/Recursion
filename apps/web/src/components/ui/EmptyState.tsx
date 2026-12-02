import type { ReactNode } from "react";

interface EmptyStateProps {
  title: string;
  description: string;
  action?: ReactNode;
}

/** Empty states explain value and offer one achievable first action (§2). */
export function EmptyState({ title, description, action }: EmptyStateProps) {
  return (
    <div className="grid justify-items-start gap-2 rounded-lg border border-dashed border-line bg-panel px-5 py-6">
      <h3 className="text-[15px] font-semibold">{title}</h3>
      <p className="max-w-prose text-sm text-muted">{description}</p>
      {action}
    </div>
  );
}
