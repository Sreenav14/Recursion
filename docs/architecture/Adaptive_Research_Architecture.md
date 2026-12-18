# Recursion · Adaptive research architecture

**Proposed design** · Extends [autonomous experiment preparation](Autonomous_Experiment_Preparation.md). No runtime, technology or permission changes are made by this proposal.

## Decision

Use one persistent graph of research requirements per plan revision. The planner proposes methods and dependencies from the user's objective. Recursion validates them against installed capabilities and project permissions. Workers resolve eligible dependencies concurrently. The same recorded state drives scheduling, recovery, reports and the UI.

Keep the existing four worker roles. Specialists are scoped assignments within those roles. Adding a research method should require a capability contract and evidence that it works, without another service or a branch keyed to a subject, project or model.

## System boundaries

```mermaid
flowchart TD
  U[React workspace] <--> A[FastAPI · scope, approvals, status]
  A <--> P[(PostgreSQL · revisions, grants, jobs, receipts)]
  P --> O[Transactional outbox] --> K[Kafka events]
  K -. Wake eligible consumers .-> W
  P <--> W
  subgraph W[Existing worker pool]
    R[Research · LangGraph planning and coordination]
    D[Knowledge · sources, imports and indexing]
    X[Execution · isolated runs]
    E[Evaluation · independent review and scoring]
  end
  R <--> G[LiteLLM · approved model routes]
  R <--> C[Approved catalog and source readers]
  D <--> S[(OpenSearch · scoped retrieval)]
  D <--> M[(MinIO · immutable versioned artifacts)]
  X --> B[Microsandbox · baseline and candidates]
  B --> M
  E <--> V[(Restricted evaluator artifacts)]
  E --> P
  R --> P
```

PostgreSQL owns the durable work queue. Kafka carries notifications through the existing outbox where enabled. A lost notification cannot strand a job. LangGraph checkpoints resume reasoning within a job. They cannot independently authorize or dispatch work. OpenSearch is rebuildable. MinIO object versions and digests identify exact inputs and outputs. The restricted artifact store is a separate permission boundary in existing storage. Traces contain operation IDs and timings with sensitive content removed.

## From objective to work

1. **Interpret.** Keep the original wording, answers, constraints, requested outputs and success criteria. Distinguish explicit requirements, assumptions and missing facts. Ask only about ambiguities that materially change the answer, access, cost or experiment.
2. **Design.** Propose one or more methods with a verification plan for each claim. Combine literature review, data analysis, repository work, numerical experiments or symbolic checks as needed. Never require a sandbox or dataset just because the user asked for research.
3. **Resolve.** For each requirement, prefer explicit pins, then validated project artifacts, then authorized discovery or generation. Match by schema, task, evidence quality, license, resource limits and required independence. Record rejected alternatives. A named source is a lead until verified.
4. **Prepare.** Resolve independent requirements concurrently. Keep a mutable preparation draft beside the immutable objective. Collect validated pins and commit them together into one successor revision when possible. Reuse existing revision and review APIs. A changed binding requires a fresh start approval.
5. **Execute.** Admit only an independently reviewed package with matching scope, revision, budget and runtime. Generate candidates, validate them and run isolated comparisons. Distinguish proposals, attempts, measured results and independently verified outcomes.
6. **Improve.** Revise from development evidence, preserve the best eligible version, and cap work by approved cost, elapsed time and attempts. An iteration creates a new candidate with parent lineage. Changes to data, metric, baseline, evaluation policy or environment invalidate affected comparisons and require a new package.
7. **Conclude.** Seal the selection before final evaluation. Map claims to citations, proofs or receipts. Publish supported conclusions, failed attempts, limitations, reproducible code and permitted artifacts. A partial report must identify unresolved claims.

## Capability and state contracts

Implement these as typed interfaces over existing records first. Add storage only for facts the system cannot currently persist.

| Contract | Required content | Authority |
|---|---|---|
| Objective revision | Scope, exact text, answers, constraints, parent, digest | Owner and API |
| Method proposal | Claim, method, assumptions, alternatives, success rule, required evidence | Research worker |
| Capability | Version, accepted input types, output type, permission, cost estimate, validator, responsible worker | Installed code and configuration |
| Requirement | Stable ID, dependency IDs, mandatory flag, resolution policy, status, reason, next action | Validated planner output and scheduler |
| Artifact receipt | Scope, origin, rights, observed hash, version, transformation lineage, validation result | Producing worker and validator |
| Evaluation package | Data and split digests, metric direction and threshold, baseline, runtime, selection rule, limits | Independent evaluator |
| Authorization | Actor, scope, operation, revision digest, allowed routes and hosts, spend, expiry, revocation | Owner and API |
| Attempt | Job and input digest, lease generation, parent candidate, execution receipt, score, resource use, stop reason | Execution and evaluation workers |
| Finding | Claim, evidence IDs, author, confidence, contradictions, verification state, superseded versions | Scoped research memory |

The model can request only installed capabilities. Code validates the graph for cycles, missing dependencies, incompatible types and excessive fan-out. Unsupported operations stay visible. A new plan may reuse immutable evidence after validation but cannot inherit an expired or superseded authorization.

## Scheduling and recovery

| State | Meaning | What happens next |
|---|---|---|
| Waiting | Upstream receipt missing | Recheck when the dependency changes |
| Needs decision | Specific ambiguity, permission or cost decision | Show one contextual action |
| Ready | Inputs verified and action permitted | Atomically reserve budget and claim work |
| Running | Active lease and operation identity | Heartbeat, persist milestones, respect cancellation |
| Verified | Independent checks for the step passed | Release dependent work |
| Retryable | Known transient failure | Back off within the approved retry budget |
| Uncertain | External action may have succeeded | Reconcile before any new charge or submission |
| Unsupported or failed | No valid route or exhausted attempts | Explain alternatives and preserve partial results |
| Superseded or cancelled | Work no longer eligible | Stop dispatch and reject stale writes |

Use a uniqueness key over scope, revision, requirement, capability version, input digest and intended attempt. Retrying the same attempt reuses its key. Commit state, receipt references, dependent jobs and outbox events atomically. Recheck grants and lease generation before dispatch and commit. Reconcile uploaded objects after crashes. Keep external calls outside database transactions.

## Scientific and engineering controls

- **Source coverage.** Match evidence to individual claims. Preserve source version, extraction location and retrieval time. Track conflicting findings explicitly. A dataset does not satisfy a literature review, and an abstract does not establish full-text coverage.
- **Data quality.** Profile schema, units, duplicates, missing values, rights and prediction-time availability. Join datasets only with a verified key, cardinality and temporal relationship. Record unmatched rows. Reserve evaluation groups before fitting transformations. Synthetic evidence must be labeled and scientifically justified.
- **Experiment integrity.** Share only approved inputs with guests. Keep scoring labels and final cases under evaluator control. If a public raw table includes labels, prevent candidate tools from retrieving the unsplit table during evaluation. Record any prior exposure and limit claims accordingly.
- **Scheduling.** Prefer inexpensive feasibility checks before large comparisons. Compare candidates under the same split and resource policy. Allow early stopping only under a predeclared rule. Record CPU time, memory, latency and uncertainty where measurable.
- **Debugging.** Separate runtime failures from poor scores. Repair implementation errors using sanitized diagnostics. Never count a failed run as a measured loss. Reject repeated or cosmetic patches. A changed environment requires compatibility review.
- **Memory.** Give specialists the smallest relevant set of versioned findings. Preserve contradictions and provenance. Resolve conflicts through independent evidence or expose uncertainty. Keep private evaluator data outside shared memory.
- **No experiment required.** A literature study can finish with a claim-to-source review. A mathematical task may use a supported verifier. Report unverified reasoning explicitly. A repository task requires an exact snapshot and a relevant regression check before claiming improvement.

## Concrete-strength walkthrough

The existing objective calls for both a scientific review and empirical prediction. Start literature discovery, catalog lookup and CPU environment checks together. Resolve the named catalog record, verify rights and inspect the actual file. If the parser is unavailable, surface that specific gap. Never replace empirical measurements with generated examples to clear a blocker.

For unseen mixtures, group equivalent formulations across curing ages. Preserve age as a predictor. Propose a native-unit error metric, simple and credible learned comparators, and a CPU cost constraint. Freeze the split and evaluation policy. Compare a candidate, revise from development results, then score the chosen solution once on sealed cases. Distinguish an internal holdout from external validation.

The current revision remains immutable. The UI should show which data source is being assessed, which checks can continue, what requires the owner and why. A new bound revision must show its changes before approval.

## Incremental migration

| Order | Existing integration points | Live exit gate |
|---|---|---|
| 1. Observe | [Research intake](../../src/research/persistence/research_intake.py), [setup](../../src/research/orchestration/dataset_setup.py), [UI](../../apps/web/src/screens/research/ResearchScreen.tsx) | Read-only graph explains the reported blockers without starting jobs. A research-only plan has no experiment dependency |
| 2. Resolve | [Discovery](../../src/research/evaluation/dataset_discovery.py), [importer](../../src/research/evaluation/development_inputs.py), [source reader](../../src/research/knowledge/requirement_evidence.py) | Acquire and prepare two unrelated datasets without adding per-dataset configuration. Verify denial and changed-file behavior |
| 3. Bind | [Evaluation packages](../../src/research/persistence/python_evaluation_packages.py), [independent review](../../src/research/persistence/python_plan_review.py) | Fresh scoped project produces one reviewed proposal. Old grants cannot launch a changed revision |
| 4. Run and revise | [Run dispatch](../../src/research/persistence/research_runs.py), [orchestration](../../src/research/orchestration/objective_research.py), [revision](../../src/research/orchestration/object_research_revision.py) | Observe scored parent and child, legitimate stop, failed repair and recovery without duplicate work |
| 5. Generalize | [Shared memory](../../src/research/persistence/research_memory.py), [reports](../../src/research/api/objective_report.py) | Reproduce results from artifacts and pass the cross-method cases below |

Start in read-only comparison mode. Enable one writer per operation and project. Roll back by disabling new admissions while allowing existing reconciliation. Preserve historical signed records. Do not run both schedulers against the same action.

Release evidence must include the original concrete task, an unrelated unseen task, ranking, forecasting, repository optimization, algorithm development, literature synthesis and mathematical investigation. For each retain run IDs, exact inputs, resource usage, verified outputs and unresolved claims. Inject a worker restart, duplicate delivery, cancellation and expired authorization. A passing unit suite alone does not close these gates.

**Open decisions before implementation** · Confirm catalog access and license scope, legacy workbook parsing technology, final holdout storage limits and per-project resource budgets. Keep the four existing worker roles and current technology defaults. No new service is required by this design.
