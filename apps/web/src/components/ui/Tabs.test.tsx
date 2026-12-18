import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { Tabs } from "./Tabs";

it("describes positive badge counts without renaming tabs or announcing empty counts", () => {
  render(<Tabs active="agents" onChange={vi.fn()} tabs={[
    { id: "agents", label: "Agents", count: 1, countLabel: ["agent", "agents"] },
    { id: "evidence", label: "Evidence", count: 3, countLabel: ["source", "sources"] },
    { id: "experiments", label: "Experiments", count: 0, countLabel: ["recorded iteration", "recorded iterations"] },
    { id: "outputs", label: "Outputs" },
  ]}>Panel</Tabs>);

  expect(screen.getByRole("tab", { name: "Agents" })).toHaveAccessibleDescription("1 agent");
  expect(screen.getByRole("tab", { name: "Evidence" })).toHaveAccessibleDescription("3 sources");
  expect(screen.getByRole("tab", { name: "Experiments" })).not.toHaveAttribute("aria-describedby");
  expect(screen.getByRole("tab", { name: "Outputs" })).not.toHaveAttribute("aria-describedby");
});
