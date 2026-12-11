import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Dialog } from "./Dialog";

describe("Dialog dismissal", () => {
  beforeEach(() => {
    vi.stubGlobal("HTMLDialogElement", window.HTMLDialogElement);
    Object.defineProperties(HTMLDialogElement.prototype, {
      showModal: { configurable: true, value(this: HTMLDialogElement) { this.open = true; } },
      close: {
        configurable: true,
        value(this: HTMLDialogElement) {
          this.open = false;
          this.dispatchEvent(new Event("close"));
        },
      },
    });
  });
  afterEach(() => {
    Reflect.deleteProperty(HTMLDialogElement.prototype, "showModal");
    Reflect.deleteProperty(HTMLDialogElement.prototype, "close");
    vi.unstubAllGlobals();
  });

  function renderDialog() {
    const dismissed = vi.fn();
    function Example() {
      const [open, setOpen] = useState(true);
      return (
        <Dialog open={open} title="Confirm project removal" onClose={() => { dismissed(); setOpen(false); }}>
          <p>Review project removal.</p>
        </Dialog>
      );
    }
    render(<Example />);
    return { dialog: screen.getByRole("dialog", { name: "Confirm project removal" }), dismissed };
  }

  it("requests one dismissal when pressing the labeled close button", () => {
    const { dialog, dismissed } = renderDialog();
    fireEvent.click(within(dialog).getByRole("button", { name: "Close dialog" }));
    expect(dismissed).toHaveBeenCalledTimes(1);
    expect(dialog).not.toHaveAttribute("open");
  });

  it("handles Escape through the controlled dismissal rather than closing twice", () => {
    const { dialog, dismissed } = renderDialog();
    const cancel = new Event("cancel", { cancelable: true });
    fireEvent(dialog, cancel);
    expect(cancel.defaultPrevented).toBe(true);
    expect(dismissed).toHaveBeenCalledTimes(1);
    expect(dialog).not.toHaveAttribute("open");
  });

  it("dismisses a backdrop click, not a drag starting in the dialog content", () => {
    const { dialog, dismissed } = renderDialog();
    fireEvent.pointerDown(within(dialog).getByText("Review project removal."));
    fireEvent.click(dialog);
    expect(dismissed).not.toHaveBeenCalled();
    fireEvent.pointerDown(dialog);
    fireEvent.click(dialog);
    expect(dismissed).toHaveBeenCalledTimes(1);
  });
});
