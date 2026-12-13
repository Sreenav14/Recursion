# Recursion experiment readiness and execution plan

Proposed implementation sequence · 12 December 2026

## Goal and live starting point

A user describes the outcome, reviews the proposed experiment and grants a bounded scope. Recursion prepares compatible inputs, runs a reference and candidate, independently measures both, and explains the decision. Preserve the evidence-only path for objectives that require reasoning or literature alone.

Use the [memory retrieval study](http://localhost:5175/w/d85d5a5d-b59c-56aa-8a4d-a3b9f4ba71ee/p/e204fe01-577f-5abb-b65d-f93a32d793f3/research/ec60eb83-475e-5e77-bb78-64e85428657f) as the first acceptance case. Its identifiers belong in validation records only. Production code must work from the authorized project, frozen inputs and reviewed objective.

| Live observation | Implication |
| --- | --- |
| Revision 2 in sjjj has a 1,000-character objective ending mid-word at “Deliver a reusable Python imp” | Recover the original ending from an authorized draft if possible. Confirm missing deliverables before changing the objective. |
| Frozen development version c7a9806a-0913-4479-b9ae-a1d1f943c9e3 contains 36 queries over six simulated histories | Reuse it for development. Establish independent cases before making generalization claims. |
| Review pending, scoring rule and cutoff empty, missing assets, project review profile absent | Design and validate the comparison, then commission its exact evaluator profile. |
| Python capability false, automatic start authorized, zero runs | Check runtime, worker and storage readiness individually. Treat enablement as potentially triggering execution. |
| Updated code has been exercised separately from the serving process | Verify deployed API and worker versions together before accepting the workflow. |

Success requires a trace from saved objective to persisted results through the normal application. A valid negative result counts as a completed experiment. A proposed approach, queued job or successful criteria review alone cannot establish execution.

## Delivery order and parallel ownership

| Order | Owner | Deliverable | Dependency and exit gate |
| --- | --- | --- | --- |
| 0 | Integration | Capture live state and agree on the evaluation contract | Start immediately. Confirm scope and deployment versions. |
| 1A | Planning and scoring | Objective-driven evaluation proposal and decision rules | After 0. Validate a proposal against actual dataset metadata. |
| 1B | Data and baselines | Dataset suitability, isolated evaluation cases, reference implementations | After 0. Build fixtures and reference candidates in parallel with 1A. Freeze after metric agreement. |
| 1C | Runtime and storage | Project-scoped environment readiness checks and provisioning | Read-only checks after 0. Activation requires the authorized scope and launch safeguards. |
| 1D | Frontend | Combined readiness, proposed method, approvals and progress | Start with the agreed response shape. Bind to live responses in 2. |
| 2 | Independent evaluation | Match the exact package, validate the baseline and issue a review decision | Requires 1A–C. Display all failures through 1D. |
| 3 | Orchestration | Durable handoff, agent implementation, isolated runs and score receipts | Requires approved package, current consent and healthy workers. |
| 4 | Integration and reporting | Bounded improvement, recovery, reproducible report and regression runs | Requires a real paired result from 3. |

One integration owner coordinates shared API models, migrations, OpenAPI and frontend client types. Give parallel contributors distinct modules. Merge the contract first, then independent implementations, then enable the workflow on one authorized project. Use the four existing workers and the existing planner through its configured model gateway.

## 0. Establish a safe live starting point

1. Read the latest revision, objective, clarifications, constraints, artifact pins, approval identity, expiry, model route, budget and any jobs. Record only identifiers, statuses and non-sensitive digests. Check for an existing run again before any write.
2. Align objective length handling across editor, API, persistence and provider inputs. Preserve pasted text, show overflow before submission and reject silent truncation. Exercise a paste exceeding 1,000 characters through save and reload.
3. Treat a changed objective, scoring contract, dataset, baseline, environment or spending scope as material. Bind these to a new immutable revision or an explicitly reviewed package under existing rules. Never transfer authority to a changed revision. Show the user a diff before approval.
4. Compare the running API, workers and frontend against the intended revision. Preserve draft sessions during rollout. Apply backward-compatible schema changes before writers emit new values. Verify old plans still deserialize and old receipts remain valid.

**Exit evidence** — A read-only readiness snapshot lists all prerequisites and their evidence. The system can distinguish an incomplete draft, an authorized waiting plan and an actual run.

## 1A. Derive a reviewable evaluation design

Start in `orchestration/objective_plan.py`, `kernel/research_contracts.py`, `persistence/python_evaluation_packages.py` and `evaluation/research_metrics.py` under `src/research/`.

- Preserve explicit user requirements and clarification answers. Use the planner to propose methodology from the objective, task shape, available feature schema and supported evaluator capabilities. Validate every proposed field in application code. Model output conveys intent only.
- Store a versioned design with primary metric, direction, unit, cutoff, aggregation, baseline rationale, secondary measures, constraints, comparison rule, sampling protocol, uncertainty method, resource limits and evidence for each choice. Flag unsupported measures individually.
- Prefer deterministic inference for well-defined task shapes. Ask one focused question only when competing choices would materially change the conclusion. Display any proposed default and why it fits. Avoid forcing objective rewrites to change a scoring option.
- Cross-check prediction shape, candidate count, split identity, measurement availability and budget. Preserve explicit metric choices. Reject contradictions and invalid cutoffs before scheduling. Use one resolver for preview, review, package construction and execution.

### Proposed measurement design for the memory study

These are candidate settings for review. The current ranking evaluator covers retrieval scoring. The remaining measurements require instrumentation and an output contract for the selected context.

| Requested outcome | Proposed measure | Evidence and decision rule |
| --- | --- | --- |
| Retrieval accuracy | Mean Recall@3, higher is better | Each generated query asks for a current fact, constraint and decision. Verify that three-item contract in the evaluator. Compute relevant IDs recovered in the first three divided by relevant IDs, then average across queries. |
| Information retention | Fraction of required current values preserved, broken down by field | Compare emitted context against protected current values. Track missing constraints, stale values and contradictory inclusions separately. A retrieved ID alone cannot establish retention after compression. |
| Context size | Input tokens per query and reduction relative to the reference | Count the exact serialized context using the frozen model tokenizer. Record UTF-8 bytes separately. If a compatible tokenizer is unavailable, report token measurement as unavailable. |
| Execution time | Median and p95 elapsed time per query | Use the same guest image, CPU allowance, warm-up and repetitions. Measure setup separately and alternate reference and candidate order. |
| Memory consumption | Peak resident memory per isolated attempt | Record measurement source, units and process boundary. Report memory-limit failures explicitly. A configured ceiling is not a measurement. |

**Proposed selection rule** — The objective prioritizes context reduction while preserving information. Compare both methods at the same retrieval cutoff. Require no regression in retrieval or critical constraint retention and no added contradictory facts. Among eligible candidates prefer fewer context tokens. Report runtime and memory trade-offs and enforce approved ceilings. Freeze tolerances and tie handling before viewing candidate results. If no candidate qualifies, retain the reference and document the failed conditions.

Aggregate differences by session as well as query because queries share histories. Six synthetic sessions provide development diagnostics. Use fresh, independently prepared sessions for confirmation and report uncertainty. Limit conclusions to the tested distribution.

## 1B. Prepare data and reference methods

Use `evaluation/dataset_discovery.py`, `evaluation/synthetic_retrieval.py`, `evaluation/development_inputs.py`, `orchestration/dataset_setup.py` and `development/python_baseline_setup.py`.

1. Reuse an exact compatible project version first. Check permissions, provenance, license, feature and target schema, split purpose, sample count and integrity. A document mentioning a resource cannot satisfy an artifact requirement.
2. For missing inputs, resolve authorized public sources or explicitly permitted generation. Derive a bounded specification for record structure, scenario dimensions, sample counts, split policy and expected output. Validate generated data before registration. For unsupported formats, explain the missing capability and continue independent work where authorized.
3. For this study, audit repeated events, revisions, contradictions, current constraints and cross-agent sources. Ensure candidate IDs, chronology and metadata do not expose answers. Split by entire session. Generate fresh private confirmation sessions using an evaluator-controlled seed and disjoint records. Prevent a candidate from reconstructing the scoring set from public generation metadata. Keep labels and expected outputs out of execution images, model prompts and experimental indexes.
4. Compare a recency-based selector with an exact lexical or field-matching selector under the same output budget. Include a full-history reference for context cost if feasible. The current structured fields may make a latest-confirmed lookup nearly perfect. Record that ceiling and use harder independent scenarios before claiming improvement. Avoid using the target-generation implementation as a competing algorithm.
5. Select the reference from the user's explicit comparator or compatible reviewed implementations. For new code, validate the workspace, pin dependencies and source hashes, run public smoke cases in isolation and require independent review. Never choose a constant predictor merely because the metric permits one.

**Exit evidence** — A second setup request reuses the same frozen development version. The evaluator verifies split separation and a reproducible reference score. A hidden-label access attempt from the guest fails.

## 1C. Prepare the project runtime

- Inspect `development/primary_runtime.py`, `development/python_storage_startup.py`, the runtime catalog and worker scope discovery. Resolve actual membership and project IDs. Confirm the separate grants for sjjj before commissioning. Previous Testing_1 enrollment applies only there.
- Verify the pinned Microsandbox Python image, architecture, dependency availability, network policy, CPU, memory, wall time and output quotas. Resolve only approved dependencies. Return a concrete requirement when an environment cannot satisfy a dependency.
- Verify scoped MinIO feature reads, candidate artifact writes and separate evaluator reads. Require fresh heartbeats and a successful minimal sandbox attempt through the execution worker. Check teardown, timeouts, cancellation, interrupted execution and denial of cross-project access.
- Compute readiness from separate checks. A missing scoring rule must leave storage, runtime, worker and authorization diagnostics visible. Keep preparation separate from the action that enables an authorized automatic start.

**Exit evidence** — A live scoped probe produces a receipt with image digest, resource usage, artifact hash and successful cleanup. Another project's credentials cannot satisfy the check.

## 1D. Make the next action clear

Update `ResearchWorkspace`, `SetupReadiness`, `RunJourney` and the experiment views. Show the current plan revision, what Recursion can prepare automatically, what needs approval and what is already verified. Provide a single relevant primary action, such as **Review evaluation design**, **Approve and start** or **Open running study**.

Show metric rationale and baseline in plain language. Put raw limits and hashes in details. Distinguish proposals, generated artifacts, actual sandbox attempts and independently scored results using durable IDs. Group repeated proposal titles while preserving specialist and revision history. After an approval conflict, refresh the existing run. Verify the user can reload the page and resume from persisted state.

## 2. Independent review and admission

1. Build a package from the plan digest, frozen feature receipt, protected split digest, scoring implementation, metric settings, baseline workspace, runtime image and resource profile. Pin both intended scope and actual artifact versions.
2. The evaluation worker independently checks provenance, compatibility, scoring direction, reproducibility and isolation. Reject duplicate IDs, missing predictions, invalid scores, label leakage and changed assets. Keep decision records and clear remediation text.
3. Require an exact profile match. Publish all unmet prerequisites together. Re-evaluate affected checks when a resource changes. Preserve a durable wait reason and next permissible action.
4. Before admission, recheck membership, active revision, reviewer decision, budget, runtime, authorization expiry and revocation. The current automatic Python path allows 4–6 calls, up to 24,000 tokens and one follow-up. Check feasibility against those actual limits. If insufficient, surface a revised work estimate and obtain new consent before increasing spending.

**Exit evidence** — A matching package can be approved. Changing one pin, revoking authorization or superseding the revision prevents stale execution. No model or sandbox dispatch occurs during a read-only readiness check.

## 3. Durable execution and recovery

| Existing worker | Responsibility | Durable evidence |
| --- | --- | --- |
| Knowledge | Acquire permitted sources, prepare and register inputs | Version, provenance, validation result and scoped receipt |
| Research | Coordinate LangGraph checkpoints, assign specialists, propose candidates and record disagreement | Plan, hypothesis, workspace digest and decision history |
| Execution | Run approved reference and candidate in isolated environments with equivalent limits | Attempt ID, status, predictions, timing, memory and artifact digests |
| Evaluation | Read protected inputs, score outputs and release permitted aggregates | Review decision, metric version, measurements and limitations |

Persist each transition and outbox event atomically in PostgreSQL. Reuse the existing publisher and Kafka notification flow. Use scoped job leases, fencing and stable operation keys tied to revision, package, candidate and attempt. Resume setup from the durable import receipt after browser closure or service restart, including imports exceeding the current bounded continuation. Reconcile uncertain paid calls and sandbox outcomes before retrying. Apply bounded retries to transient failures and retain permanent failure details.

Run authorized evidence work in parallel with setup only when its scope permits it. Limit specialists to available resources and budget. Rank proposals by coverage, feasibility, distinctness and expected cost. Implement the most informative eligible candidate first. Deduplicate identical artifacts by digest. Require new evidence or a changed implementation for another attempt.

**Exit evidence** — One valid authorization creates one run. Both reference and candidate produce independent execution receipts. Duplicate notifications, two browser tabs and worker restart produce no duplicate charge or launch.

## 4. Improvement, reports and release checks

Use development failures to identify a specific weakness and propose a bounded change. Repeat within the approved call, time, cost and iteration limits. Stop on success, exhausted limits, repeated outcomes, cancellation or an unresolved prerequisite. Freeze the selected candidate before independent confirmation. Keep protected confirmation feedback out of iterative prompts.

Publish the objective, interpretations, constraints, source provenance, baseline, implementation artifacts, measured trade-offs, uncertainty, failure cases, spend and reproducibility instructions. Associate every result with a scored attempt. Mark unsupported outcomes explicitly. Include reasons for retaining the baseline when appropriate.

| Live acceptance case | Required observation |
| --- | --- |
| Memory retrieval in sjjj | New design reviewed, exact dataset attached, paired sandbox attempts, five measures reported with provenance, independent decision and downloadable implementation |
| NOAA regression | Seasonal comparison preserved, actual prior-year reference scored on matching cases, MAE reported in ppm |
| Conceptual agent-memory study | No dataset or sandbox dependency, evidence and reasoning reviewed |
| Unavailable source or runtime | Specific actionable reason, authorized work continues, setup resumes after the dependency becomes ready |
| Restart and duplicate delivery | Interrupt after import, after enqueue and after artifact write. Verify recovery, outbox delivery, unique attempts and consistent UI after reload |
| Scope and consent | Expired permission, changed revision and unauthorized project each block dispatch. Old records remain readable |

Keep M1 service health, authenticated storage, recovery and persistence gates open until demonstrated on local Docker Compose. Keep M2 isolated execution and independent evaluation open until the paired live run and protected-data checks pass. M3 remains partial until investigation, revision and reporting survive a restart. Record evidence in the project logs. Roll back by disabling new admissions for the affected scope, preserving receipts and frozen versions, reconciling in-flight work and restoring a compatible application build.
