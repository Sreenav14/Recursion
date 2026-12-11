import { useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useSession } from "../../api/session";
import { Button } from "../../components/ui/Button";
import { Field, Input } from "../../components/ui/Input";
import { ProblemNotice } from "../../components/ui/Notice";
import type { RepositoryUpload } from "../../lib/research";
import type { ProjectScope } from "../../lib/types";

const active = ["queued", "running", "reconciling"];

export function useRepositoryAttachment(scope: ProjectScope, background = false) {
  const { client } = useSession();
  const [archive, setArchive] = useState<File>();
  const [accepted, setAccepted] = useState<RepositoryUpload>();
  const selected = useRef<File | undefined>(undefined);
  const upload = useMutation({
    mutationFn: async (file: File): Promise<RepositoryUpload> => background ? client.queueRepositoryUpload(scope, file)
      : { id: null, status: "succeeded", snapshot: await client.uploadRepository(scope, file) },
    onSuccess: (saved, source) => { if (selected.current === source) setAccepted(saved); },
  });
  const job = useQuery({
    queryKey: ["repository-upload", scope.workspaceId, scope.projectId, accepted?.id],
    enabled: Boolean(accepted?.id && active.includes(accepted.status)),
    queryFn: ({ signal }) => client.repositoryUploadStatus(scope, accepted!.id!, signal),
    refetchInterval: query => !query.state.data || active.includes(query.state.data.status) ? 1000 : false,
  });
  const completed = job.data ?? accepted;
  const snapshot = completed?.snapshot ?? undefined;
  const pending = upload.isPending || Boolean(completed && active.includes(completed.status));
  function select(file?: File) {
    selected.current = file;
    setArchive(file);
    setAccepted(undefined);
    upload.reset();
  }
  const error = archive && (!archive.name.toLowerCase().endsWith(".zip") || archive.size === 0 || archive.size > 10 * 1024 * 1024)
    ? "Choose a non-empty ZIP no larger than 10 MiB." : undefined;
  return { archive, snapshot, upload, select, error, job, completed, pending };
}

export function RepositoryAttachment({ attachment, id, disabled = false }: {
  attachment: ReturnType<typeof useRepositoryAttachment>; id: string; disabled?: boolean;
}) {
  const { archive, snapshot, upload, select, error, job, completed, pending } = attachment;
  const fileInput = useRef<HTMLInputElement>(null);
  return <div className="grid gap-3 border-t border-line pt-3">
    <Field label="Repository source ZIP" htmlFor={id} error={error}
      hint="Up to 10 MiB. Use a source archive without Git history or credentials. Intake reads source without running it.">
      <Input ref={fileInput} id={id} type="file" accept=".zip,application/zip" disabled={disabled || upload.isPending}
        onChange={event => select(event.target.files?.[0])} />
    </Field>
    {archive && <div className="flex flex-wrap items-center gap-2">
      {!snapshot && <Button disabled={disabled || pending || Boolean(error)} onClick={() => upload.mutate(archive)}>
        {pending ? "Inspecting source." : "Attach and inspect source"}
      </Button>}
      <Button variant="ghost" disabled={disabled || upload.isPending} onClick={() => {
        select(undefined);
        if (fileInput.current) fileInput.current.value = "";
      }}>{snapshot ? "Remove from draft" : "Clear selection"}</Button>
    </div>}
    {pending && completed?.id && <p role="status" className="text-sm text-muted">
      {completed.status === "reconciling" ? "Recovering background archive inspection."
        : completed.status === "running" ? "Inspecting this archive in the background."
          : "Archive inspection is queued in the background."}
    </p>}
    {completed?.status === "failed" && <p role="alert" className="text-sm text-failure">
      {completed.error === "invalid_repository" ? "The worker rejected this ZIP. Select a valid source archive."
        : "The worker could not inspect this archive."}</p>}
    {snapshot && <div className="grid gap-2">
      <p role="status" className="text-sm text-muted">Read-only snapshot attached to this draft.</p>
      <dl className="flex flex-wrap gap-x-5 gap-y-1 text-xs text-muted">
        <div><dt>Files inventoried</dt><dd className="tnum font-medium text-ink">{snapshot.file_count}</dd></div>
        <div><dt>Python files analyzed</dt><dd className="tnum font-medium text-ink">{snapshot.analyzed_files}</dd></div>
      </dl>
      <details className="text-xs text-muted">
        <summary className="w-fit cursor-pointer">Snapshot provenance</summary>
        <dl className="mt-2 grid gap-1">
          <div><dt>Archive SHA-256</dt><dd className="break-all font-mono">{snapshot.archive_sha256}</dd></div>
          <div><dt>Manifest SHA-256</dt><dd className="break-all font-mono">{snapshot.manifest_sha256}</dd></div>
        </dl>
      </details>
    </div>}
    {upload.error && <ProblemNotice error={upload.error} />}
    {job.error && <ProblemNotice error={job.error} />}
  </div>;
}
