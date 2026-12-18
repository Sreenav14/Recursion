
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { DurableKnowledgeTab } from "./DurableKnowledgeTab";
import { ReportsTab } from "./ReportsTab";
import { SourcesTab } from "./SourcesTab";

const mocks = vi.hoisted(() => ({
  useSources: vi.fn(),
  useSourceVersions: vi.fn(),
  useCampaigns: vi.fn(),
  useArtifacts: vi.fn(),
  client: { listKnowledgeCorpusPage: vi.fn(), knowledgeIndexStatus: vi.fn(), knowledgeUsage: vi.fn(), searchSources: vi.fn() },
}));
vi.mock("../../api/queries", () => ({
  ...mocks, refreshAfterMutation: vi.fn(), useMe: () => ({ data: { workspace_roles: { w: "viewer" } } }),
}));
vi.mock("../../api/session", () => ({ useSession: () => ({ client: mocks.client }) }));
vi.mock("./CorpusCatalog", () => ({ CorpusCatalog: () => null }));

const scope = { workspaceId: "w", projectId: "p" };

it("keeps a saved revision distinct from indexed evidence and reveals checksum on demand", () => {
  const source = { id: "version-7", source_id: "source-1", name: "Water quality notes", revision: 7, size_bytes: 18, status: "ready", kind: "text", content_sha256: "a".repeat(64) };
  mocks.useSources.mockReturnValue({ data: { items: [source] } });
  mocks.useSourceVersions.mockReturnValue({ data: { items: [source] } });
  render(<QueryClientProvider client={new QueryClient()}><SourcesTab scope={scope} archived /></QueryClientProvider>);
  expect(screen.getByText("Revision saved")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Upload source" })).not.toBeInTheDocument();
  expect(screen.queryByText(source.content_sha256)).not.toBeInTheDocument();
  const revisions = screen.getByRole("button", { name: "View revisions of Water quality notes" });
  fireEvent.click(revisions);
  expect(revisions).toHaveAttribute("aria-pressed", "true");
  const row = within(screen.getByRole("region", { name: "Source revisions" }));
  expect(row.getByRole("heading", { name: "Revisions of Water quality notes" })).toBeInTheDocument();
  expect(row.getByText(source.content_sha256).closest("details")).not.toHaveAttribute("open");
  expect(row.getByRole("heading")).toHaveFocus();
  fireEvent.click(row.getByRole("button", { name: "Close revisions" }));
  expect(revisions).toHaveFocus();
});

it("shows evaluation provenance and opens the report route without claiming publication", () => {
  mocks.useCampaigns.mockReturnValue({ data: { items: [
    { id: "independent", objective: "Measured comparison", status: "completed", verification_status: "independently_evaluated", outcome: null },
    { id: "development", objective: "Development comparison", status: "completed", verification_status: "development_only", outcome: null },
    { id: "running", objective: "Still running", status: "running" },
  ] } });
  mocks.useArtifacts.mockReturnValue({ data: { items: [
    { id: "artifact-1", name: "Comparison output", media_type: "application/json", size_bytes: 178, content_sha256: "b".repeat(64) },
  ] } });
  render(<QueryClientProvider client={new QueryClient()}><ReportsTab scope={scope} durable archived /></QueryClientProvider>);
  expect(screen.getByRole("link", { name: "Browse research plans" })).toHaveAttribute("href", "/w/w/p/p");
  const reports = within(screen.getByRole("region", { name: "Campaign reports" }));
  expect(reports.getByText("Independently evaluated")).toBeInTheDocument();
  expect(reports.getByRole("link", { name: "Open report: Measured comparison" })).toHaveAttribute("href", "/w/w/p/p/c/independent?tab=report");
  expect(reports.queryByText("Development comparison")).not.toBeInTheDocument();
  expect(reports.queryByText("Still running")).not.toBeInTheDocument();
  expect(reports.getByText(/check whether its report is ready/i)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Download Comparison output" })).toBeInTheDocument();
});

it("pairs indexed excerpts with the exact source version and clears them when search changes", async () => {
  mocks.client.listKnowledgeCorpusPage.mockResolvedValue({ items: [{ id: "corpus-1", name: "Water notes" }] });
  mocks.client.knowledgeIndexStatus.mockResolvedValue({ id: "index-1", status: "ready", chunk_count: 1, retrieval_modes: ["vector"] });
  mocks.client.knowledgeUsage.mockResolvedValue([]);
  mocks.client.searchSources.mockResolvedValue([{ chunk_id: "chunk-1", source_id: "source-1", source_version_id: "version-7", source_name: "Water quality notes", excerpt: "Nitrate was measured weekly." }]);
  render(<QueryClientProvider client={new QueryClient()}><DurableKnowledgeTab scope={scope} archived={false} /></QueryClientProvider>);
  const input = await screen.findByLabelText("Search knowledge");
  fireEvent.change(input, { target: { value: "nitrate" } });
  fireEvent.click(screen.getByRole("button", { name: "Search" }));
  const excerpts = within(await screen.findByRole("list", { name: "Evidence excerpts" }));
  expect(excerpts.getByText("Nitrate was measured weekly.").tagName).toBe("BLOCKQUOTE");
  expect(excerpts.getByText("version-7").closest("details")).not.toHaveAttribute("open");
  expect(mocks.client.searchSources).toHaveBeenCalledWith(scope, "nitrate", "corpus-1", "vector", "index-1");
  fireEvent.change(input, { target: { value: "other" } });
  expect(screen.queryByRole("list", { name: "Evidence excerpts" })).not.toBeInTheDocument();
});
