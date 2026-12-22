import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { ObjectiveEvidence } from "./ObjectiveRunViews";

it("keeps focus on the evidence page control when it reaches either boundary", () => {
  render(<ObjectiveEvidence study={{ collected_project_sources: Array.from({ length: 31 }, (_, i) => ({
    id: String(i), name: "Evidence " + (i + 1),
  })) }} />);
  const next = screen.getByRole("button", { name: "Next" });
  const previous = screen.getByRole("button", { name: "Previous" });
  const status = within(screen.getByRole("group", { name: "Source pages" })).getByRole("status");
  next.focus();
  fireEvent.click(next);
  expect(status).toHaveTextContent(/31\u201331 of 31/);
  expect(next).toHaveFocus();
  expect(next).toHaveAttribute("aria-disabled", "true");
  fireEvent.click(next);
  expect(status).toHaveTextContent(/31\u201331 of 31/);
  previous.focus();
  fireEvent.click(previous);
  expect(status).toHaveTextContent(/1\u201330 of 31/);
  expect(previous).toHaveFocus();
  expect(previous).toHaveAttribute("aria-disabled", "true");
});
