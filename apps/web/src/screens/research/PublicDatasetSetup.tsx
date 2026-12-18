import { useEffect, useRef } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useSession } from "../../api/session";
import type { ProjectScope } from "../../lib/types";
import { researchPath, type ResearchPlan } from "../../lib/research";
import { navigate } from "../../lib/router";
import { Button } from "../../components/ui/Button";
import { ProblemNotice } from "../../components/ui/Notice";

type Props = { scope: ProjectScope; plan: ResearchPlan };

export function PublicDatasetSetup({ scope, plan, managed }: Props & { managed?: boolean }) {
  return managed ? <ManagedSetup scope={scope} plan={plan} /> : <LegacySetup scope={scope} plan={plan} />;
}

function ManagedSetup({ scope, plan }: Props) {
  const { client } = useSession();
  const submit = useMutation({
    retry: false,
    mutationFn: () => {
      const form = new FormData();
      form.set("name", "Development dataset discovery");
      form.set("plan_id", plan.id);
      form.set("review_plan_sha256", plan.plan_sha256);
      return client.importDevelopmentInputs(scope, form, "discover-" + plan.id);
    },
  });
  const imported = submit.data;
  const progress = useQuery({
    queryKey: ["dataset-setup", scope.workspaceId, scope.projectId, plan.id, submit.submittedAt],
    enabled: Boolean(imported),
    retry: false,
    queryFn: async ({ signal }) => {
      const updated = await client.getResearchPlan(scope, plan.id, signal);
      if (updated.superseded_by_id) return { next: updated.superseded_by_id };
      const status = imported?.status === "queued" ? await client.getDatasetImport(scope, imported.id) : imported;
      return { status: status?.status, paused: Date.now() - submit.submittedAt > 75000 };
    },
    refetchInterval: query => query.state.error || query.state.data?.next || query.state.data?.paused ||
      query.state.data?.status === "failed" ? false : 3000,
  });
  const next = progress.data?.next;
  if (next) return <a className="underline" href={researchPath(scope, next)}>Open the revised plan and check independent review</a>;
  if (progress.data?.status === "failed") return <p role="alert">Dataset preparation failed. Check the import under Benchmarks.</p>;
  if (imported && (progress.error || progress.data?.paused)) return <div className="grid gap-2 text-sm">
    {progress.error && <ProblemNotice error={progress.error} />}
    <p>The request is saved. Check its status without submitting another import.</p>
    <Button className="w-fit" type="button" disabled={progress.isFetching} onClick={() => void progress.refetch()}>
      Check preparation status
    </Button>
  </div>;
  const error = submit.error;
  if (imported && !error && !progress.data?.paused) return <p role="status">
    Preparing the dataset and requesting independent review. You can leave this page. Check saved plans for the revision.
  </p>;
  return <div className="grid gap-2 text-sm">
    {error && <ProblemNotice error={error} />}

    <p>Use a matching source or search an enabled catalog. A compatible dataset will be imported into this project for a new plan revision. Starting it requires separate approval.</p>
    <Button className="w-fit" type="button" disabled={submit.isPending} onClick={() => submit.mutate()}>
      {submit.isPending ? "Requesting setup…" : error ? "Retry dataset setup" : "Prepare dataset and request review"}
    </Button>
  </div>;
}

function LegacySetup({ scope, plan }: Props) {
  const { client } = useSession();
  const started = useRef(false);
  const attaching = useRef(false);
  const submit = useMutation({
    mutationFn: () => {
      const form = new FormData();
      form.set("name", "Development dataset discovery");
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
    id ? "Waiting for the dataset importer…" : "Checking project datasets and available sources…"}
    <p className="text-muted">Training observations and development targets are kept separate. The revised plan requires a new review.</p>
  </div>;
}
