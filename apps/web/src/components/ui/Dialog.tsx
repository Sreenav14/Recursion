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
 * Native dialog keeps the underlying page inert. Tab wraps within the
 * dialog, Escape closes it, and a click that starts on the backdrop dismisses it.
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
      onKeyDown={(event) => {
        if (event.defaultPrevented || event.key !== "Tab" || event.ctrlKey || event.altKey || event.metaKey) return;
        const dialog = event.currentTarget;
        const controls = [...dialog.querySelectorAll<HTMLElement>(
          "a[href], button, input, select, textarea, summary, [contenteditable=true], [tabindex]",
        )].filter(control => (control.tabIndex >= 0 || (control.matches("summary") && !control.hasAttribute("tabindex"))) &&
          !control.matches(":disabled") && !control.closest("[inert]") &&
          control.getClientRects().length > 0 && getComputedStyle(control).visibility === "visible");
        const first = controls[0];
        const last = controls.at(-1);
        if (!first || !last) return;
        const focused = dialog.ownerDocument.activeElement;
        if (event.shiftKey ? focused === first : focused === last) {
          event.preventDefault();
          (event.shiftKey ? last : first).focus();
        }
      }}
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
      className={`max-h-[calc(100dvh-2rem)] overflow-y-auto rounded-[var(--surface-radius)] border border-line bg-panel p-0 text-ink shadow-overlay backdrop:bg-black/45 backdrop:backdrop-blur-sm ${wide ? "w-[min(840px,94vw)]" : "w-[min(480px,92vw)]"}`}
    >
      <div className="flex items-center justify-between gap-3 border-b border-line px-5 py-3.5">
        <h2 className="studio-heading min-w-0 break-words">{title}</h2>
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
