import { useEffect, useRef } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useSession } from "../../api/session";
import type { ProjectScope } from "../../lib/types";
import { researchPath, type ResearchPlan } from "../../lib/research";
import { navigate } from "../../lib/router";
import { Button } from "../../components/ui/Button";
import { ProblemNotice } from "../../components/ui/Notice";

export function PublicDatasetSetup({ scope, plan }: { scope: ProjectScope; plan: ResearchPlan }) {
  const { client } = useSession();
  const started = useRef(false);
  const attaching = useRef(false);
  const submit = useMutation({
    mutationFn: () => {
      const form = new FormData();
      form.set("name", "Public dataset discovery");
      form.set("plan_id", plan.id);
      return client.importDevelopmentInputs(scope, form, "discover-" + plan.id);
    },
  });
  const start = submit.mutate;
  useEffect(() => {
    if (!started.current) {
      started.current = true;
      start();
    }
  }, [start]);
  const id = submit.data?.id;
  const status = useQuery({
    queryKey: ["discovered-import", scope.workspaceId, scope.projectId, id],
    enabled: Boolean(id) && submit.data?.status !== "ready",
    queryFn: () => client.getDatasetImport(scope, id!),
    refetchInterval: query => query.state.data?.status === "queued" ? 2000 : false,
  });
  const attach = useMutation({
    mutationFn: async (datasetId: string) => {
      const version = await client.importedVersion(scope, datasetId);
      return client.reviseResearchPlan(scope, plan, plan.objective, "attach-" + plan.id + "-" + version.id,
        undefined, false, { dataset_version_id: version.id });
    },
    onSuccess: revision => {
      // The dataset changes the plan digest. Request review, never transfer execution consent.
      requestReview.mutate(revision);
    },
  });
  const requestReview = useMutation({
    mutationFn: async (revision: ResearchPlan) => {
      await client.requestPythonPlanReview(scope, revision);
      return revision;
    },
    onSuccess: revision => navigate(researchPath(scope, revision.id)),
  });
  const attachVersion = attach.mutate;
  const current = submit.data?.status === "ready" ? submit.data : status.data;
  const ready = current?.status === "ready" ? current.dataset_id : undefined;
  useEffect(() => {
    if (ready && !attaching.current) {
      attaching.current = true;
      attachVersion(ready);
    }
  }, [attachVersion, ready]);
  const savedRevision = attach.data;
  if (requestReview.error && savedRevision) return <div>
    <ProblemNotice error={requestReview.error} />
    <Button onClick={() => requestReview.mutate(savedRevision)}>Retry independent review</Button>
    <Button onClick={() => navigate(researchPath(scope, savedRevision.id))}>Open the saved revision</Button>
  </div>;
  const error = submit.error || status.error || attach.error;
  if (error) return <div><ProblemNotice error={error} /><Button onClick={() => {
    if (ready) attachVersion(ready);
    else if (id) void status.refetch();
    else start();
  }}>Retry dataset setup</Button></div>;
  if (current?.status === "failed") return <p role="status">The dataset importer could not publish the observations. Check the import under Benchmarks.</p>;
  return <div role="status">{submit.data?.name && <strong>{submit.data.name} · </strong>}
    {requestReview.isPending ? "Requesting independent review for the revised plan." :
    ready && submit.data?.status === "ready" ? "Reusing the prepared project dataset…" :
    ready ? "Attaching the verified dataset to a plan revision…" :
    id ? "Waiting for the dataset importer…" : "Checking project datasets before downloading public observations…"}
    <p className="text-muted">Training observations and development targets are kept separate. The revised plan requires a new review.</p>
  </div>;
}
