import { useEffect, useState } from "react";
import { ArrowRight, BookOpen, ChevronDown, FlaskConical, FolderGit2, History, SlidersHorizontal } from "lucide-react";
import { SavedStudyInputs, StudyInputs } from "./StudyInputs";
import { ResearchIntro } from "./ResearchIntro";
import { useIsMutating, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useArtifacts, useDatasets, useMe, useProject } from "../../api/queries";
import { useSession } from "../../api/session";
import { Button } from "../../components/ui/Button";
import { Field, Textarea } from "../../components/ui/Input";
import { Dialog } from "../../components/ui/Dialog";
import { Notice, ProblemNotice } from "../../components/ui/Notice";
import { Select } from "../../components/ui/Select";
import { SkeletonRows } from "../../components/ui/Skeleton";
import { useIdempotentAction } from "../../lib/idempotency";
import { researchPath, type ObjectiveInterpretationInput, type ObjectiveInterpretation, type ReviewedObjective, type ResearchDomain, type ResearchIntakeInput, type ResearchPlan } from "../../lib/research";
import { navigate } from "../../lib/router";
import type { ProjectScope } from "../../lib/types";
import { ResearchWorkspace } from "./ResearchWorkspace";
import { ResearchPlanList, researchHistoryKey } from "./ResearchHistory";
import { RepositoryAttachment, useRepositoryAttachment } from "./RepositoryAttachment";
import { ObjectivePreview } from "./ObjectivePreview";

export function ResearchScreen({ scope, planId, initialObjective = "" }: {
  scope: ProjectScope; planId?: string; initialObjective?: string;
}) {
  const { client } = useSession();
  const project = useProject(scope);
  const me = useMe();
  const cache = useQueryClient();
  const actions = useIdempotentAction();
  const [objective, setObjective] = useState(initialObjective);
  const [interpretationUnavailable, setInterpretationUnavailable] = useState<string>();
  const [interpretedKey, setInterpretedKey] = useState<string>();
  const [reviewed, setReviewed] = useState<{ key: string; receipt: string; value: ReviewedObjective }>();
  const [domain, setDomain] = useState<ResearchDomain>("auto");
  const [showSettings, setShowSettings] = useState(false);
  const [priorPlan, setPriorPlan] = useState("");
  const [reference, setReference] = useState("");
  const [constraint, setConstraint] = useState("");
  const [benchmarkText, setBenchmarkText] = useState("");
  const [pythonEvaluation, setPythonEvaluation] = useState(false);
  const [documents, setDocuments] = useState<string[]>([]);
  const [inputsPending, setInputsPending] = useState(false);
  const [datasetVersion, setDatasetVersion] = useState("");
  const [referenceBaselineId, setReferenceBaselineId] = useState("");
  const role = me.data?.workspace_roles?.[scope.workspaceId];
  const writeable = project.data?.status === "active" && (role === "owner" || role === "developer");
  const datasets = useDatasets(scope, pythonEvaluation && project.data?.durable === true && !planId);
  const canChooseReference = !planId && pythonEvaluation && role === "owner" && writeable &&
    project.data?.durable === true && !datasets.isError && Boolean(datasetVersion && datasets.data?.items.some(row =>
      row.latest.id === datasetVersion && row.latest.corpus_version_id === null));
  const artifacts = useArtifacts(scope, canChooseReference);
  const referenceOptions = canChooseReference && !artifacts.isError ? (artifacts.data?.items ?? []).filter(row =>
    row.workspace_id === scope.workspaceId && row.project_id === scope.projectId &&
    row.reference_baseline_source_eligible === true) : [];
  const selectedReference = referenceOptions.find(row => row.id === referenceBaselineId);
  const referenceUnavailable = Boolean(referenceBaselineId && !selectedReference);
  const [experimentRequired, setExperimentRequired] = useState(false);
  const [restrictedContractId, setRestrictedContractId] = useState("");
  const [generateWorkspace, setGenerateWorkspace] = useState(false);
  const [benchmarkError, setBenchmarkError] = useState("");
  const [maxStages, setMaxStages] = useState(4);
  const [wallSeconds, setWallSeconds] = useState(0);
  const limits = wallSeconds ? { max_stages: maxStages, max_elapsed_seconds: wallSeconds } : undefined;
  const planKey = (id?: string) => ["research-plan", scope.workspaceId, scope.projectId, id] as const;
  const capabilities = useQuery({
    queryKey: ["research-capabilities", scope.workspaceId, scope.projectId],
    queryFn: ({ signal }) => client.researchCapabilities(scope, signal),
    enabled: project.data?.durable === true,
    refetchInterval: query => planId && query.state.data?.model_readiness?.execution_mode === "live_blocked" ? 5000 : false,
  });
  const attachment = useRepositoryAttachment(scope, capabilities.data?.queued_repository_intake === true);
  const memory = useQuery({
    queryKey: ["research-memory", scope.workspaceId, scope.projectId],
    queryFn: ({ signal }) => client.researchMemory(scope, signal),
    enabled: Boolean(showSettings && !planId && project.data?.durable),
  });
  const { archive, snapshot, pending } = attachment;
  const query = useQuery({
    queryKey: planKey(planId),
    queryFn: ({ signal }) => client.getResearchPlan(scope, planId!, signal),
    enabled: Boolean(planId) && project.data?.durable === true,
  });
  const save = useMutation({
    mutationFn: (input: ResearchIntakeInput) => actions.run(
      `research-plan:${scope.workspaceId}:${scope.projectId}:${JSON.stringify(input)}`,
      key => client.createResearchPlan(scope, input, key),
    ),
    onSuccess: plan => {
      cache.setQueryData(planKey(plan.id), plan);
      void cache.invalidateQueries({ queryKey: researchHistoryKey(scope) });
      navigate(researchPath(scope, plan.id));
    },
  });
  const interpreting = useIsMutating({ mutationKey: ["objective-preview", scope.workspaceId, scope.projectId] }) > 0;
  const busy = pending || save.isPending || interpreting;
  const objectiveLength = Array.from(objective.trim()).length;
  const objectiveTooLong = objectiveLength > 1000;

  const plan = planId ? query.data : undefined;
  const fixtures = capabilities.data?.fixtures ?? [];
  const restrictedContracts = capabilities.data?.registered_restricted_contracts ?? [];
  const restrictedContract = restrictedContracts.find(contract => contract.id === restrictedContractId);
  const restrictedContractUnavailable = Boolean(restrictedContractId && !restrictedContract);
  const pythonAvailable = role === "owner" && !capabilities.isError && capabilities.data?.python_experiment_available === true;
  const pythonDraftAllowed = role === "owner";
  const pythonUnavailable = pythonEvaluation && !pythonDraftAllowed;
  const independentMode = pythonEvaluation || Boolean(restrictedContractId);
  const workspaceDraftAvailable = !independentMode && !archive && !snapshot &&
    (domain === "auto" || domain === "exploratory_research" || domain === "greenfield_engineering" ||
      domain === "architecture_comparison" || domain === "algorithm_experimentation");
  const effectiveDomain = restrictedContractId ? "greenfield_engineering" : domain;
  const references = [...new Set(reference.split(/\r?\n/).map(line => line.trim()).filter(Boolean))];
  const contextRepo = pythonEvaluation || documents.length > 0 || (domain !== "auto" && domain !== "repository");
  const incompatible = !!restrictedContractId && (!!archive || !!snapshot || documents.length > 0 || !!reference.trim())
    || domain === "repository" && contextRepo
    || pythonEvaluation && !!datasetVersion && !canChooseReference;
  const attached = {
    ...(documents.length ? { source_version_ids: documents } : {}),
    ...(pythonEvaluation && datasetVersion ? { dataset_version_id: datasetVersion } : {}),
    ...(selectedReference ? { reference_baseline_artifact_id: selectedReference.id } : {}),
    ...(contextRepo && snapshot ? { repo_context_id: snapshot.id } : {}),
  };
  const invalidReferences = inputsPending || incompatible || Boolean(archive && !snapshot) || references.length > 3 || references.some(line => line.length > 1000);
  const previewInput: ObjectiveInterpretationInput = {
    objective: objective.trim(), constraints: constraint.trim() ? [constraint.trim()] : [],
    requested_method: effectiveDomain,
    draft_code: independentMode || (workspaceDraftAvailable && generateWorkspace),
    require_experiment: experimentRequired || independentMode,
    ...(pythonEvaluation ? { python_evaluation_draft: true } : {}),
    ...(restrictedContractId ? { restricted_contract_id: restrictedContractId } : {}),
    ...attached,
    ...(!contextRepo && snapshot ? { snapshot_id: snapshot.id } : {}),
    ...(references.length ? { supplied_references: references } : {}),
  };
  const previewAvailable = !capabilities.isError && capabilities.data?.objective_preview_available === true;
  // Older APIs omit this capability and still enforce the original 600 characters.
  const answerLimit = capabilities.data && "clarification_answer_max_chars" in capabilities.data
    && typeof capabilities.data.clarification_answer_max_chars === "number"
    ? capabilities.data.clarification_answer_max_chars : undefined;
  const previewKey = JSON.stringify(previewInput);
  useEffect(() => {
    setReviewed(review => review?.key === previewKey ? review : undefined);
    setInterpretationUnavailable(key => key === previewKey ? key : undefined);
    setInterpretedKey(key => key === previewKey ? key : undefined);
  }, [previewKey]);
  const currentReview = reviewed?.key === previewKey ? reviewed : undefined;
  const meteredPreview = capabilities.data?.local_objective_models === true;
  // An optional paid preview should not block saving an unreviewed objective.
  // Once a result exists, the existing review and clarification gates still apply.
  const canSaveBeforeMeteredPreview = meteredPreview && interpretedKey !== previewKey && !currentReview;
  const interpretationNeeded = capabilities.isPending ||
    (previewAvailable && !currentReview && interpretationUnavailable !== previewKey && !canSaveBeforeMeteredPreview) ||
    Boolean(currentReview?.value.interpretation.clarifying_questions.length);
  const choices = [
    pythonEvaluation ? "Independent Python experiment" : restrictedContract ? "Registered experiment" :
      experimentRequired ? "Experiment required" : undefined,
    effectiveDomain !== "auto" && !restrictedContractId ? "Custom method" : undefined,
    (previewInput.snapshot_id || previewInput.repo_context_id) && "Repository attached",
    documents.length > 0 && documents.length + " prepared documents",
    attached.dataset_version_id && "Development dataset",
    previewInput.draft_code && !independentMode && "Code draft",
    references.length > 0 && "References",
    constraint.trim() && "Constraints",
    priorPlan && "Prior research",
    !independentMode && benchmarkText.trim() && "Benchmark",
    wallSeconds > 0 && "Custom limits",
  ].filter(Boolean);
  const effectiveLimits = pythonEvaluation
    ? { max_stages: 4, max_elapsed_seconds: Math.min(wallSeconds || 900, 900) }
    : limits;
  if (project.isPending || me.isPending) return <SkeletonRows rows={3} />;
  if (project.isError || me.isError) return <ProblemNotice error={project.error ?? me.error} />;
  if (!project.data.durable) return <Notice tone="warning">Research requires a durable project.</Notice>;
  if (planId && query.isPending) return <SkeletonRows rows={3} />;
  if (planId && query.isError) return <ProblemNotice error={query.error} />;
  if (plan?.objective_review_pending) {
    return <PendingObjective key={plan.id} scope={scope} plan={plan} writeable={writeable} owner={role === "owner"}
      available={previewAvailable} answerLimit={answerLimit} checking={capabilities.isPending}
      metered={capabilities.data?.local_objective_models === true}
      acceptsTokenCap={capabilities.data?.objective_preview_accepts_token_cap}
      maxOutputTokens={capabilities.data?.objective_preview_max_output_tokens} />;
  }
  if (plan) {
    const fixture = fixtures.find(item => item.id === (plan.fixture ?? "inventory_export_v1"));
    const enabled = plan.state === "plan_ready" ? capabilities.data?.objective_review : plan.fixture_sha256 ? Boolean(fixture)
      : Boolean(plan.snapshot_id && capabilities.data?.repository_review);
    return <ResearchWorkspace key={plan.id} scope={scope} plan={plan} fixtureTitle={fixture?.title}
      archived={project.data.status === "archived"} canControl={writeable}
      canApprove={Boolean(writeable && enabled)} backgroundIntake={capabilities.data?.queued_repository_intake === true}
      modelReadiness={capabilities.data?.model_readiness?.summary} objectiveWorkerReady={capabilities.data?.objective_worker_ready}
      objectiveModelReady={capabilities.data?.objective_model_worker_ready}
      localInvestigationAggregateCapsOptional={!capabilities.isError && capabilities.data?.local_investigation_aggregate_caps_optional === true}
      localPythonAggregateCallCapOptional={!capabilities.isError && capabilities.data?.local_python_aggregate_call_cap_optional === true}
      localPythonAggregateTokenCapOptional={!capabilities.isError && capabilities.data?.local_python_aggregate_token_cap_optional === true}
      publicReferencesEnabled={capabilities.data?.objective_public_references_enabled}
      pythonPublicReferenceConsentAvailable={capabilities.isError ? undefined : capabilities.data?.python_public_reference_consent_available}
      referenceStorageEnabled={capabilities.data?.reference_storage_enabled}
      localObjectiveModels={capabilities.data?.local_objective_models} pythonExperimentAvailable={pythonAvailable}
      automaticPythonModelAvailable={capabilities.data?.automatic_python_model_available}
      automaticPythonMeteredModelAvailable={capabilities.data?.automatic_python_metered_model_available}
      restrictedExperimentAvailable={restrictedContracts.length > 0}
      modelRequiresBudget={capabilities.data?.metered_objective_enabled} canAuthorizeBudget={role === "owner"} />;
  }

  return (
    <div className="research-setup mx-auto grid w-full min-w-0 max-w-4xl gap-5">
      <ResearchIntro title="Prepare your research" stage={!objective.trim() ? 0 : currentReview && !interpretationNeeded ? 2 : 1} />
      <section className="surface-card research-hero grid gap-4 p-5 sm:p-7">
        {!writeable ? (
          <Notice tone="warning">You need an active project and write access to prepare a research plan.</Notice>
        ) : (
          <form className="grid gap-4" onSubmit={event => {
            event.preventDefault();
            if (!objective.trim() || objectiveTooLong || busy || invalidReferences || interpretationNeeded || restrictedContractUnavailable || pythonUnavailable || referenceUnavailable ||
                (!independentMode && (domain === "auto" || domain === "repository") && archive && !snapshot)) return;
            let benchmark: unknown;
            if (!independentMode && benchmarkText.trim()) {
              try { benchmark = JSON.parse(benchmarkText); }
              catch {
                setBenchmarkError("Enter a JSON object with a baseline and labeled development cases.");
                return;
              }
              if (benchmark === null || typeof benchmark !== "object" || Array.isArray(benchmark)) {
                setBenchmarkError("The decision benchmark must be a JSON object.");
                return;
              }
            }
            if (generateWorkspace && workspaceDraftAvailable && benchmark) {
              setBenchmarkError("Choose either experimental code generation or a decision benchmark.");
              return;
            }
            setBenchmarkError("");
            save.mutate({ objective: objective.trim(), domain: effectiveDomain,
              ...(currentReview ? { objective_understanding: currentReview.value, interpretation_receipt: currentReview.receipt } : {}),
              snapshot_id: previewInput.snapshot_id ?? null,
              external_references: references.length ? references : undefined,
              constraints: constraint.trim() ? [constraint.trim()] : undefined,
              decision_benchmark: benchmark,
              restricted_contract_id: restrictedContract?.id,
              python_evaluation_draft: pythonEvaluation || undefined,
              ...attached,
              experiment_required: (experimentRequired || independentMode) || undefined,
              require_objective_completeness: pythonEvaluation || undefined,
              generate_workspace: independentMode || (workspaceDraftAvailable && generateWorkspace) ? true : undefined,
              prior_plan_id: priorPlan || undefined, work_limits: effectiveLimits && effectiveDomain === "rag_retrieval"
                ? { ...effectiveLimits, max_stages: Math.min(effectiveLimits.max_stages, 3) } : effectiveLimits });
          }}>
            <div className="objective-editor">
            <Field label="Research objective" htmlFor="research-objective"
              error={objectiveTooLong ? "Shorten the objective to 1,000 characters to continue. Your full text is still here." : undefined}>
              <Textarea id="research-objective" placeholder="What do you want to investigate or build? Include how you’ll measure success." rows={4}
                required value={objective} disabled={busy} onChange={event => setObjective(event.target.value)} />
            </Field>
            <span className="tnum text-xs text-muted">{objectiveLength} / 1,000</span>
            </div>
            <ObjectivePreview key={previewKey} scope={scope} input={previewInput} disabled={busy || invalidReferences || objectiveTooLong}
              onUnavailable={setInterpretationUnavailable}
              available={previewAvailable} answerLimit={answerLimit} checking={capabilities.isPending}
              metered={meteredPreview}
              maxOutputTokens={capabilities.data?.objective_preview_max_output_tokens}
              acceptsTokenCap={capabilities.data?.objective_preview_accepts_token_cap}
              onReviewed={(key, value: ObjectiveInterpretation, clarification_answers) => {
                const { receipt, ...interpretation } = value;
                setInterpretedKey(key);
                if (receipt) setReviewed({ key, receipt, value: { interpretation, clarification_answers } });
              }} />
            <div className="research-choices">
              <span className="research-eyebrow">{choices.length ? "Your choices" : "Automatic planning"}</span>
              <p>{choices.length ? choices.join(" · ") : "Describe the outcome you want. Recursion will suggest a method and identify the resources it needs."}</p>
            </div>
            <div className="research-customize">
            <details className="research-options">
              <summary><SlidersHorizontal aria-hidden size={17} />Method and experiment settings (optional)<ChevronDown aria-hidden size={16} /></summary>
              <div className="mt-3 grid gap-4">
                {!independentMode && <label className="flex items-start gap-2 text-sm">
                  <input type="checkbox" checked={experimentRequired} disabled={busy}
                    onChange={event => setExperimentRequired(event.target.checked)} />
                  This objective requires a sandbox experiment and independent evaluation
                </label>}
                {experimentRequired && !independentMode && <p className="text-sm text-muted">
                  Select an available evaluation workflow below. Without one, the plan will identify the blocker and cannot be approved as investigation only.
                </p>}
                {workspaceDraftAvailable && <label className="flex items-start gap-2 text-sm">
                  <input type="checkbox" checked={generateWorkspace} disabled={busy}
                    onChange={event => setGenerateWorkspace(event.target.checked)} />
                  Generate an experimental workspace for code review.
                </label>}
                <Field label="Research method" htmlFor="research-method">
                  <Select id="research-method" value={effectiveDomain} disabled={busy || Boolean(restrictedContractId)}
                    onChange={event => setDomain(event.target.value as ResearchDomain)}>
                    <option value="auto">No preset method</option>
                    <option value="exploratory_research">Explore a research question</option>
                    <option value="greenfield_engineering">Design a new solution</option>
                    <option value="architecture_comparison">Compare technologies or architectures</option>
                    <option value="algorithm_experimentation">Compare algorithms</option>
                    <option value="repository">Improve software in a repository</option>
                    <option value="rag_retrieval">Improve search and retrieval</option>
                    <option value="controlled_computation">Controlled computation</option>
                  </Select>
                </Field>
                {(pythonDraftAllowed || pythonEvaluation) && (
                  <div className="grid gap-1 text-sm">
                    <label className="flex items-start gap-2">
                      <input type="checkbox" checked={pythonEvaluation} disabled={busy}
                        onChange={event => {
                          setPythonEvaluation(event.target.checked);
                          if (!event.target.checked) setReferenceBaselineId("");
                          if (event.target.checked) setRestrictedContractId("");
                          setBenchmarkError("");
                        }} />
                      Request an independently evaluated Python experiment
                    </label>
                    {pythonEvaluation && datasets.isPending && <p role="status">Loading prepared development datasets.</p>}
                    {pythonEvaluation && datasets.isError && <div className="grid gap-2">
                      <ProblemNotice error={datasets.error} />
                      <Button className="w-fit" onClick={() => void datasets.refetch()} disabled={datasets.isFetching}>Retry dataset list</Button>
                    </div>}
                    {pythonEvaluation && datasets.data?.items.some(row => row.latest.corpus_version_id === null) &&
                      <Field label="Prepared development dataset (optional)" htmlFor="research-development-dataset">
                        <Select id="research-development-dataset" value={datasetVersion} disabled={busy}
                          onChange={event => {
                            setDatasetVersion(event.target.value);
                            setReferenceBaselineId("");
                          }}>
                          <option value="">No dataset selected</option>
                          {datasets.data.items.filter(row => row.latest.corpus_version_id === null).map(row =>
                            <option key={row.latest.id} value={row.latest.id}>{row.name}</option>)}
                        </Select>
                      </Field>}
                    {pythonEvaluation && (referenceOptions.length > 0 || referenceBaselineId) && (
                      <Field label="Use an existing reference workspace (optional)" htmlFor="research-reference-workspace"
                        hint="Leave blank to let Recursion look for a reference. A selected source still needs independent validation."
                        error={referenceUnavailable ? "This reference workspace is no longer available. Choose another or clear the selection." : undefined}>
                        <Select id="research-reference-workspace" value={referenceBaselineId} disabled={busy}
                          onChange={event => setReferenceBaselineId(event.target.value)}>
                          <option value="">Let Recursion resolve the reference</option>
                          {referenceUnavailable && <option value={referenceBaselineId}>Unavailable reference workspace</option>}
                          {referenceOptions.map(row => <option key={row.id} value={row.id}>
                            {row.name} · {row.content_sha256.slice(0, 12)}
                          </option>)}
                        </Select>
                      </Field>
                    )}
                    {pythonUnavailable
                      ? <p role="alert" className="text-sm text-failure">Only a workspace owner can prepare this request.</p>
                      : !pythonAvailable
                      ? <p className="text-muted">Review the proposed scope before starting. Recursion checks the evaluation requirements automatically before running code.</p>
                      : <p className="text-muted">Recursion will propose a Python workspace and evaluation requirements. Experiments wait for a separate, trusted evaluation approval before sandbox execution.</p>}
                  </div>
                )}
                {!pythonEvaluation && (restrictedContracts.length > 0 || restrictedContractId) && (
                  <Field label="Independent development evaluation" htmlFor="research-restricted-contract"
                    hint="Optional. Choose a registered contract to generate a sandbox-compatible workspace. Cases and answers stay with the independent evaluator."
                    error={restrictedContractUnavailable ? "This contract is no longer available. Choose an available contract or clear the selection." : undefined}>
                    <Select id="research-restricted-contract" value={restrictedContractId} disabled={busy}
                      onChange={event => {
                        const id = event.target.value;
                        setRestrictedContractId(id);
                        setBenchmarkError("");

                      }}>
                      <option value="">No registered evaluation</option>
                      {restrictedContractUnavailable && <option value={restrictedContractId}>Unavailable contract</option>}
                      {restrictedContracts.map(contract => <option key={contract.id} value={contract.id}>{contract.title}</option>)}
                    </Select>
                  </Field>
                )}
                {restrictedContract && <p className="text-sm text-muted">
                  Metric: {restrictedContract.metric}. Approved inputs: {restrictedContract.feature_names.join(", ")}.
                  Execution still requires approval of the proposed plan.
                </p>}
              </div>
            </details>
            {incompatible && <Notice tone="warning">Check your inputs. Use automatic method for combined repository and document research, remove attachments for a registered contract, or choose an available dataset.</Notice>}
            {inputsPending && <p role="status">Finish preparing or deselect the project inputs before interpreting.</p>}
            <StudyInputs scope={scope} python={pythonEvaluation} disabled={busy} onDocuments={setDocuments}
              onPending={setInputsPending} onDataset={async id => {
                const next = await datasets.refetch();
                if (!next.data?.items.some(item => item.latest.id === id)) throw new Error("Refresh the dataset list to select the prepared version.");
                setDatasetVersion(id);
                setReferenceBaselineId("");
              }} />
            <details className="research-options">
              <summary><FolderGit2 aria-hidden size={17} />Attach an existing repository (optional)<ChevronDown aria-hidden size={16} /></summary>
              <RepositoryAttachment attachment={attachment} id="research-source" disabled={busy} />
              {contextRepo && <p className="text-sm">Combined studies share file counts and up to 12 paths as context with the planner. For source analysis, choose repository research without an experiment or documents.</p>}
            </details>
            <details className="research-options" onToggle={event => setShowSettings(event.currentTarget.open)}>
              <summary><BookOpen aria-hidden size={17} />References, constraints and work limits<ChevronDown aria-hidden size={16} /></summary>
              <div className="mt-3 grid gap-3">
                {<Field label="Reference or URL" htmlFor="research-reference"
                  error={references.length > 3 || references.some(line => line.length > 1000) ? "Enter up to three references, each at most 1,000 characters." : undefined}
                  hint="One reference per line, up to three. Reading public HTTPS pages requires permission at approval.">
                  <Textarea id="research-reference" rows={3} maxLength={3002} value={reference}
                    disabled={busy} onChange={event => setReference(event.target.value)} />
                </Field>}
                <Field label="Research constraints" htmlFor="research-constraints" hint="Include behaviors to preserve or measurable limits.">
                  <Textarea id="research-constraints" rows={2} maxLength={1000} value={constraint}
                    disabled={busy} onChange={event => setConstraint(event.target.value)} />
                </Field>
                {!independentMode && <Field label="Optional decision benchmark (JSON)" htmlFor="research-decision-benchmark" error={benchmarkError || undefined}
                  hint="Provide a baseline and 4–200 labeled development examples. Add separate validation and holdout cohorts to confirm a finalist.">
                  <Textarea id="research-decision-benchmark" rows={3} maxLength={60_000} value={benchmarkText}
                    disabled={busy} onChange={event => setBenchmarkText(event.target.value)} />
                </Field>}
                <Field label="Prior research" htmlFor="prior-research"
                  hint="Add the outcome and receipt reference from a completed run in this project.">
                  <Select id="prior-research" value={priorPlan} disabled={busy || memory.isPending || memory.isError}
                    onChange={event => setPriorPlan(event.target.value)}>
                    <option value="">No prior research</option>
                    {memory.data?.map(item => <option key={item.plan_id} value={item.plan_id}>{item.objective}</option>)}
                  </Select>
                </Field>
                {showSettings && memory.isPending && <p role="status" className="text-sm text-muted">Loading prior research…</p>}
                {memory.error && <ProblemNotice error={memory.error} />}
                <Field label="Research time limit" htmlFor="work-time"
                  hint="Time includes queueing and pauses. It starts when you approve the plan or queue linked retrieval research.">
                  <Select id="work-time" value={pythonEvaluation ? effectiveLimits?.max_elapsed_seconds : wallSeconds} disabled={busy} onChange={event => setWallSeconds(Number(event.target.value))}>
                    {!pythonEvaluation && <option value={0}>Use existing worker limits</option>}
                    <option value={300}>5 minutes</option><option value={900}>15 minutes</option>
                    {!pythonEvaluation && <><option value={1800}>30 minutes</option><option value={3600}>60 minutes</option></>}
                  </Select>
                </Field>
                {effectiveLimits && <Field label={effectiveDomain === "rag_retrieval" ? "Maximum retrieval research rounds" : "Maximum work stages"} htmlFor="work-stages">
                  <Select id="work-stages" value={effectiveDomain === "rag_retrieval" ? Math.min(maxStages, 3) : effectiveLimits.max_stages}
                    disabled={busy || pythonEvaluation} onChange={event => setMaxStages(Number(event.target.value))}>
                    {!pythonEvaluation && <option value={2}>{effectiveDomain === "rag_retrieval" ? "2 rounds" : "2 · initial investigation and experiment"}</option>}
                    {!pythonEvaluation && <option value={3}>{effectiveDomain === "rag_retrieval" ? "3 rounds" : "3 · allow a follow-up"}</option>}
                    {effectiveDomain !== "rag_retrieval" && <option value={4}>{pythonEvaluation ? "4 (includes evaluation and follow-up)" : "4 · allow follow-up and independent confirmation"}</option>}
                  </Select>
                </Field>}
              </div>
            </details>
            </div>
            <div className="research-submit" hidden={!objective.trim() && previewAvailable}>
            <div className="grid gap-1">
            {!interpretationNeeded && currentReview && <p className="text-sm text-muted">
              Save this direction for review. You’ll approve access and spending separately.
            </p>}
            {interpretationNeeded && <p role="status" className="text-sm text-muted">
              {interpreting ? "Plan review unlocks after the planner replies and any questions are answered."
                : capabilities.isPending ? "Checking planner access…"
                : currentReview ? "Answer the questions above, then select Update interpretation."
                : inputsPending ? "Prepare or deselect the chosen inputs before interpretation."
                : archive && !snapshot ? "Finish attaching the repository or remove it."
                : incompatible ? "Resolve the conflicting inputs in the setup above."
                : invalidReferences ? "Fix the references above before interpreting your objective."
                : "Select Interpret objective above to unlock plan review."}
            </p>}
            {objective.trim() && !capabilities.isPending && previewAvailable && <button type="button"
              className="w-fit text-sm font-medium underline underline-offset-4" onClick={() => {
                const target = document.getElementById("objective-questions") ?? document.getElementById("objective-preview");
                target?.focus({ preventScroll: true });
                target?.scrollIntoView?.({ block: "start" });
              }}>{interpreting ? "View preview progress" : currentReview && interpretationNeeded ? "Go to questions"
                : currentReview ? "View interpretation" : interpretationUnavailable === previewKey ? "View preview error" : "Go to interpretation"}</button>}
            </div>
            <div><Button id="save-research-objective" type="submit" variant={interpretationNeeded ? "default" : "primary"} disabled={!objective.trim() || objectiveTooLong || busy || invalidReferences || interpretationNeeded || restrictedContractUnavailable || pythonUnavailable || referenceUnavailable ||
              Boolean(!independentMode && (domain === "repository" || domain === "auto") && archive && !snapshot)}>
              {save.isPending ? "Saving…" : interpretationNeeded || currentReview ? "Review research plan" : "Save objective as pending"}
              <ArrowRight size={16} aria-hidden />
            </Button></div>
            </div>
            {save.error && <ProblemNotice error={save.error} />}
            {!independentMode && fixtures.length > 0 && <details className="research-options">
              <summary><FlaskConical aria-hidden size={17} />Try a registered experiment<ChevronDown aria-hidden size={16} /></summary>
              <div className="mt-2 flex flex-wrap gap-2">{fixtures.map(fixture =>
                <Button key={fixture.id} disabled={busy} onClick={() => save.mutate({
                  objective: fixture.objective, domain: fixture.domain ?? "repository", snapshot_id: null, fixture: fixture.id,
                  prior_plan_id: priorPlan || undefined, work_limits: limits,
                })}>Review {fixture.title.toLowerCase()} experiment</Button>)}</div>
            </details>}
          </form>
        )}
      </section>
      {!planId && (
        <section aria-labelledby="research-history" className="surface-card grid min-w-0 gap-3 p-5 sm:px-7">
          <h2 id="research-history" className="flex items-center gap-2 text-base font-semibold"><History size={18} aria-hidden className="text-brand" />Research plans</h2>
          <ResearchPlanList scope={scope} />
        </section>
      )}
    </div>
  );
}

function PendingObjective({ scope, plan, available, checking, metered, maxOutputTokens, acceptsTokenCap, answerLimit, writeable, owner }: {
  scope: ProjectScope; plan: ResearchPlan; available: boolean; checking: boolean; metered: boolean;
  answerLimit?: number;
  maxOutputTokens?: number | null; acceptsTokenCap?: boolean; writeable: boolean; owner: boolean;
}) {
  const { client } = useSession();
  const cache = useQueryClient();
  const actions = useIdempotentAction();
  const [objective, setObjective] = useState(plan.objective);
  const [confirmClearPython, setConfirmClearPython] = useState(false);
  const [previewReset, setPreviewReset] = useState(0);
  const [review, setReview] = useState<{ key: string; receipt: string; value: ReviewedObjective }>();
  const input: ObjectiveInterpretationInput = {
    objective: objective.trim(),
    constraints: plan.constraints ?? [],
    requested_method: plan.requested_domain ?? plan.domain,
    draft_code: plan.generate_workspace === true,
    require_experiment: plan.experiment_required === true,
    ...(plan.python_evaluation_draft ? { python_evaluation_draft: true } : {}),
    ...(plan.restricted_contract ? { restricted_contract_id: plan.restricted_contract.id } : {}),
    ...(plan.source_version_ids?.length ? {source_version_ids: plan.source_version_ids} : {}),
    ...(plan.repo_context_id ? {repo_context_id: plan.repo_context_id} : {}),
    ...(plan.development_dataset ? {dataset_version_id: plan.development_dataset.version_id} : {}),
    ...(plan.python_reference_baseline ? {reference_baseline_artifact_id: plan.python_reference_baseline.artifact_id} : {}),
    ...(plan.snapshot_id ? { snapshot_id: plan.snapshot_id } : {}),
    supplied_references: plan.external_references?.slice(0, 4) ?? [],
  };
  const inputKey = JSON.stringify(input);
  const current = review?.key === inputKey ? review : undefined;
  const save = useMutation({
    mutationFn: (clearPython: boolean | string[]) => actions.run(
      `review-objective:${scope.workspaceId}:${scope.projectId}:${plan.id}:${inputKey}:${Array.isArray(clearPython) ? `documents:${clearPython.join(",")}` : clearPython ? "clear-python" : current?.receipt ?? ""}`,
      key => client.reviseResearchPlan(scope, plan, input.objective, key, undefined, false, Array.isArray(clearPython) ? { source_version_ids: clearPython } : clearPython ? { clear_python_evaluation: true } : current && {
        objective_understanding: current.value, interpretation_receipt: current.receipt,
      }),
    ),
    onSuccess: revised => {
      cache.setQueryData(["research-plan", scope.workspaceId, scope.projectId, revised.id], revised);
      void cache.invalidateQueries({ queryKey: ["research-plan", scope.workspaceId, scope.projectId, plan.id] });
      void cache.invalidateQueries({ queryKey: researchHistoryKey(scope) });
      navigate(researchPath(scope, revised.id));
    },
  });
  const interpreting = useIsMutating({ mutationKey: ["objective-preview", scope.workspaceId, scope.projectId] }) > 0;
  const editable = writeable && !plan.superseded_by_id;
  const canClearPython = editable && owner && plan.objective_review_pending === true &&
    plan.python_evaluation_draft === true && plan.inferred_python_draft !== true;
  const objectiveTooLong = Array.from(input.objective).length > 1000;
  return <div className="research-setup mx-auto grid w-full min-w-0 max-w-4xl gap-5">
    <ResearchIntro title={plan.superseded_by_id ? "Superseded objective draft" : "Objective interpretation pending"}
      stage={plan.superseded_by_id ? undefined : current && !current.value.interpretation.clarifying_questions.length ? 2 : 1} />
    <section className="surface-card research-hero grid gap-4 p-5 sm:p-7">
    <p>{plan.objective}</p>
    <SavedStudyInputs plan={plan} />
    {plan.constraints?.length ? <ul className="list-disc pl-5">{plan.constraints.map(value => <li key={value}>{value}</li>)}</ul> : null}
    {plan.superseded_by_id ? <Notice tone="info">
      A newer revision replaced this draft. Its objective and saved inputs stay available here as history.{" "}
      <a className="font-semibold underline underline-offset-4" href={researchPath(scope, plan.superseded_by_id)}>Open revised plan</a>
    </Notice> : !editable ? <Notice tone="info">An editor with access to the active project can interpret this draft.</Notice> : <>
        {(plan.source_version_ids ?? []).map((id, index, versions) => <Button key={id} type="button" className="w-fit"
          disabled={!input.objective || objectiveTooLong || save.isPending || interpreting}
          onClick={() => save.mutate(versions.filter(version => version !== id))}>
          Remove document {index + 1} and save draft
        </Button>)}
        <Field label="Research objective" htmlFor="pending-research-objective"
          error={objectiveTooLong ? "Shorten the objective to 1,000 characters to continue. Your full text is still here." : undefined}>
          <Textarea id="pending-research-objective" value={objective} rows={4} disabled={save.isPending || interpreting}
            onChange={event => { setObjective(event.target.value); setReview(undefined); }} />
        </Field>
        <ObjectivePreview key={inputKey + ":" + previewReset} scope={scope} input={input} available={available} answerLimit={answerLimit} checking={checking}
          acceptsTokenCap={acceptsTokenCap}
          metered={metered} maxOutputTokens={maxOutputTokens} disabled={save.isPending || objectiveTooLong} onReviewed={(key, result, clarification_answers) => {
            const { receipt, ...interpretation } = result;
            if (receipt) setReview({ key, receipt, value: { interpretation, clarification_answers } });
          }} />
        <Button type="button" className="w-fit" variant="primary"
          disabled={!input.objective || objectiveTooLong || save.isPending || interpreting || (current
            ? Boolean(current.value.interpretation.clarifying_questions.length) : input.objective === plan.objective)}
          onClick={() => save.mutate(false)}>
          {current ? "Save interpretation" : "Save pending revision"}
        </Button>
        {canClearPython && <>
          <Button type="button" className="w-fit" disabled={!input.objective || objectiveTooLong || save.isPending || interpreting}
            onClick={() => setConfirmClearPython(true)}>Remove Python experiment scope</Button>
          <Dialog open={confirmClearPython} title="Remove Python experiment scope?" onClose={() => setConfirmClearPython(false)}
            footer={<><Button onClick={() => setConfirmClearPython(false)}>Cancel</Button>
              <Button variant="primary" disabled={!input.objective || objectiveTooLong || save.isPending || interpreting}
                onClick={() => {
                  setConfirmClearPython(false);
                  setReview(undefined);
                  setPreviewReset(count => count + 1);
                  save.mutate(true);
                }}>Save as investigation only</Button></>}>
            <p>This saves a new pending draft without its Python experiment settings, selected dataset or baseline. Your objective, constraints and other attachments stay in the draft. This does not start research.</p>
          </Dialog>
        </>}
        {save.error && <ProblemNotice error={save.error} />}
      </>}
  </section></div>;
}
