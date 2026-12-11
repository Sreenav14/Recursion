import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useRef, useState } from "react";
import { fileToBase64, saveVerifiedDownload, sha256Hex } from "../../api/client";
import { refreshAfterMutation, useArtifacts, useMe } from "../../api/queries";
import { useSession } from "../../api/session";
import { useIdempotentAction } from "../../lib/idempotency";
import type { ProjectScope } from "../../lib/types";
import { Button } from "../../components/ui/Button";
import { EmptyState } from "../../components/ui/EmptyState";
import { Field, Input } from "../../components/ui/Input";
import { Notice, ProblemNotice } from "../../components/ui/Notice";

export function ArtifactsTab({ scope, archived = false }: { scope: ProjectScope; archived?: boolean }) {
  const { client } = useSession();
  const queryClient = useQueryClient();
  const catalog = useArtifacts(scope);
  const role = useMe().data?.workspace_roles?.[scope.workspaceId];
  const writable = !archived && (role === "owner" || role === "developer");
  const artifacts = catalog.data?.items ?? [];
  const action = useIdempotentAction();
  const fileInput = useRef<HTMLInputElement>(null);

  const [name, setName] = useState("");
  const [mediaType, setMediaType] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [verified, setVerified] = useState<string | null>(null);
  const [downloadId, setDownloadId] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);

  const register = useMutation({
    mutationFn: async () => {
      if (file!.size > 1_050_000) throw new Error("Choose an artifact up to 1,050,000 bytes.");
      const input = {
        name: name.trim() || file!.name,
        media_type: mediaType.trim() || file!.type || "text/plain",
        content_base64: await fileToBase64(file!),
      };
      const identity = JSON.stringify([scope.workspaceId, scope.projectId, input.name, input.media_type, await sha256Hex(file!)]);
      return action.run(`create-artifact:${identity}`, (key) => client.createArtifact(scope, input, key));
    },
    onSuccess: () => {
      void refreshAfterMutation(queryClient, ["artifacts", scope.workspaceId, scope.projectId]);
      setName("");
      setMediaType("");
      setFile(null);
      if (fileInput.current) fileInput.current.value = "";
      setError(null);
    },
    onError: (err) => setError(err),
  });

  const download = async (artifactId: string, fallbackName: string) => {
    setBusyId(artifactId);
    setError(null);
    setVerified(null);
    try {
      const result = await client.downloadArtifact(scope, artifactId);
      const filename = await saveVerifiedDownload(result, fallbackName);
      setVerified(`SHA-256 verified for ${filename}.`);
    } catch (err) {
      setError(err);
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="grid gap-8">
      {writable && <section aria-label="Register artifact" className="rounded-lg border border-line bg-panel p-5">
        <h2 className="text-[15px] font-semibold">Register an artifact</h2>
        <p className="mt-1 text-sm text-muted">
          Register project evidence with a verified SHA-256 download.
        </p>
        <form
          className="mt-4 grid gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            setError(null);
            if (file) register.mutate();
          }}
        >
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Name (optional)" htmlFor="artifact-name">
              <Input
                id="artifact-name"
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="Defaults to the file name"
                maxLength={120}
              />
            </Field>
            <Field label="Media type (optional)" htmlFor="artifact-media">
              <Input
                id="artifact-media"
                value={mediaType}
                onChange={(event) => setMediaType(event.target.value)}
                placeholder="Defaults to the file type"
                maxLength={120}
              />
            </Field>
          </div>
          <Field label="File" htmlFor="artifact-file" hint="Up to 1,050,000 bytes.">
            <Input
              id="artifact-file"
              ref={fileInput}
              type="file"
              onChange={(event) => setFile(event.target.files?.[0] ?? null)}
            />
          </Field>
          <div>
            <Button type="submit" variant="primary" disabled={register.isPending || !file}>
              {register.isPending ? "Registering…" : "Register artifact"}
            </Button>
          </div>
        </form>
      </section>}

      <section aria-label="Artifacts" className="studio-panel grid gap-3 p-4 sm:p-5">
        <h2 className="text-[15px] font-semibold">Project artifacts</h2>
        {catalog.isPending ? <p role="status">Loading artifacts…</p> : catalog.isError ? (
          <div className="grid justify-items-start gap-3">
            <ProblemNotice error={catalog.error} />
            <Button disabled={catalog.isFetching} onClick={() => void catalog.refetch()}>Retry artifacts</Button>
          </div>
        ) : artifacts.length === 0 ? (
          <EmptyState
            title="No artifacts in this project"
            description={writable ? "Register a file to make it available in this project." :
              "Registered evidence will appear here."}
          />
        ) : (
          <ul className="divide-y divide-line border-y border-line">
          {artifacts.map((artifact) => (
            <li key={artifact.id} className="flex flex-wrap items-center gap-3 py-3">
              <div className="min-w-0 flex-1">
                <h3 className="break-words text-sm font-semibold">{artifact.name}</h3>
                <p className="mt-1 break-words text-xs text-muted">
                  {artifact.media_type} · {artifact.size_bytes.toLocaleString("en-US")} bytes
                </p>
                <details className="mt-1 text-xs text-muted">
                  <summary className="w-fit cursor-pointer">File checksum</summary>
                  <code className="mt-1 block break-all">{artifact.content_sha256}</code>
                </details>
              </div>
              <Button
                disabled={busyId !== null}
                className="min-h-11"
                aria-label={`Download ${artifact.name}`}
                onClick={() => void download(artifact.id, artifact.name)}
              >
                <Download size={15} aria-hidden />
                {busyId === artifact.id ? "Downloading…" : "Download"}
              </Button>
            </li>
          ))}
          </ul>
        )}
      </section>

      <section aria-label="Download by ID" className="rounded-lg border border-line bg-panel p-5">
        <h2 className="text-[15px] font-semibold">Download an artifact by ID</h2>
        <form
          className="mt-3 grid gap-3 sm:grid-cols-[1fr_auto] sm:items-end"
          onSubmit={(event) => {
            event.preventDefault();
            if (downloadId.trim()) void download(downloadId.trim(), "artifact");
          }}
        >
          <Field label="Artifact ID" htmlFor="artifact-download-id">
            <Input
              id="artifact-download-id"
              value={downloadId}
              onChange={(event) => setDownloadId(event.target.value)}
              placeholder="UUID of the artifact"
              className="font-mono text-xs"
              spellCheck={false}
            />
          </Field>
          <Button type="submit" disabled={busyId !== null || !downloadId.trim()}>
            <Download size={15} aria-hidden /> Download
          </Button>
        </form>
      </section>

      {verified ? <Notice tone="positive">{verified}</Notice> : null}
      {error ? <ProblemNotice error={error} /> : null}
    </div>
  );
}
