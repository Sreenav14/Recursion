import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { RepositoryAttachment, useRepositoryAttachment } from "./RepositoryAttachment";
import type { RepositoryUpload } from "../../lib/research";

const client = vi.hoisted(() => ({ queueRepositoryUpload: vi.fn(), repositoryUploadStatus: vi.fn(),
  uploadRepository: vi.fn() }));
vi.mock("../../api/session", () => ({ useSession: () => ({ client }) }));

const scope = { workspaceId: "w", projectId: "p" };

function Attachment() {
  return <RepositoryAttachment attachment={useRepositoryAttachment(scope, true)} id="archive" />;
}

it("waits for the scoped background receipt and explains a rejected archive", async () => {
  const id = "upload";
  let finish!: (value: RepositoryUpload) => void;
  client.queueRepositoryUpload.mockResolvedValue({ id, status: "queued", snapshot: null });
  client.repositoryUploadStatus.mockImplementation(() => new Promise<RepositoryUpload>(resolve => { finish = resolve; }));
  render(<QueryClientProvider client={new QueryClient()}><Attachment /></QueryClientProvider>);
  const source = new File(["bytes"], "source.zip");
  fireEvent.change(screen.getByLabelText("Repository source ZIP"), { target: { files: [source] } });
  fireEvent.click(screen.getByRole("button", { name: "Attach and inspect source" }));
  expect(await screen.findByRole("status")).toHaveTextContent("background");
  expect(screen.getByRole("button", { name: /^Inspecting source/ })).toBeDisabled();
  expect(client.queueRepositoryUpload).toHaveBeenCalledWith(scope, source);
  expect(client.repositoryUploadStatus).toHaveBeenCalledWith(scope, id, expect.any(AbortSignal));
  expect(client.uploadRepository).not.toHaveBeenCalled();
  finish({ id, status: "failed", error: "invalid_repository", snapshot: null });
  expect(await screen.findByRole("alert")).toHaveTextContent("The worker rejected this ZIP");
});

it("shows the pinned snapshot provenance and only detaches the selection from the draft", async () => {
  client.queueRepositoryUpload.mockResolvedValue({
    id: "upload", status: "succeeded",
    snapshot: { id: "saved", file_count: 12, analyzed_files: 3, archive_sha256: "a".repeat(64), manifest_sha256: "b".repeat(64) },
  });
  render(<QueryClientProvider client={new QueryClient()}><Attachment /></QueryClientProvider>);
  const source = new File(["bytes"], "source.zip");
  fireEvent.change(screen.getByLabelText("Repository source ZIP"), { target: { files: [source] } });
  fireEvent.click(screen.getByRole("button", { name: "Attach and inspect source" }));
  expect(await screen.findByText("Read-only snapshot attached to this draft.")).toBeVisible();
  expect(screen.getByText("Files inventoried").nextElementSibling).toHaveTextContent("12");
  expect(screen.getByText("a".repeat(64)).closest("details")).not.toHaveAttribute("open");
  fireEvent.click(screen.getByRole("button", { name: "Remove from draft" }));
  expect(screen.queryByText("Read-only snapshot attached to this draft.")).not.toBeInTheDocument();
  expect(screen.queryByText("Snapshot provenance")).not.toBeInTheDocument();
});
