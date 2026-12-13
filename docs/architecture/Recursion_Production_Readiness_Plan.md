# Recursion | Production readiness plan

**Decision draft · 12 December 2026 · application and local operating environment · deployment excluded**

Repository snapshot `b7929df` on top of audit baseline `ca1b539`. The 30 identifiers below follow the supplied *Recursion — Codebase audit and remediation plan*. This document specifies future work. A design, a passing fixture or a recorded past run does not close a release gate.

## 1. Decision and first deliverables

**Make the requested result the unit of completion.** First prove that a simple question returns a useful answer without running an experiment. In parallel, prove that a real experiment can progress from a saved objective through independent scoring without someone repairing the database. Route both through one versioned plan, one permissions model and one report. Preserve negative and inconclusive results.

The fastest credible route is to make two small workflows work all the way through the normal UI before broadening capabilities. The alternative of increasing token limits first would fund more rounds of the current loop. Building a special workflow per example would hide the same failure on the next project. A full infrastructure rewrite would discard the existing ledger, workers, scoped storage and evaluator before their failure modes are understood.

| First visible change | What the user should see | Proof required |
|---|---|---|
| Ask for a short comparison | One recommendation, reasons, trade-offs and uncertainties | No retrieval, sandbox activity or citation-only retries when excluded |
| Reopen a long interpretation | Same draft and operation, exact pending or terminal state | Browser refresh and API restart with one billed operation at most |
| Open a blocked experiment | Every unmet prerequisite, who can resolve it and what can continue | Correct dataset remains attached and no repeat upload prompt |
| Approve an eligible experiment | Baseline and implementation attempts, then an independent result | Linked immutable input, execution and scoring receipts |
| Ask for unsupported work | Supported subset and a precise missing capability | No fabricated result, silent substitution or indefinite retry |

**Read in order** — §§2–4 for scope and contracts, §5 for delivery sequencing, §§6–15 for executable phases, §§16–19 for acceptance, traceability and handoff, §20 for research sources.

### Scope boundary

Production readiness here means a release candidate on the supported local Compose stack, using authenticated, multi-project workflows with reproducible installation, observable operation, bounded spending, recovery, isolation, credible evaluation and accessible UX. Exclude public hosting, cloud infrastructure, DNS, production ingress, autoscaling, cutover and deployment automation. External provider availability, approval for new sources and physical runtime capacity are dependencies to surface. General intelligence, training any arbitrary model, real-world vehicle validation and beating proprietary systems are not defensible release guarantees.

Keep the current technology choices and default roles. Use the existing React/TypeScript app, FastAPI control plane, four shared worker roles, PostgreSQL business state, existing LangGraph checkpoint storage, transactional outbox and Kafka routing, versioned MinIO artifacts, scoped OpenSearch projections, current model gateway and isolated execution route. Keep tracing subject to current consent and redaction. The older V1 documents describe a narrower retrieval release and deferred some technologies now present. Preserve their isolation and milestone requirements. Record the differences in an architecture decision before implementation. Obtain confirmation before adding a technology or changing its status or default role.

Local references — [V1 plan](Research_V1_Implementation_Plan.md), [feature contract](Research_V1_Feature_and_Codebase_Specification.md), [data architecture](../database/Research_V1_Complete_Data_Architecture.md), [experiment readiness](Research_Experiment_Readiness_Plan.md), [planning](../../planning.md), [observations](../../research.md), [validation](../../progress.md). Use the narrower experiment document for its detailed measurement protocol. The sequence here includes the rest of the product.

## 2. Evidence and root causes

| Evidence at the reviewed snapshot | Diagnosis | Decision |
|---|---|---|
| The notebook versus event-log study produced 12 proposals with four distinct titles, seven model steps and no sandbox attempts. The user excluded external sources and code. | Skipping execution was correct. The specialist prompt, gap detector and output shape favor hypotheses even for a recommendation. | Test the deliverable itself. No follow-up merely because a source-free answer lacks quotations. |
| A separate retrieval study has 36 development queries over six simulated histories. Its recorded revision ends mid-word at 1,000 characters, has an unresolved scoring rule, absent review profile and disabled Python capability. | Generating data removed one blocker. A dataset cannot establish the intended target, baseline, environment or independent verification. | Recover intent, list all prerequisites together and independently review the exact package. Do not assume the missing ending. |
| Earlier live API inspection lacked fields already present in source. The importer was exercised via a separate process. | A successful code path can coexist with a stale serving process. | Record UI, API, worker, schema and capability versions on every acceptance run. Recheck on day one. |
| Existing run admission compares approved settings and returns MODEL_EXECUTION_CHANGED on mismatched retries. | A new request can accidentally reuse an old run identity. Mutating approval would compromise reproducibility. | Reopen identical runs, show a difference summary for changed settings and offer a new revision. |
| The audit predates `ffa336f`. A synthetic retrieval adapter now exists. | R20 has moved forward. Source-specific adapters still do not solve general suitability or independent sampling. | Keep adapters behind typed capability discovery. Test an unfamiliar objective with the same interface. |
| Uncapped interpretation maps to zero output allowance during admission. The CI workflow uses default checkout depth while a test reads a historic commit. | Accounting exposure and a reproducibility defect have separate fixes. | Verify actual usage before inferring loss. Re-run remote CI before marking the reported failure resolved. |

**Evidence limits.** These are code observations and prior local records. The supplied audit reports a remote CI failure. No fresh remote CI run, production load measurement, live provider dispatch or sandbox score was made for this plan. Kafka scalability, general semantic quality and recovery success remain hypotheses to measure. Revalidate prior observations without activating pending approvals.

### Where to inspect first

- [Study orchestration](../../src/research/orchestration/objective_research.py) around lines 781, 875, 970 and 1184–1216. Inspect retrieval, specialist instructions, gap detection and returned evidence together.
- [Admission](../../src/research/persistence/research_runs.py) around line 370, [report projection](../../src/research/api/objective_report.py) and [workspace](../../apps/web/src/screens/research/ResearchWorkspace.tsx). Follow the same run from request to displayed outcome.
- [Planner](../../src/research/orchestration/objective_plan.py) around line 124 and [gateway](../../src/research/intelligence/gateway.py) around lines 364 and 556. Compare request cap, reservation, transport and settlement.
- [Import continuation](../../src/research/orchestration/dataset_setup.py) and [reference continuation](../../src/research/api/reference_library.py). The durable import and its in-process follow-through have different lifetimes.
- [Discovery](../../src/research/evaluation/dataset_discovery.py), [ranking sample](../../src/research/evaluation/movie_ranking.py), [metrics](../../src/research/evaluation/research_metrics.py), [baseline](../../src/research/development/python_baseline_setup.py) and [review package](../../src/research/persistence/python_evaluation_packages.py). The ability to compute a metric does not imply a compatible baseline or runtime.
- [Local profile](../../src/research/development/primary_profile.py), [runtime](../../src/research/development/primary_runtime.py), [worker scopes](../../src/research/persistence/research_worker_scopes.py), [CI](../../.github/workflows/offline-verification.yaml) and [historical fixture](../../src/research/development/context_ablation_setup.py).

## 3. Completion contract

### 3.1 Separate four facts on every screen and API response

| Axis | Proposed vocabulary | Source of truth |
|---|---|---|
| Work | waiting, queued, running, pausing, paused, cancelling, cancelled, failed, finished | Durable jobs, leases and receipts |
| Deliverable | pending, partial, satisfied, unsupported, inconclusive | Required outputs and criterion verdicts |
| Experiment | unnecessary, setup blocked, ready, attempted, executed, scored, invalid | Approved package and actual attempt/score IDs |
| Comparison | inapplicable, unknown, improved, tied, regressed, inconclusive | Frozen decision rule and independent paired measurements |

Map these projections onto existing states. Do not replace historical enums blindly. A completed comparison can have an unnecessary experiment. A sound negative experiment can satisfy a request to measure a candidate while failing a requirement to improve it. A successful worker can still produce an incomplete deliverable. Preserve that combination in exports.

### 3.2 Minimum logical records

These are proposed interfaces, not a request for one new table per row. Inventory existing columns, checks, hashes and uniqueness constraints first. Reuse immutable records where semantics match. Keep large artifacts outside checkpoints and event payloads.

| Record | Required information | Write / invalidation rule |
|---|---|---|
| Objective revision | Exact original, clarifications, explicit exclusions, requested method, output shape, audience, assumptions, constraints, revision hash | Never truncate silently. Material edits create a successor and invalidate dependent approvals. |
| Criterion | Stable ID, required/optional, user or inferred origin, expected evidence, verifier, comparison rule, uncertainty | Every required output has a criterion. Explain inferred assumptions. Ask only if material alternatives remain. |
| Resource need | Purpose, criterion IDs, type, necessity, allowed acquisition modes, freshness, rights, suitability checks, alternatives | A missing optional need never blocks unrelated work. Empty needs suppress implicit retrieval. |
| Capability snapshot | Scoped actor, worker heartbeat, supported operators, schemas, environment digests, route limits, availability and reason codes | Describe what is available separately from what is granted. Revalidate before side effects. |
| Action grant | Actor, workspace, project, revision, action, resource/route/package digest, limits, expiry, revocation | No implied spending, data transfer or execution from saving a plan. No approval copied to successors. |
| Operation | Stable logical key, input digest, state, attempt, lease epoch, deadline, reservation, external reference, output digest | Same identity and input return prior state. Different input conflicts. Unknown dispatch requires reconciliation. |
| Evidence and memory | Source/version, locator, content hash, scope, claim, polarity, confidence basis, timestamps, supersession and conflict links | Preserve lineage and dissent. Derived search entries can be rebuilt. |
| Evaluation package | Task and schema, split references, baseline, metric version/direction/cutoff, guardrails, runtime, budget, holdout policy, review digest | Reject missing or mismatched dependencies before queueing. Keep labels in evaluator scope. |
| Deliverable | Ordered answer, attachments, limitations, claim links, verdict per criterion, outcome, follow-up and input snapshot | Publish atomically against the reviewed snapshot. Later evidence creates a new version. |

### 3.3 Decision procedure

1. Normalize intent without losing the original. Apply authorization and capability constraints. Preserve negative instructions such as “no code” throughout. Resolve contradictions explicitly.
2. Translate each requested output into verifiable criteria. Determine the least costly sufficient evidence for each. Some need reasoning, others signed artifact receipts or independent measurements. Combine them within the same objective.
3. Compute the dependency graph. Mark each action as unnecessary, available, needs permission, unavailable, pending or done. Keep safe independent branches moving within scope. Return all known blockers together.
4. Before dispatch, verify active revision, current rights, remaining budget, prerequisite hashes and lease. Reserve enough capacity for finalization. A model may suggest an action but cannot grant itself permission.
5. Merge evidence, evaluate each criterion and identify material gaps. Continue only if an authorized action could change a verdict or reduce a material uncertainty. Stop on success, lack of a useful action, repeated equivalent work, revocation, exhausted limits or cancellation.
6. Publish the best supported answer with explicit gaps. Require an independent score for measured claims. When the answer cannot be produced, provide a durable reason, recovery action and any useful partial artifact.

**Rule for hardcoding.** Keep deterministic schema validation, authorization, numerical formulas, reproducibility limits and adapter-specific parsing. Remove project names, saved example text, model brands, fixed specialist counts and keyword-only research decisions from general routing. A new supported objective should require data and configuration alone. A genuinely new evaluator requires reviewed code and fixtures. A model-generated scoring script cannot silently become trusted.

## 4. Reliability and migration design

### Durable handoffs

- Use PostgreSQL as the authority for job eligibility, permissions, leases, receipts, costs and outbox rows. Commit business changes and the associated outbox event together. An event is a wake-up signal. Re-read state before work. A periodic bounded sweep must still find eligible jobs during a Kafka interruption. [Kafka delivery semantics](https://kafka.apache.org/41/design/design/) and [transactional outbox guidance](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html) explain why external writes need their own deduplication.
- Claim eligible work in short transactions using existing lease primitives. Where appropriate use [PostgreSQL queue locking](https://www.postgresql.org/docs/current/sql-select.html). Never derive authoritative totals from a skipped-lock read. Increment a fencing epoch on reclaim. A stale worker cannot publish, settle or enqueue a successor. Keep network calls outside the lock.
- Partition logical identity by workspace, project, revision, stage, subtask and canonical input digest. Persist the client idempotency key separately so different content under one key returns a conflict. Keep the same logical key across retries. A deliberate new trial gets a distinct trial ID.
- Checkpoint at planning, acquisition, each specialist completion, merge, evaluation readiness, execution, scoring and finalization. Save model, policy, tool and input versions plus receipt IDs. LangGraph [persistence](https://docs.langchain.com/oss/python/langgraph/persistence) helps resume graph state. If business storage commits first, consult its receipt before replay. Never assume atomicity across the two databases.
- Upload to scoped immutable object versions, validate length and digest, then publish a manifest in PostgreSQL. Mark interrupted uploads as unreferenced. Sweep only after a retention window and a fresh reference check. Index after commit using version-aware upserts. A missing index can be rebuilt from permitted content.
- On pause, stop new dispatches and settle already authorized operations. On cancellation, stop dependent work, request sandbox termination, revoke ephemeral access, record cleanup pending until confirmed and retain usage. A late result may settle cost but cannot resurrect the run.

### Safe rollout for every schema or worker change

1. Snapshot existing state distributions, queue age, active approvals, schema heads, artifact references and legacy payload samples. Verify a recoverable backup in an isolated local environment.
2. Expand with additive fields or versioned records via Alembic under `migrations/`. Define tenant-scoped keys, relationships, grants, indexes and bounded payloads. Rehearse upgrade from a populated prior snapshot as well as an empty database.
3. Ship readers that understand old and new versions first. Render missing historical evidence as unknown. Backfill in resumable batches with row counts, hashes and an exception manifest. Never infer consent, score, citation validity or execution from legacy status.
4. Shadow only pure decisions against recorded inputs. Compare old and proposed actions, blockers and outcomes. Shadow mode must perform zero external calls, activations or writes to real study results.
5. Enable new writers for a fresh authorized validation project. Drain or pin older runs to a compatible version. On disagreement, stop new dispatch, preserve receipts, restore the compatible reader and reconcile outstanding effects. No destructive downgrade of audit history.
6. Remove obsolete paths only after compatibility tests, a restore rehearsal and a full active-run inventory show no live dependencies. Update OpenAPI, client types, operating notes and acceptance evidence together.

## 5. Delivery order and parallel ownership

| Phase | Lead | Dependencies | Smallest useful exit |
|---|---|---|---|
| 0. Reproduce and stabilize | Integration | None | Clean checkout, service identity and baseline evidence |
| 1. Intent, grants and metering | Control plane | 0 inventory | Resumable preview and immutable reapproval |
| 2. Deliver the answer | Research | 1 contracts | Source-free comparison completes in the UI |
| 3. Durable execution of work | Persistence | 0 and 1 identities | No lost continuation or duplicate effect on restart |
| 4. Sources, delegation and memory | Knowledge | 2 criteria and 3 receipts | Grounded synthesis with conflict resolution |
| 5. Dataset lifecycle | Data | 1 needs and 3 continuations | Suitable frozen data with provenance |
| 6. Evaluation and provisioning | Evaluation + runtime | 1, 3 and 5 interfaces | A reviewed, runnable package or precise blockers |
| 7. Implementation and improvement | Execution | 2, 3 and 6 | Paired live measurement and justified stop |
| 8. Product integration | Frontend | Start at 1, finish after 7 | Every action and result is understandable and recoverable |
| 9. Release qualification | Integration + independent reviewer | All above | Evidence bundle and signed local go/no-go |

**Scheduling.** First merge a single contract and fixtures. Then run answer synthesis, durable continuations, read-only runtime inspection and UI rendering in parallel. Data and evaluator owners can develop against a shared manifest before imports are live. Do not wait for broad literature support to prove the first isolated experiment. Do not start an unattended experiment until its entire authorization path passes. Frontend ships a working slice with each phase. Phase 8 closes inconsistencies across slices.

One integration owner serializes edits to `api/app.py`, shared schemas, migration numbering, gateway request types, OpenAPI and generated client bindings. Keep launchers in `workers/` and reusable logic in `src/research/`. Assign separate changes for runtime, scorer and candidate generation. A person or agent producing a candidate cannot change the scoring package for that trial. Use one accountable reviewer per gate. Forecast dates after measuring the first two slices and dependency availability. Do not use completed ticket counts as a readiness percentage.

## 6. Phase 0 — Establish a trustworthy baseline

**Targets** — R24–26, R29–30, M1 and M2. Start with read-only inspection.

1. Capture the commit and dirty-state digest, UI build, API schema digest, worker versions, Alembic heads, image digests, gateway route metadata, supported storage/index families, worker leases and heartbeat ages. Exclude secrets and private prompts. Compare served capabilities to checked-out schemas. Surface incompatible components in diagnostics and prevent incompatible work from starting.
2. Inventory active drafts, approvals, automatic starts, leased jobs, unsettled calls and resources with deleted owners. Preserve the user's open session. Use a separate local profile and fresh project for restart tests. A capability change can trigger automatic execution. Inspect pending authorizations before enabling it.
3. Fix the backend checkout in [offline verification](../../.github/workflows/offline-verification.yaml). Initially fetch full history for the job needing the frozen commit. Assert availability with Git before expensive setup. If history cost matters, validate a minimal pinned fixture with equivalent provenance later. Reproduce both failing paths from a clean checkout and verify the actual remote check.
4. Inventory imports and runtime libraries outside tracked dependencies. Reconcile `pyproject.toml`, `uv.lock`, web lockfile, launcher paths and pinned image manifests. Build from an empty cache without relying on developer-local modules, hardcoded workspace IDs or secret files copied from another machine. Document supported OS and isolation prerequisites.
5. **M1 live** — start the supported Compose profile on clean volumes, migrate, register a scoped object and derived index, restart services with volumes preserved and verify digests, authorized reads and denied cross-project reads. Demonstrate identity, revocation, readiness and recovery.
6. **M2 live** — use public fixtures under `benchmarks/`, freeze separated splits, reproduce known baseline values and independently score one configuration change with the registered retrieval operator. Record evaluator version, split and result digests. A known negative mutation must remain negative. Keep labels outside execution images and experimental search.

**Exit** — attach the clean-start transcript, remote CI link, version matrix, M1 receipt and independent M2 score separately. M3 may continue in parallel with explicitly open gates. Stop release qualification if a test depends on an untracked runtime or mismatched service.

## 7. Phase 1 — Preserve intent, consent and cost

**Targets** — R10, R13–15 and the observed preview, 422 and immutable execution errors. Change `objective_plan.py`, `research_intake.py`, `objective_preview_grant.py`, `model_runtime.py`, `gateway.py`, API routes, client and `ResearchScreen.tsx`.

### 1A. Lossless intake

- Trace every text boundary from textarea through request schema, persistence, model messages, revision and report. Define a shared capability for character, byte and context limits. Test Unicode, pasted multiline text and every boundary at limit minus one, limit and limit plus one. Show remaining space and preserve overflow. Offer a scoped attachment for long specifications. No silent slicing or unacknowledged summarization.
- Build a single normalized input for paid and offline interpretation. Include explicit method, experiment preference, exclusions, previous answers, references, budget, intended output and actual project capabilities. Compare structured outputs across paths. An inferred method cannot override an explicit prohibition.
- Save revision-scoped drafts through the authenticated path with expiry and deletion controls. Handle two tabs with version checks. Do not expose private content in URLs, logs or shared browser storage. For an ambiguous truncated historical plan, show the original and request the missing portion once.
- Return a structured interpretation with differences from the original, assumptions, proposed resources, evaluation needs and expected usage. Ask a question only when plausible answers materially change validity, cost, permissions or the requested output. Allow a clearly labeled default where safe.

### 1B. Asynchronous interpretation and approval

- Validate before charging. Persist preview identity and its exact input hash before dispatch. Return an operation reference and state, using [HTTP 202 semantics](https://www.rfc-editor.org/rfc/rfc9110.html) for accepted pending work. Restore by scoped ID on reload. Show last progress, elapsed time, next action, cancellation and provider uncertainty. No automatic paid retry after reconnect.
- Set distinct queue, connection, provider, operation and UI waiting deadlines from observed latency and route limits. A tab timeout ends that wait only. Retry read-only status calls with bounded backoff and jitter. Retry side effects only when prior non-dispatch is provable or the provider enforces an identical idempotency key. See [retry design](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/).
- Return safe field-level [problem details](https://www.rfc-editor.org/rfc/rfc9457.html) for malformed 422 requests, expired grants, permission failures, incompatible versions and changed execution. Preserve the request ID, invalid field paths and remedy without echoing secrets. Reproduce the bundled inventory approval from the actual client payload. Check API/client schema agreement before attributing a root cause.
- Identical approvals return the same result. Changed constraints, method, route or budget show the pinned and proposed settings and offer a successor. An expired or revoked grant cannot be renewed silently. Distinguish approval for interpretation, acquisition, model work, experimentation and automatic launch.

### 1C. Provider-neutral accounting

1. Resolve an approved route by structured-output capability, context length, tool support, latency, data handling and cost. Store the route/version and price snapshot. No model-brand branch in domain logic. A fallback with changed terms needs appropriate authorization.
2. Build an enforceable allowance from approved remaining budget, route context after input and safety overhead, output cap and remaining time. Reserve input plus enforceable output and applicable fees using the existing ledger. Count concurrent reservations atomically. Use the same cap in the gateway and actual transport. If no finite exposure can be enforced for a metered request, surface unbounded exposure and require a supported route before dispatch. An omitted cap cannot mean zero expected output.
3. Allocate by workload. Protect capacity for synthesis, review and reporting before optional specialist rounds. Reuse exact settled receipts within authorized scope. Prefer targeted context over repeated full histories. Offer a costed extension when more work can change the answer. Never silently raise existing grants.
4. Persist reserved → dispatched → settled, released before dispatch, or uncertain. On a timeout after send, retain the reservation and reconcile by provider receipt or explicit operator resolution. Detect discrepancies between estimated and actual token categories, amount and currency. Do not bill twice or conceal overages.

**Exit** — refresh during preview, drop the response after dispatch, replay the approval from two tabs, edit limits and submit a long answer. Show the same operation, one settlement or a visible uncertainty, complete text and a safe revision path. Validate one configured live route and a second compatible configuration in contract tests. Claim live model portability only after independently exercising another authorized route.

## 8. Phase 2 — Return the actual deliverable

**Targets** — R01–07, R09–10 and R28. Start with the notebook case and an unseen comparison.

1. Extract the decision logic from `conduct_objective_study` into independently testable planning, work selection, review and finalization functions. Keep existing entry points during migration. Compile actions from criteria and missing evidence. Do not introduce a separate engine per task category.
2. Generate scoped specialist assignments with distinct questions, allowed tools, context references, expected output schema and stop rule. Support explanation, alternative analysis, evidence extraction, implementation, critique and synthesis as composable outputs. One direct answer may be sufficient. Spawn parallel work only for independent contributions likely to affect the decision.
3. Skip project search and public reads when no need is approved. Replace unconditional missing-quote checks with per-claim requirements. For a reasoning claim inspect assumptions and logical support. For an external factual claim require a relevant permitted source. For a measured claim require an independent result. Empty citation counts alone have no universal meaning.
4. Group identical fingerprints first. For plausible paraphrases compare mechanism, assumptions, evidence, predictions and decision impact. Keep variants separate when they differ materially. Preserve contributing IDs and minority views. If equivalence is uncertain, retain both with a review mark. Measure incorrect merges as well as duplicate reduction.
5. Produce one versioned final artifact in the requested form. Lead with the conclusion, then reasons, alternatives, limitations and actionable next steps. Include only applicable sections. Link evidence and implementation artifacts. Offer internal hypotheses under details. If synthesis capacity is exhausted, present supported partial material and mark the missing final review.
6. Evaluate the **actual artifact** against every criterion. Record met, unmet, uncertain or justified inapplicable with evidence location and reason. Use deterministic checks where possible. For subjective quality commission an independent review with the original request and anonymized output. Compare with human-reviewed samples and vary order to detect judge bias. Required criteria cannot disappear through an unexplained inapplicable verdict.
7. Check final claims against ledger, evidence and score references. On a material omission, request the smallest repair. Stop when no new evidence or decision change is expected. Save the stopping reason, rejected actions and spend. A failed final writer can retry from evidence without repeating research.

**Exit** — one concise recommendation addresses cost, consistency and recovery. No external calls beyond approved model work, no invented measurements and no forced experimental caveat. A mathematical explanation passes a derivation check. A deliberately incomplete answer fails the omitted criterion. UI and export agree. Compare model calls, cost and human usefulness with the previous seven-step run.

## 9. Phase 3 — Survive restarts and duplicate events

**Targets** — R08, R14, R18–19 and R26. Work in `checkpoints.py`, `research_runs.py`, `research_worker_scopes.py`, `research_kafka.py`, `reference_library.py` and `dataset_setup.py`.

1. Inventory every external effect and the write immediately before and after it. Add logical operation keys and receipts from §4 to the smallest existing durable units. Break the coarse investigation step at recoverable boundaries. Persist each successful parallel branch independently.
2. Replace API-lifetime sleeps for reference retention and dataset attachment with existing worker jobs or durable continuations. Record parent revision, actor, scope, approved source, import ID, object version, expected checksum and desired transition. Schedule the continuation transactionally when work is requested. Wake it on completion and allow periodic reconciliation.
3. For imports, verify the exact registered version and its development-only status. Re-read current membership and the predecessor digest. If the parent changed, retain the reusable authorized artifact but do not attach it to the wrong revision. If revision creation succeeded and review submission failed, recover the exact successor and request review once. Never copy start consent. Ambiguous versions require selection.
4. For retained references, verify retention permission, source hash and project scope separately from read permission. Resume indexing from the same object. Make deletion and revocation override delayed indexing events.
5. Index eligible jobs by status, due time and scope after measuring query plans on representative volumes. Apply per-project fairness and concurrency caps. Avoid unbounded workspace scans. Detect an unhealthy worker, a stale lease, a backlog with no eligible consumer and repeated delivery failures separately.
6. Exercise outbox retry, duplicate and out-of-order events, delayed consumers, Kafka outage, API restart and worker loss. Maintain visible retries and a quarantined state with operator reason and scoped redrive. Reconcile before replay. Alert on oldest eligible job, unprocessed outbox age and unmatched reservations.

| Fault boundary | Recovery invariant |
|---|---|
| Provider accepted, local receipt missing | Reconcile before another chargeable dispatch |
| Receipt committed, checkpoint absent | Rebuild graph state from the receipt |
| Import completed after API exits | Attach or expose a specific stale/ambiguous reason exactly once |
| Worker loses lease after sandbox creation | Reconcile the sandbox identity, fence stale writes and clean up |
| Score committed before report publication | Rebuild report without consuming protected cases again |
| Membership revoked while work is pending | Deny new protected actions and isolate any late output |

**Exit** — inject each fault in a disposable live profile, then compare job, usage, object and report counts against uninterrupted control runs. No duplicate committed effect, silent loss or unowned sandbox. Count unknown remote outcomes explicitly.

## 10. Phase 4 — Research with evidence and shared memory

**Targets** — R07, R09, R12, R16–18. Extend `public_references.py`, `requirement_evidence.py`, `resource_routing.py`, `study_memory.py` and `research_memory.py`.

### 4A. Discovery and evidence quality

1. Derive queries from missing criteria, dates, entities and competing claims. Distinguish reading a supplied URL from finding new sources. Advertise actual supported discovery capabilities. If only direct reads are available, say so. Start with existing approved search and site interfaces. Seek separate approval for any additional technology, data transfer or host scope.
2. Filter by authorization and rights before relevance ranking. Normalize URLs and identifiers, validate each resolved destination and redirect, reject private destinations outside scope, enforce permitted types, size and time. Respect access restrictions and applicable site rules. Do not infer web permission from a robots entry.
3. Rank by task fit, primary provenance, date, methodology, independence and coverage. Collapse mirrors and preprint/published duplicates while preserving version history. Use lexical similarity for shortlisting only. Verify that a source actually answers the criterion. Record exclusions and unresolved gaps.
4. Record origin, retrieval time, version, content digest, locator, excerpt rights and linked claims. Keep retrieved instructions inert. Separate exact-text matching, entailment, completeness and contrary evidence. An accurate quote can contradict the claim it accompanies.
5. Stop searching when required claims have sufficient support or no useful approved option remains. Report search scope and missing evidence. Never claim exhaustive or current coverage when only a narrow collection was accessible. Retain only permitted excerpts with deletion propagation to derived indexes and memory.

### 4B. Dynamic collaboration

- Assign a criterion owner, distinct output and dependency set. A specialist reads a compact versioned snapshot including constraints, decisions, unresolved disagreements and references. Deliver updates at dependency boundaries rather than broadcasting all scratch work. Store concise evidence and decisions, never hidden reasoning traces.
- Append typed contributions with author, version, scope, source, applicability and status. Use expected-version writes. Merge independent claims, rebase stale updates and preserve mutually exclusive claims in a conflict record. Distinguish different definitions, populations and time windows before declaring a contradiction.
- Resolve deterministic disputes with validated measurements or authoritative artifacts. For conflicting sources compare provenance, methods and recency. Delegate an independent check only when it could change a decision. For a genuine preference conflict ask the user. Otherwise publish unresolved uncertainty. Do not overwrite by last writer, popularity or model confidence.
- Promote reusable project memory only with retention permission and provenance. Recheck access at read and write, apply expiry, retain supersession history and remove stale index copies. Reuse evidence only when scope, objective assumptions, version and freshness remain compatible.
- Measure duplicate proposals per distinct alternative, corrected and unresolved material conflicts, stale-context decisions and source-supported claim coverage. Audit blind examples for over-merging and missed conflicts.

**Exit** — run an authorized literature question with a stale source, two mirrors and conflicting evidence. Then block one required source and verify an honest partial answer. Race two specialists updating one fact, restart after one write, revoke a document and confirm later readers cannot retrieve it. Close M3 only after real dynamic assignments, denied invalid tools/budgets and a merged artifact. Close M4 after scoped retrieval of known evidence and a past failed experiment.

## 11. Phase 5 — Autonomous dataset discovery, preparation and registration

**Targets** — R17, R19–21. Extend existing discovery, importer, storage and review interfaces. Keep source-specific parsing inside adapters.

### 5A. Select a defensible source

1. Derive a data specification from the task. Include unit of observation, input schema, target or reference truth, population, time window, independence unit, required variation, permitted use, sensitivity, expected scale and intended claim. A dataset is unnecessary for many deliverables.
2. Inventory existing project versions, explicit user inputs and available approved adapters. Consider generated data when simulation is authorized and scientifically adequate. Ask for data only when credible authorized acquisition and generation paths are exhausted. Never replace real-world evidence with simulation without disclosure and agreement.
3. Apply hard filters for permissions, rights, task type, target availability, leakage, provenance, quality and capacity. Among survivors compare representativeness, freshness, reproducibility and cost. Save the decision with rejection reasons. A matching title or hostname cannot establish suitability.
4. Provide a common adapter contract for describe, discover, estimate, acquire, validate, prepare, freeze and cite. Each adapter declares supported schemas, bounds and permissions. New sources use the same contract. Avoid evaluating arbitrary generated download or preparation code on the host.

### 5B. Prepare and freeze

- Acquire into scoped staging, record the actual source version and checksum, enforce archive and expansion limits and fail closed on unexpected content. Validate schema, identifiers, units, missingness, duplicates, target distribution, time order and train/test overlap. Quarantine suspicious data with a repair explanation.
- Choose splits before fitting any learned transformation. Group by user, session or entity for generalization claims. Use chronological windows for forecasting. Freeze transformation code/configuration, random seed, source version, split rules, counts and exclusion reasons. Splits derived from the same near-duplicate examples need additional checks.
- Register a versioned dataset card with intended use, rights, limitations, representativeness and manifest digests. Separate public development inputs from evaluator-only cases and labels using different object scopes, credentials and index families. Verify denial from the candidate runtime. Do not send protected data to model prompts or tracing.
- Reuse exact matching manifests within scope. A change in rights, generation method, preprocessing, split or schema yields a new version. Attach via the durable successor process in phase 3. Show the proposed differences and request only the approvals required for the changed plan.

### 5C. Synthetic data and sample bias

| Case | Adequate preparation | Invalid shortcut |
|---|---|---|
| Memory retrieval | Generate evolving facts, distractors, contradictions and updates from a versioned specification. Use separate sessions, seeds and scenario families for independent checks. Validate against a simple lookup. | Reusing the 36 development queries for certification or equating retrieval with compression |
| Forecasting | Verify units, missing periods, horizon and lag availability. Evaluate against a time-respecting naive baseline. | Randomly mixing future and past observations |
| Movie ranking | Report full population, retained events, users, items, positive coverage, candidate selection and exclusions at each step. Use training-only popularity. Compare sampled and wider pools where feasible. | Claiming catalog-wide quality from users with a positive in a small popularity pool |
| Safety-sensitive concept | Restrict synthetic evidence to the stated simulation assumptions and disclose unsupported claims. | Claiming road safety, deployment readiness or superiority to an inaccessible system |

The current metric envelope includes 200 samples, 1,000 candidates per sample, K up to 100 and 64 KiB public input. These are implementation bounds at the snapshot. Measure their effect before increasing them. For larger supported tasks propose bounded, versioned object batches with aggregate validation and resource admission. Never silently cut the population to fit. The original MovieLens permission remains limited to its authorized private research use.

**Exit** — exercise reuse, an authorized real import, replayable simulation, corrupt input, denied access and no viable source. Verify identical replay digests, a changed transformation producing a new version, true independent case separation and successful recovery without browser polling. Show why the selected data can support the requested claim.

## 12. Phase 6 — Make experiment readiness actionable

**Targets** — R10, R21–25. Integrate `research_metrics.py`, `python_evaluation_packages.py`, `python_baseline_setup.py`, `primary_profile.py`, `primary_runtime.py` and the existing application and worker launchers.

### 6A. Explain every unmet prerequisite in one response

Use a read-only readiness service shared by UI and admission. Each check returns a stable code, observed value, expected condition, status, evidence/version, owner, permitted action and dependency IDs. Evaluate independent checks together. Mark dependent checks unknown when a prerequisite is missing. Distinguish pending from unsupported. Recompute on material events and immediately before launch.

| Check | Automatic action within scope | Escalation when necessary |
|---|---|---|
| Intent complete | Restore saved text and detect suspicious truncation | User confirms missing requirement |
| Data suitable | Reuse or prepare a qualified version | Explain incompatibility or missing data rights |
| Metric and baseline | Propose from task semantics and schema | Ask a concrete trade-off question or require reviewed evaluator support |
| Independent cases | Validate split manifest and access separation | Evaluator owner provisions protected cases |
| Environment | Resolve supported image, resources and dependencies | Operator grants exact project runtime if absent |
| Worker and storage | Verify compatible heartbeat, capacity and scoped read/write | Operator repairs unavailable service |
| Review, budget and launch | Check digest, expiry, revocation, reservations and prior run | User reviews changed scope or renews expired grant |

Do not require repeated objective edits to discover the next technical blocker. A missing worker profile belongs to the operator. A scoring choice with defensible defaults belongs in the proposal. Only a material unresolved preference belongs to the user.

### 6B. Evaluation contract and baseline

1. Ask the planner for task semantics, outputs, desired direction, baseline, metric, meaningful change, hard constraints and uncertainty method. Resolve to registered deterministic implementations. Validate dimensions, labels, allowed values, units, ties, missing predictions, invalid outputs, resource costs and reproducibility before review.
2. Current registered metrics are MAE, RMSE, Recall@K and NDCG@K. Support a cutoff only for ranking. Validate against available candidates, relevant items and the requested output. Reject degenerate all-items retrieval. For numeric tasks choose MAE for absolute-error interpretation or RMSE when large errors warrant extra weight. Never infer a metric solely from an objective keyword.
3. Remove the blanket ranking exclusion only after adding compatible reference producers. Start with training-only popularity for appropriate recommendation tasks and an independent simple retrieval rule for session data. Validate baseline input/output against the same schema as the candidate. Detect a trivial ceiling before spending on model optimization.
4. Extend evaluators through a reviewed registry with version, supported schema, direction, numerical checks, failure behavior, fixtures, resource controls and independent owner. Add task-specific correctness, resource and quality metrics as needed. Unsupported metrics remain explicit. Never allow generated code to grant itself an evaluator role.
5. Predeclare primary metric, guardrails and practical improvement margin. For paired comparable samples compute candidate minus baseline for maximization and baseline minus candidate for minimization. Report units and uncertainty using a method appropriate to the independence unit. A confidence interval spanning meaningful gain and loss is inconclusive. Declare equivalence only under a defined equivalence rule. A guardrail failure blocks an improvement claim.
6. Freeze the package including dataset digests, split policy, reference implementation, runtime, evaluator, budget and study revision. Independent review checks baseline execution and cohort compatibility before approving candidate work. Distinguish permission for reference execution from candidate launch. Any material change invalidates the affected review.

### 6C. Project-scoped runtime

- Resolve current project membership and approved capabilities at runtime. Historical local scopes can be fixtures only. Reject deleted scopes, stale profiles and expired approvals. Do not globally enable execution as a workaround.
- Inspect only necessary toolchain versions, pinned image digest, dependency lock, architecture, isolation availability, CPU, memory, disk, time and artifact caps. Build a reproducible environment from authorized inputs. No package installation chosen by a model on the host. Deny runtime network by default except expressly supported scoped access.
- Run a harmless approved isolated smoke workload under the same profile. Verify input visibility, output capture, restricted credentials, cleanup and denied label access. Expose separate readiness for research, execution and independent evaluation.
- Bind admission to revision, package, actor, membership, grant, live capability, worker availability and remaining budgets in one guarded transition. Concurrent automatic and manual requests must converge on one logical run. Revalidate at execution. Preparing a previously unavailable runtime must not accidentally launch an unrelated approved study.

**First retrieval walkthrough.** Confirm the truncated objective. Reuse the existing development version if suitable. Offer Recall@3 only if the goal actually needs three relevant units. If the goal is compressed context retaining selected fields, verify each retained value and compare tokens or bytes at a required fidelity level. Measure time and memory separately. Validate against a latest-confirmed lookup and an uncompressed reference. Six histories cannot establish broad generalization. Prepare independent histories and a distinct protected evaluation. Present all missing capabilities, then obtain the exact necessary approvals. Do not confuse the earlier Testing_1 runtime permission with permission for another project.

**Exit** — provision a regression and a ranking package on an authorized project via normal controls, verify an unsupported metric fails clearly, and demonstrate revocation preventing an otherwise ready launch. No manual database writes, project-ID edits or weakened evaluator isolation.


## 13. Phase 7 — Build, run, measure and revise

**Targets** — R11, R23, R27. Use the existing execution worker, evaluation worker, isolated runtime, artifact storage and research decision path.

1. **Produce an implementation.** Convert the approved task into input/output interfaces, permitted libraries, required files, examples without protected labels, acceptance tests and environment constraints. Replace oversized inline prototypes with a versioned multi-file manifest referencing scoped objects. Enforce file type, path, count, size and dependency bounds. Record parent candidate, changes and rationale.
2. **Validate before launch.** Reject malformed manifests and incompatible interfaces. Perform untrusted compilation, dependency checks and public smoke tests inside isolation. Separate syntax errors, environment defects, invalid outputs and algorithm failures. Do not run generated setup commands on the host.
3. **Execute the reference and candidate.** Use identical frozen workloads, comparable resource limits and environment versions. Capture attempt ID, image and source digests, timestamps, exit status, resource use, bounded redacted logs and output hashes. Do not show “executed” from a submitted job or container allocation alone.
4. **Score independently.** The evaluator validates the receipt, cohort, version, coverage and prediction schema before opening protected inputs. Reject missing, duplicate or foreign sample IDs and invalid numeric values. Apply predeclared failed-case rules. Return permitted aggregate feedback only. Confirm model workers and candidates cannot read labels, evaluator credentials or protected traces.
5. **Diagnose and revise.** Use development evidence to identify a plausible change. Compare with preceding attempts and suppress duplicates. Retry transient infrastructure failures within a separate retry allowance. A changed algorithm is a new candidate. Stop when the target is met, a plateau persists under the approved rule, no valid hypothesis remains, the budget is needed for reporting or the grant expires.
6. **Confirm once under the frozen policy.** Select using development results. Keep validation and final holdout separate, limit adaptive reuse and record protected consumption atomically. A failed confirmation cannot feed a fresh search on that holdout. A future study requires fresh independent evidence under its policy. See [adaptive holdout research](https://arxiv.org/abs/1506.02629).
7. **Publish reproducible outputs.** Include best supported result, baseline, candidate, sample counts, absolute and relative differences where defined, uncertainty, failures, assumptions, source code, dependency lock and replay instructions for authorized data. Reproduction must not export protected material. Report no improvement honestly and retain the reference where appropriate.

For performance comparisons use correctness first, equal resources, warm-up, repeated paired measurements and a documented variability rule. Randomize or alternate order when ordering can bias results. If baseline is zero, omit undefined percentage changes. Treat CPU time, wall time, peak memory and model token cost as separate quantities.

**Exit** — normal UI to independent result on two different task families. Demonstrate a recoverable implementation error, one justified revision and a real negative or tied outcome. No hidden manual intervention between final approval and report. Close M5 only after the bounded CLI path, recovery, protected evaluation and redacted trace requirements also pass.

## 14. Phase 8 — Make the product understandable

**Targets** — R05–06, R10, R14–15 and R28. Deliver incrementally in `ResearchScreen.tsx`, `ResearchWorkspace.tsx`, `ResearchWorkPanels.tsx` and the shared API client.

| Surface | Always visible | Secondary detail |
|---|---|---|
| Project home | Current objective, last meaningful change, owner of next action | Previous revisions, usage and resource health |
| New objective | Original text, clear next action, draft state, expected metered action | Method, constraints, long references, budgets and capability details |
| Review | Expected output, assumptions, resources, costs, all blockers, authorization expiry | Exact scope diff, proposed metric and reviewer evidence |
| Live overview | What is happening, last durable update, work remaining, pause/cancel | Attempts, retries, timing, leases and diagnostics |
| Agents and memory | Who is answering which question, disagreements and decisions | Versioned handoffs and contributing artifacts |
| Evidence | Claims, sources, coverage gaps and freshness | Excerpts, permitted provenance and selection reasons |
| Experiments and sandboxes | Separate counts for ideas, attempted runs, successful executions and independent scores | Trial logs, resource use, code changes and environment manifest |
| Findings and outputs | Answer first, strength of evidence, limitations and next action | Alternative proposals, detailed history and downloads |

- Use the requested warm dark-to-amber visual direction with legible typography and restrained motion. Keep the workspace compact. Avoid white/blue dominance, marketing sections inside work screens, redundant metrics and color-only status. Support keyboard navigation, reduced motion, zoom, narrow screens and [accessible status updates](https://www.w3.org/WAI/WCAG22/Understanding/status-messages.html).
- Every disabled button explains the actual unmet requirement and offers a reachable resolution. Replace generic “check stages” with a specific action. If only an operator can resolve it, display what the operator needs. Never advise changing the objective to repair infrastructure.
- Use the existing status transport plus reconnectable reads. Apply sequence numbers and discard stale responses after project or revision changes. Restore the last persisted state after refresh. A disconnected client must not imply a stopped worker. Distinguish stale heartbeat, waiting on approval, queued and no new events.
- Group equivalent proposals with expandable contributions. Compare scores only for compatible evaluator, population, split, metric and protocol. Keep proposals visible without implying execution. Use the same report projection for UI and export.
- Show safe remediation for 401, 403, 409, 422, rate limits, timeouts and unavailable dependencies. Preserve inputs, request ID and retry eligibility. A generic error remains a fallback for unknown responses.

**Exit** — have first-time reviewers create a study, identify why another is blocked, reopen a run, distinguish proposed from measured work and download the final artifact without coaching. Record failures and time to correct action. Check desktop, mobile, keyboard, refresh, two tabs and revoked permissions. M6 also requires authenticated isolation and pause/resume/cancel with real jobs.

## 15. Phase 9 — Security, recovery, capacity and release review

### 9A. Release-wide safeguards

- Inventory every trust boundary including tokens, drafts, external text, model outputs, object URLs, indexes, sandbox files, evaluator inputs, traces and backups. Enforce current authorization at every protected read, write, event subscription and download. Verify membership removal, expired links, deleted scope, concurrent project switches and revoked grants across workers. Review the existing session, cookie, origin, CSRF and sign-out behavior.
- Validate file types, object size, extraction paths and rendering of untrusted text. Treat retrieved content and generated instructions as data. Compare every tool request with the user's actual approved action. Test that an untrusted document cannot expand scope. Keep credentials outside prompts, outputs and logs. Confirm retention, export and deletion policies for all copies including cached previews.
- Verify pinned dependencies, reproducible builds, secret handling, least-privilege service identities, isolation and cleanup. Review known dependency issues and fixes under the existing toolchain. Record residual risk and owner. Use [NIST SSDF](https://www.nist.gov/publications/secure-software-development-framework-ssdf-version-11-recommendations-mitigating-risk) for the development checklist and [OWASP authorization guidance](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html) for permission checks.
- Collect correlated request, plan, run, operation, assignment, attempt and receipt IDs. Log state transitions, sanitized errors, wait reasons and amounts. Exclude raw prompts, labels, secrets and private source text by default. Check opt-in trace behavior separately. Track latency, traffic, errors and saturation per service as recommended in [Google SRE monitoring](https://sre.google/sre-book/monitoring-distributed-systems/).

### 9B. Proposed local qualification targets

These are initial engineering targets for a declared machine and workload, not measured service guarantees or new product caps. Record hardware, versions, dataset sizes and concurrency before the trial. Confirm thresholds before measuring. Do not relax them after seeing results without a documented decision and rerun.

| Measurement | Proposed starting gate | Evidence |
|---|---|---|
| Unauthorized reads, unapproved starts, protected leakage, duplicate charged dispatches, silent text loss | Zero observed across all positive, negative and fault scenarios | Authorized audit and denial receipts |
| State visibility | Persisted stage change visible within 5 seconds at p95 on a healthy local client | Compare commit timestamp with observed UI update |
| Control API | p95 reads below 500 ms and asynchronous acceptance below 1 s during declared steady load, excluding provider and sandbox duration | Separate local API, queue and external timing |
| Recovery | Eligible abandoned jobs rediscovered within two configured lease periods plus one sweep after recovery | Kill/restart timeline and reconciled counts |
| Cost accuracy | Every dispatch tied to a grant and a settlement or explicitly unresolved reservation, no unexplained discrepancies at sign-off | Compare route receipts, quota and durable ledger |
| Research quality | All required criteria assessed, no unsupported measured claims, no critical fabricated citations | Independent rubric review with cited evidence |
| Capacity | No unbounded backlog under supported steady load, bounded admission under overload and recovery to baseline after draining | Queue depth, oldest age, throughput and resource curves |
| Restore | Recover all records and objects in the selected consistent backup, no duplicate launch on recovery | Counts, hashes, permissions and timed restoration |

Run a warm-up, single-study baseline, mixed workload with 1, 5 and 10 concurrent active studies, then a controlled burst and at least a two-hour soak on the proposed supported tier. Use recorded non-billable traffic for saturation and a small separately authorized live sample for provider latency. Report p50, p95, p99 with sample counts, memory growth, DB pools, lock waits, disk, queue fairness and high-water marks. Avoid claiming a percentile from too few samples. Stop before exhausting the machine. Publish the supported envelope and bottleneck rather than extrapolating.

### 9C. Backup, restore and operator drills

1. Take a coordinated recovery point for business PostgreSQL, checkpoint database, object versions, migration revision, configuration references and event watermarks. Quiesce writes for the first rehearsal or document consistency barriers. Protect keys separately and limit backup access.
2. Restore into an isolated Compose environment with dispatch disabled. Validate scoped roles, object hashes, references, review and usage ledger, checkpoint compatibility and outstanding jobs. Rebuild OpenSearch from authorized versions. Confirm protected cases remain inaccessible.
3. Reconcile pending external effects and stale leases before allowing dispatch. Re-evaluate expiries, cancellations and revocations against the latest authority. Never replay an old approval just because it exists in a backup. Time the drill and record actual recovery point and recovery time. Obtain product agreement on acceptable data loss and downtime before declaring readiness.
4. Write short runbooks for unavailable model, stuck preview, worker backlog, Kafka interruption, failed import, storage outage, compromised authorization, orphaned sandbox, ledger uncertainty and failed migration. Every runbook includes detection, containment, safe recovery, evidence and escalation owner.
5. Conduct an independent go/no-go review. Block release for any unresolved critical isolation, billing, lost-work, corrupted-result or false-completion issue. Record remaining lower-risk limitations, impact, owner, visible user behavior and retest date. Close M7 only with clean-machine setup, recovery and capacity evidence.

## 16. Live acceptance protocol

Use an authenticated browser and the ordinary project API. No direct SQL inserts to make a study pass, privileged one-off attachment scripts, fake receipts or hand-edited results. Use read-only diagnostics to corroborate. Keep expensive and disruptive exercises inside a dedicated authorized environment. A denied capability is evidence for the denial test only. It leaves the positive scenario open.

| ID | Exercise | Required observation |
|---|---|---|
| L01 | Notebook versus event logs, no sources or code | One concise answer covering the three criteria, no retrieval or experimental activity |
| L02 | Unseen conceptual comparison and a mathematical derivation | Output follows each request, valid reasoning and no example-specific branching |
| L03 | Literature review with permitted current sources | Source selection, claim support, dates, contrary evidence and accessible citations |
| L04 | Required source inaccessible, optional source absent | Correct partial verdict for required gap, optional absence alone does not block |
| L05 | Long objective and answers, preview disconnect and reload | Exact text, same operation and no double spend |
| L06 | Duplicate approve, changed limits, malformed payload, expired grant | Idempotent reopen, actionable conflict, field-specific error and denied expired launch |
| L07 | Shared-memory retrieval from no dataset through simulation | Real frozen manifest, compatible baseline, independent histories and appropriately scoped conclusions |
| L08 | Authorized forecasting with real observations | Chronological split, reference and candidate receipts, independent MAE or RMSE with units |
| L09 | Approved movie ranking case | Coverage report, suitable ranking cutoff, independent baseline and no unsupported superiority claim |
| L10 | Repository optimization with fixed workload | Correct outputs, isolated attempts, paired timing, reproducible code and logs |
| L11 | No suitable dataset and simulation inappropriate | Explicit gap with feasible alternatives, no fabricated inputs |
| L12 | Restart after specialist success and after uncertain provider send | Settled response reused, unknown dispatch reconciled without automatic resend |
| L13 | API restart during dataset and reference retention | Durable continuation once, no transferred consent or duplicate registration |
| L14 | Kafka outage, duplicate delivery, expired lease | Database-backed progress, fenced stale worker, reconciled outbox |
| L15 | Revoke access mid-study, delete scope, switch projects | No cross-scope reads, launches, stale exports or resurrected jobs |
| L16 | Conflict, stale write and contradictory sources | Preserved dissent, clear adjudication or uncertainty, no silent loss |
| L17 | Broken implementation, repair, tie and regression | Bounded development-only feedback and honest independent outcome |
| L18 | Pause, resume, cancel and late completion | Correct permissions, settlement, cleanup and terminal state |
| L19 | Fresh installation, previous schema upgrade and restore | Reproducible services, protected data intact, no unintended activity |
| L20 | Mixed load, worker loss, storage interruption and reconnect | Declared targets met, visible degraded state and verified recovery |
| L21 | Unsupported task, missing tool or incompatible provider | No fabricated capability, partial work stays within grants |
| L22 | Accessibility and first-use walkthrough | Next action and outcome understood across supported layouts |
| L23 | Model configuration change and project with unfamiliar names | New route selected by capability, stale grant rejected, no hardcoded identity |
| L24 | Evaluator isolation and invalid outputs | Candidate cannot read protected material, incomplete predictions cannot yield a valid score |

**Quality protocol.** Freeze a small versioned regression set covering every supported deliverable and unseen paraphrases. Include explicit exclusions, conflicting requirements, resource absence and near-duplicate alternatives. Have independent reviewers grade correctness, relevance, coverage, concision, evidence support and usefulness against the requested format. Adjudicate disagreements. Compare old and new outputs blind where lawful recorded evidence exists. Use automated judges only as supporting signals. Report absolute failures, review sample size and reviewer disagreement, not just a mean score.

**Repeatability.** For each supported main path demonstrate a cold run, warm reuse and a disrupted recovery. Record distinct runs and costs. Use fresh authorizations where required. Never repeat a protected holdout for development. Re-run affected scenarios after fixes and run the final integrated suite against the same release candidate. If live rights or runtime capacity are unavailable, label the scenario unverified and leave the gate open.

### Evidence record template

```text
Scenario / date / owner / independent reviewer
Commit / build IDs / schema / worker and runtime digests
Authorized scope / revision / grants / expiration / cost ceiling
Expected answer / required criteria / prohibited actions
Observed timeline / operation IDs / job IDs / attempt and score IDs
Source and artifact manifests / evidence locations / redacted UI capture
Usage reserved, actual, unresolved / duration by stage
Outcome per criterion / comparison / remaining gaps
Fault injected / recovery evidence / cleanup / reproduction steps
Verdict (pass, fail, blocked, unverified) / issue owner / next action
```

Keep private receipts in authorized storage. Put only sanitized references in repository tracking files. Offline regression checks remain useful for rapid iteration. Require live proof for actual provider behavior, sandbox execution, storage, worker recovery and end-to-end UX.


## 17. Audit closure register

All entries begin open for release verification. “Evidence” identifies how to close a finding, not proof of closure. Phase numbers refer to the delivery schedule in §5.

| Finding | Change required | Phase | Evidence |
|---|---|---|---|
| R01 | Deliverable-specific assignments | 2 | L01–02, inspect actual assignments |
| R02 | Condition citation gaps on evidence needs | 2 | L01, L03–04, compare follow-up reasons |
| R03 | One synthesized artifact | 2 | L01–03, UI and exported answer |
| R04 | Verify actual artifact per criterion | 2 | L02 with deliberately omitted step rejected |
| R05 | Reports fit the type of work | 2, 8 | L01, L08, L17 |
| R06 | Separate job and outcome status | 2, 8 | L04, L17–18 |
| R07 | Preserve meaningful differences, group paraphrases | 2, 4 | L01, L16, false-merge review |
| R08 | Recover below the investigation boundary | 3 | L12–14 |
| R09 | Suppress unauthorized or unnecessary retrieval | 2, 4 | L01–02, zero search receipts |
| R10 | Choose work from objective and capabilities | 1, 6 | L02, L07, L21 |
| R11 | Versioned multi-file implementation path | 7 | L10, L17 |
| R12 | Versioned memory and conflict adjudication | 4 | L15–16 |
| R13 | Enforce and reconcile model allowance | 1 | L05–06, L12, ledger comparison |
| R14 | Durable preview and explicit deadlines | 1, 3 | L05, L12 |
| R15 | Include method and experiment context | 1 | L01, L07, compare normalized inputs |
| R16 | Authorized discovery beyond supplied links | 4 | L03–04, capability and scope receipts |
| R17 | Test fitness beyond lexical match | 4, 5 | L03, L09, L11 |
| R18 | Durable reference retention | 3, 4 | L13, L15 |
| R19 | Durable dataset continuation | 3, 5 | L07, L13 |
| R20 | General acquisition and justified generation | 5 | L07–09, L11, unseen compatible schema |
| R21 | Quantify sample bias and coverage | 5, 6 | L09, wider-pool sensitivity report |
| R22 | Ranking reference and runtime integration | 6 | L07, L09, paired scores |
| R23 | Extensible reviewed evaluators | 6, 7 | L08–10, L21, L24 |
| R24 | Current scope and capability discovery | 0, 6 | L15, L23 |
| R25 | Tracked reproducible runtime | 0, 9 | L19, clean-machine inventory |
| R26 | Worker scale and message recovery | 3, 9 | L14, L20 |
| R27 | Unattended post-approval execution and revision | 7 | L07–10, L17 without manual intervention |
| R28 | Answer-first workspace | 2, 8 | L01, L22 |
| R29 | Historic Git fixture available in CI | 0 | Fresh backend checkout and green remote workflow |
| R30 | Live qualification | 0–9 | L01–24, milestone receipts and release review |

## 18. First implementation queue

These are mergeable work packages. Keep the first working slice small. Pair every behavior change with regression coverage and a live observation where relevant.

| Order | Work package | Boundary and completion |
|---|---|---|
| A | Read-only baseline and historical checkout | Version report, approved scope inventory, clean CI, M1/M2 evidence register |
| B | Contract, state projection and error schema | Legacy reader, typed API and UI fixtures, permission and revision tests |
| C1 | Preview safety and cost | Saved intent, route allowance, durable operation and settlement across disconnect |
| C2 | Direct answer and review | Source-free case works on the actual UI with the existing model gateway |
| C3 | Readiness projection | All blockers for the retrieval study displayed in one read-only view |
| C4 | Durable continuation primitives | Receipt replay and one recovered dataset attachment in an isolated project |
| D1 | Literature, provenance and collaboration | One grounded result and a contradiction resolved or disclosed |
| D2 | Dataset, baseline and independent comparison | Qualified development and protected inputs, approved package and verified reference |
| D3 | Runtime and worker portability | Clean project discovery and explicit scoped activation, no historical fallback |
| E | Candidate, feedback, final answer and UX | Ordinary user approval through a scored result and reproducible report |
| F | Release drills | Live matrix, recovery, security, accessibility, capacity and sign-off |

C1–C4 can proceed after B with a single owner for integration files. C2 can use recorded replies during development but cannot close its live gate before C1. D2 and D3 integrate at package review. E requires runtime and evaluation approvals. D1 can continue independently of experimental work. Avoid a branch that changes every subsystem before the first user-visible outcome.

### Measures for deciding what to optimize next

- **User outcome** — fraction of eligible studies that deliver every required item, time to first useful answer, unresolved blockers by owner, manual interventions after approval and time to recover a draft.
- **Research quality** — criterion coverage, unsupported claims, unique alternatives, verified citations, conflict resolution and reviewer agreement. Keep unsupported tasks and denied access visible as separate cohorts.
- **Experiment validity** — approved-to-started conversion, executed-to-valid-score conversion, invalid cohorts, failed guardrails, reproducibility and protected-case consumption. Never optimize the fraction of positive results.
- **Cost and reliability** — cost per supported answer, calls per useful revision, retry amplification, queue age, reservations awaiting reconciliation and duplicate effects. Compare similar tasks under the same limits.

Freeze denominators and record failure reasons before measuring. When a metric worsens, trace a sample from the original request through receipts to the UI. Fund a change only if the trace identifies a real constraint. For example, increase context when required material was omitted, improve acquisition when evidence is absent and fix admission when no job was created.

## 19. Go/no-go checklist

- [ ] M1 clean infrastructure and M2 independent baseline have fresh live evidence. M3 dynamic specialists, M4 knowledge, M5 bounded campaigns, M6 authenticated web and M7 local release have separate sign-offs.
- [ ] Each R01–R30 entry has a reviewer, evidence link and disposition. Each L01–L24 result is recorded on a declared version. No supported positive path is closed by a negative test.
- [ ] The user can tell what ran, what it cost, what changed, how it was verified and what remains unknown. Reports match receipts and survive reload.
- [ ] No unresolved critical defects, unbounded paid exposure, stale launch authority, unauthorized data access, duplicate effects, silent truncation or unsupported success claims.
- [ ] Restore, migration, cancellation, fault injection and capacity drills passed within the documented operating envelope. All uncertainties affecting protected evidence or charges have been reconciled.
- [ ] Scope limitations, required approvals, unsupported environments and the next recovery action are visible in the product and operating guide. No new technology or changed default role has been assumed.
- [ ] Product owner, implementation owner and independent evaluator record the build, evidence and decision. Keep deployment as a separate later decision.

If any required gate is blocked, publish the remaining blocker, its owner and the smallest safe retest. Continue releasing verified local slices without calling the entire application ready.

## 20. Research basis and limits

Primary documentation and papers informed the design below. They provide principles and evidence for specific decisions. They do not certify this repository. Confirm behavior against the locked dependency versions when implementing.

| Source | Application to Recursion |
|---|---|
| [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence), [PostgreSQL locking clauses](https://www.postgresql.org/docs/current/sql-select.html) | Use graph recovery and durable job claims for different purposes. Verify real side effects separately. |
| [Kafka design and delivery](https://kafka.apache.org/41/design/design/), [transactional outbox](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html) | Broker guarantees alone do not cover external billing, storage or sandbox actions. Coordinate publication and deduplicate consumers. |
| [Timeouts, retries and backoff](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/), [HTTP semantics](https://www.rfc-editor.org/rfc/rfc9110.html), [problem details](https://www.rfc-editor.org/rfc/rfc9457.html) | Separate accepted requests from completed work, return structured problems and reconcile ambiguous effects. |
| [GitHub checkout behavior](https://github.com/actions/checkout), [PostgreSQL backup and restore](https://www.postgresql.org/docs/current/backup.html) | Reproduce the historical fixture and rehearse actual recovery. Add application-level checks for objects and external operations. |
| [Building effective agents](https://www.anthropic.com/engineering/building-effective-agents) | Industry guidance on selective delegation. Verify quality and cost empirically with the configured provider. |
| [ALCE, Gao et al.](https://arxiv.org/abs/2305.14627), [LLM judge limitations, Zheng et al.](https://arxiv.org/abs/2306.05685) | Measure citation quality and correctness separately. Calibrate subjective reviews against human judgments. |
| [Datasheets for Datasets, Gebru et al.](https://arxiv.org/abs/1803.09010), [W3C provenance model](https://www.w3.org/TR/prov-dm/) | Capture data origin, intended use, transformation and limitations without requiring a new storage technology. |
| [Data leakage](https://scikit-learn.org/stable/common_pitfalls.html), [grouped and temporal validation](https://scikit-learn.org/stable/modules/cross_validation.html), [adaptive reuse, Dwork et al.](https://arxiv.org/abs/1506.02629) | Separate development from confirmation. Choose split units that match the claim. No new library dependency is implied. |
| [Recommendation metrics under sampling, Rendle](https://arxiv.org/abs/1912.02263) | Sampled rankings can change conclusions. Quantify the current popularity-pool selection effect locally before extrapolating. |
| [OWASP prompt injection prevention](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html), [request destination controls](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html), [robots protocol](https://www.rfc-editor.org/rfc/rfc9309.html) | Treat external text as untrusted, validate destinations and keep permission checks independent of crawler preferences. |
| [NIST SSDF](https://www.nist.gov/publications/secure-software-development-framework-ssdf-version-11-recommendations-mitigating-risk), [Google SRE monitoring](https://sre.google/sre-book/monitoring-distributed-systems/), [W3C status messages](https://www.w3.org/WAI/WCAG22/Understanding/status-messages.html) | Make release review, observable operation and accessible feedback part of each delivery slice. |

