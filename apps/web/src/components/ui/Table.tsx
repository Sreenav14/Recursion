import type { ReactNode, ThHTMLAttributes, TdHTMLAttributes } from "react";

/** Semantic table primitives; wrap in `.table-scroll` when wide (§3). */
export function Table({ children }: { children: ReactNode }) {
  return <table className="w-full border-collapse text-sm">{children}</table>;
}

export function THead({ children }: { children: ReactNode }) {
  return (
    <thead>
      <tr className="border-b border-line text-left">{children}</tr>
    </thead>
  );
}

export function Th({ children, ...props }: ThHTMLAttributes<HTMLTableCellElement>) {
  return (
    <th scope="col" className="px-3 py-2 text-xs font-semibold text-subtle" {...props}>
      {children}
    </th>
  );
}

export function Td({ children, ...props }: TdHTMLAttributes<HTMLTableCellElement>) {
  return (
    <td className="border-b border-line px-3 py-2.5 align-top" {...props}>
      {children}
    </td>
  );
}
