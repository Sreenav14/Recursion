import { useMutation } from "@tanstack/react-query";
import { useDevelopmentInputAvailability } from "../../api/queries";
import { sha256Hex } from "../../api/client";
import { useSession } from "../../api/session";
import { useIdempotentAction } from "../../lib/idempotency";
import type { ProjectScope } from "../../lib/types";
import { Button } from "../../components/ui/Button";
import { Field, Input } from "../../components/ui/Input";
import { ProblemNotice } from "../../components/ui/Notice";

export function DevelopmentInputImportForm({ scope, onQueued }: { scope: ProjectScope; onQueued: () => Promise<unknown> }) {
  const { client } = useSession();
  const action = useIdempotentAction();
  const available = useDevelopmentInputAvailability(scope);
  const upload = useMutation({
    mutationFn: async (data: FormData) => {
      const file = data.get("file");
      if (!(file instanceof File) || file.size === 0 || file.size > 256 * 1024) {
        throw new Error("Choose a nonempty development bundle up to 256 KiB.");
      }
      const controls = [...data.entries()].filter(([name]) => name !== "file");
      const id = JSON.stringify([scope.workspaceId, scope.projectId, controls, await sha256Hex(file)]);
      return action.run(id, (key) => client.importDevelopmentInputs(scope, data, key));
    },
    onSuccess: onQueued,
  });
  if (available.data !== true) return (
    <section aria-label="Development dataset" className="studio-panel grid gap-2 p-4 sm:p-5">
      <h2 className="text-base font-semibold">Upload a development dataset</h2>
      {available.error ? <ProblemNotice error={available.error} /> : <p role="status" className="text-sm text-muted">
        {available.isPending ? "Checking the trusted dataset importer." :
          "Upload is unavailable until this project’s trusted importer is running and ready."}
      </p>}
    </section>
  );
  return (
    <section aria-label="Development dataset" className="studio-panel grid gap-3 p-4 sm:p-5">
      <h2 className="text-base font-semibold">Upload a development dataset</h2>
      <p className="text-sm text-muted">
        Provide source details and separate sandbox inputs and private scoring cases. Only the evaluator receives the scoring answers.
      </p>
      <form className="grid gap-3" onSubmit={(event) => {
        event.preventDefault();
        if (!upload.isPending) upload.mutate(new FormData(event.currentTarget));
      }}>
        <Field label="Dataset name" htmlFor="development-input-name">
          <Input id="development-input-name" name="name" required maxLength={120} />
        </Field>
        <Field label="Development bundle (JSON)" htmlFor="development-input-file" hint='Required sections: source, feature_schema, features, development_cases.'>
          <Input id="development-input-file" name="file" type="file" accept=".json,application/json" required />
        </Field>
        <div><Button variant="primary" type="submit" disabled={upload.isPending}>{upload.isPending ? "Queueing import" : "Import development dataset"}</Button></div>
        {upload.error && <ProblemNotice error={upload.error} />}
        {upload.isSuccess && <p role="status" className="text-sm text-positive">Upload queued for private preparation.</p>}
      </form>
    </section>
  );
}
