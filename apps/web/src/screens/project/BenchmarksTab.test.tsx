
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { BenchmarksTab } from "./BenchmarksTab";

const numeric = { id: "numeric-version", dataset_id: "numeric", corpus_version_id: null, status: "ready",
  splits: [{ split: "dev", question_count: 8, sha256: "c".repeat(64) }] };
const client = { listDatasetImports: vi.fn(async () => [
  { id: "one", name: "Prepared bundle", status: "ready" },
  { id: "two", name: "New bundle", status: "queued" },
  { id: "three", name: "Rejected bundle", status: "failed" },
]) };
vi.mock("../../api/session", () => ({ useSession: () => ({ client }) }));
vi.mock("../../api/queries", () => ({
  refreshAfterMutation: vi.fn(),
  useMe: () => ({ data: { workspace_roles: { w: "viewer" } } }),
  useCorpora: () => ({ data: { items: [] } }),
  useDatasets: () => ({ data: { items: [{ id: "numeric", name: "Numeric development data", latest: numeric }] } }),
  useDatasetVersions: () => ({ data: { items: [numeric] } }),
  useProtocols: () => ({ data: { items: [] } }),
}));

it("separates numeric dataset metadata, actual import status and retrieval-only evaluation", async () => {
  render(<QueryClientProvider client={new QueryClient()}><BenchmarksTab scope={{ workspaceId: "w", projectId: "p" }} durable archived={false} /></QueryClientProvider>);
  const imports = within(await screen.findByRole("region", { name: "Recent dataset imports" }));
  expect(imports.getByText("Dataset ready")).toBeVisible();
  expect(imports.getByText("Queued for preparation")).toBeVisible();
  expect(imports.getByText("Import failed")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Browse dataset"), { target: { value: "numeric" } });
  const version = within(screen.getByRole("region", { name: "Selected dataset version" }));
  expect(version.getByRole("heading", { name: "Development dataset version" })).toBeVisible();
  expect(version.getByText("8 cases")).toBeVisible();
  expect(version.getByText(numeric.splits[0]!.sha256).closest("details")).not.toHaveAttribute("open");
  expect(screen.getByRole("region", { name: "Search evaluation protocols" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Save protocol" })).not.toBeInTheDocument();
});
