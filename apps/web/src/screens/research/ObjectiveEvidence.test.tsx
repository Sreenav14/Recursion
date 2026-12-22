import { render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { ObjectiveEvidence } from "./ObjectiveRunViews";

it("distinguishes an abstract-only receipt from a source without an available excerpt", () => {
  render(<ObjectiveEvidence study={{ collected_public_sources: [
    { id: "abstract", name: "Abstract receipt", source_kind: "publisher_deposited_abstract",
      url: "https://example.org/paper", excerpt: "The author's deposited abstract." },
    { id: "missing", name: "Reference receipt", url: "https://example.org/other", excerpt: " " },
  ] }} />);
  const [abstract, missing] = screen.getAllByRole("article");
  expect(within(abstract!).getByText("Abstract only. This receipt does not verify the full text.")).toBeVisible();
  expect(within(abstract!).getByText("Recorded excerpt")).toBeVisible();
  expect(within(missing!).getByText("No excerpt is available in this receipt.")).toBeVisible();
  expect(within(missing!).queryByText("Recorded excerpt")).toBeNull();
});
