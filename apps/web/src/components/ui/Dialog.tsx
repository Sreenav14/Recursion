import { X } from "lucide-react";
import { type ReactNode, useEffect, useRef } from "react";
import { Button } from "./Button";

interface DialogProps {
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
}

/**
 * Modal dialog on the native <dialog> element: focus is trapped by the
 * platform, Escape closes, backdrop click closes. Full screen-reader
 * behaviour still needs manual testing (handoff §4).
 */
export function Dialog({ open, title, onClose, children, footer }: DialogProps) {
  const ref = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open && typeof dialog.showModal === "function") dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);

  return (
    <dialog
      ref={ref}
      aria-label={title}
      onClose={onClose}
      onClick={(event) => {
        if (event.target === ref.current) onClose();
      }}
      className="max-h-[calc(100dvh-2rem)] w-[min(480px,92vw)] overflow-y-auto rounded-lg border border-line bg-panel p-0 text-ink shadow-overlay backdrop:bg-black/60"
    >
      <div className="flex items-center justify-between border-b border-line px-5 py-3.5">
        <h2 className="text-[15px] font-semibold">{title}</h2>
        <Button variant="ghost" aria-label="Close dialog" onClick={onClose} className="min-h-8 px-2">
          <X size={16} />
        </Button>
      </div>
      <div className="px-5 py-4">{children}</div>
      {footer ? (
        <div className="flex justify-end gap-2 border-t border-line px-5 py-3.5">{footer}</div>
      ) : null}
    </dialog>
  );
}
