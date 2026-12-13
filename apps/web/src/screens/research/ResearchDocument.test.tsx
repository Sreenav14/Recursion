import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ResearchDocument } from "./ResearchDocument";

describe("ResearchDocument", () => {
  it("renders structured content without executing generated HTML", () => {
    const document = [
      "## Conclusion", "**Prefer the first approach.**", "",
      "| Method | Outcome |", "| --- | --- |", "| Reference | Retained |", "",
      "1. Inspect data", "2. Compare results", "",
      "```python", "print(42)", "```", "",
      "$$", "x^2+y^2", "$$", "",
      "<script>window.attack = true</script>",
      "<img src=x onerror=alert(1)>",
    ].join("\n");
    const { container } = render(<ResearchDocument content={document} />);
    expect(screen.getByRole("heading", { name: "Conclusion" })).toBeInTheDocument();
    expect(screen.getByText("Prefer the first approach.").tagName).toBe("STRONG");
    expect(within(screen.getByRole("table")).getByText("Retained")).toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByText("print(42)")).toBeInTheDocument();
    expect(screen.getByText("x^2+y^2")).toBeInTheDocument();
    expect(container.querySelector("script,img")).toBeNull();
    expect(screen.getByText(/<script>/)).toBeInTheDocument();
  });

  it("preserves unfinished code and malformed tables as readable content", () => {
    render(<ResearchDocument content={"| A | B |\n| incorrect |\n\n```text\nunfinished"} />);
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.getByText("unfinished")).toBeInTheDocument();
  });
});
