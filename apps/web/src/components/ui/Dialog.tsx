import { X } from "lucide-react";
import { type ReactNode, type RefObject, useEffect, useRef } from "react";
import { Button } from "./Button";

interface DialogProps {
  open: boolean;
  title: string;
  onClose: () => void;
  onAfterClose?: () => void;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
  initialFocus?: RefObject<HTMLElement | null>;
}

/**
 * Modal dialog on the native <dialog> element: focus is trapped by the
 * platform, Escape closes, backdrop click closes. Full screen-reader
 * behaviour still needs manual testing (handoff §4).
 */
export function Dialog({ open, title, onClose, onAfterClose, children, footer, wide, initialFocus }: DialogProps) {
  const ref = useRef<HTMLDialogElement>(null);
  const startedOnBackdrop = useRef(false);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open && typeof dialog.showModal === "function") {
      dialog.showModal();
      initialFocus?.current?.focus();
    }
    if (!open && dialog.open) dialog.close();
  }, [open, initialFocus]);

  return (
    <dialog
      ref={ref}
      aria-label={title}
      onClose={onAfterClose}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onPointerDown={(event) => {
        startedOnBackdrop.current = event.target === event.currentTarget;
      }}
      onClick={(event) => {
        const backdropClick = startedOnBackdrop.current && event.target === event.currentTarget;
        startedOnBackdrop.current = false;
        if (backdropClick) onClose();
      }}
      className={`max-h-[calc(100dvh-2rem)] overflow-y-auto rounded-2xl border border-line bg-panel p-0 text-ink shadow-overlay backdrop:bg-black/45 backdrop:backdrop-blur-sm ${wide ? "w-[min(840px,94vw)]" : "w-[min(480px,92vw)]"}`}
    >
      <div className="flex items-center justify-between gap-3 border-b border-line px-5 py-3.5">
        <h2 className="min-w-0 break-words text-[15px] font-semibold">{title}</h2>
        <Button variant="ghost" aria-label="Close dialog" onClick={onClose} className="min-h-8 shrink-0 px-2">
          <X size={16} />
        </Button>
      </div>
      <div className="px-5 py-4">{children}</div>
      {footer ? (
        <div className="flex flex-wrap justify-end gap-2 border-t border-line px-5 py-3.5">{footer}</div>
      ) : null}
    </dialog>
  );
}
