# Recursion implementation plan

## Repository-backed objective research · Approval proposal

The [repository roadmap](docs/design/research-redesign/repository-research.md#incremental-roadmap-and-files) sequences immutable intake and static discovery, a vetted fixture-only execution/equivalence slice, then source-mapped integration and patch review. Uploaded-code execution, network-backed research and writes to a repository have separate approval gates.

## Objective-first redesign proposal · December 3, 2026

Phase 1 and Phase 2 approval materials cover a retrieval compatibility bridge, an additive controlled-computation lifecycle, and bounded two-lane coordination through the existing queue. The [file-level plan and acceptance matrix](docs/design/research-redesign/architecture-and-approval.md) specify rollout, ownership, role boundaries and dependencies. Phase 3 awaits approval. Existing live M1/M2 gates remain reserved.

## Pre-live code gate

The single-project V1 code gate is **READY_FOR_LIVE_VALIDATION**, subject to the reserved acceptance sequence. The [ticket ledger](docs/audit/pre-live/04_remediation_matrix.tsv) records static and offline evidence. The [ordered live sequence](docs/audit/pre-live/10_live_pending.md) requires separate authorization.

1. Build the locked local stack and apply the disposable database upgrade fixtures through `0053_import_claims`. Verify scoped PostgreSQL, MinIO and OpenSearch roles and actual dependency readiness.
2. Exercise project worker availability, scoped evidence, all receipt transitions, pause/resume/cancel, stale leases, interrupted import and stage cleanup. Validate simultaneous quota admission and registered window rollover with deterministic fixtures before any authorized hosted call.
3. Verify exact-version holdout access, restricted role denials, ineligible confirmation and reproducible report artifacts. Finish the browser UI issue list and local vector/hybrid measurements with public or synthetic inputs.

The pilot uses one explicitly configured project per worker deployment, local HS256 sign-in, and the pinned static token-mean semantic profile as a baseline. Production OIDC and multi-project orchestration remain outside the pilot.

The [integration and orchestration remediation plan](docs/architecture/Integration_and_Orchestration_Remediation_Plan.md) governs the current local V1 work. Earlier entries below describe implementation history.

1. Apply migration `0027_public_artifacts` on empty and existing disposable databases. Verify import replay, SQL pagination, public artifact round trips, membership changes and cross-project denial.
2. Run the worker acceptance path through queued indexing, shared quota, interrupted embedding, budget approval, three research rounds with bounded follow-ups, validation and holdout. Check exact costs, citations and the published report.
3. Measure retrieval on a representative public corpus using the study command. Repeat the responsive and accessibility checks for each screen in the UI issue list against the running stack.

The user chose local sign-in and deferred OIDC, AWS and M7 release engineering. Current Docker access prevents live acceptance in this session.

Durable knowledge uses OpenSearch and a LiteLLM embedding model selected through `RECURSION_EMBEDDING_MODEL` in `.env`. PostgreSQL publishes a scoped generation only after the exact frozen MinIO source versions have been chunked, embedded at 1536 dimensions and refreshed. Repeat the build after changing the model or endpoint. BM25 remains the ranking path for the current durable campaign worker.

Browser source uploads, revision uploads and corpus freeze use the same PostgreSQL catalog as semantic search. Apply migration `0017_browser_content`, then run the schema and benchmark harnesses and verify the browser can upload a file, pin a revision, restart the API and index the saved corpus. Live acceptance needs an accessible Docker engine and a configured 1536-dimensional embedding route. The user deferred OIDC and AWS deployment.

The [integration audit](docs/architecture/Research_V1_Feature_Audit.md#integration-audit-after-candidate-proposals) identifies shared PostgreSQL metadata and queues as the first release dependency. Verify a browser-submitted job across an API restart and a separate worker restart before closing the evaluator and recovery gates.

The scoped PostgreSQL job adapter calls the existing lease routines. Durable campaign commands now atomically transition a registered draft, append its event and enqueue the pinned experiment set. Connect the API's project and campaign catalogs and the execution handler to these commands before switching the launchers.

The campaign-search override connects saved protocol previews and evaluation to the same OpenSearch BM25 ranker. Verify live scoring with the scoped campaign identity, including denial against benchmark and knowledge index families. The knowledge index and private evaluator handoff remain separate implementation work.

The private evaluator now has a standalone validation entry point. Wire it to the campaign job after campaign records and ranked-result artifact references are durable. Final confirmation must acquire a durable holdout consumption before publishing scores.

The private evaluator can also confirm a pair already sealed in PostgreSQL. The automatic campaign workflow still needs to reserve holdout access before dispatching the ranking jobs, register exact artifacts and publish the sanitized result through the control path.

The evaluator launcher now polls a scoped confirmation queue. Connect the ranking-artifact producer to `enqueue_confirmation` once the durable campaign execution publishes the sealed pair. Keep private scores behind the existing evaluator role.

The publisher can poll for ready reports and commit their artifact references after validating the campaign revision. The opt-in browser API uses persisted membership for workspace discovery and creation, project pages, frozen protocol selection, campaign creation, status and report links. The worker selects from complete validation scores. The evaluator reserves the holdout before the ranking worker can obtain its query reference. The publisher supports confirmation, keep-baseline and inconclusive results. Verify the complete chain with the three scoped workers and a live database and object store.

MinIO readiness now checks the API buckets using the scoped API identity. The new report manifest captures the frozen protocol, benchmark version, source revisions and baseline. Live acceptance should include a storage outage and recovery, a build from current frontend sources and a report download through the browser proxy.

The [production product roadmap](docs/architecture/Production_Product_Goals.md) defines the long-term goals. Its first proposed product slice connects a natural-language campaign brief and real development evidence to one candidate experiment and a reviewable decision.

### Phase A implementation

- The draft setup can preview BM25 misses from a saved protocol's development data. Keep the same pinned corpus and baseline when carrying the evidence into the next step.
- Draft campaigns can request one structured proposal from the model gateway using the saved objective and sampled development misses. Operators can compare relevant documents gained or lost, add the candidate, and review it before freeze.
- Complete Phase A acceptance by verifying a live browser and MinIO campaign with an approved provider route and pilot corpus. Capture both a useful candidate and a keep-baseline outcome. The issued report still needs the development comparison and reproducibility details.

## V1 acceptance sequence

The [feature audit](docs/architecture/Research_V1_Feature_Audit.md) records the current capabilities and acceptance checks. Resume the MinIO bootstrap and scoped object round trip when the Docker engine is available. Prove PostgreSQL-backed metadata, queue sharing and restart recovery through the normal API and worker launchers. Then verify the private evaluator boundary and campaign-to-model workflow with the existing interfaces. The local identity and release gates remain governed by the V1 plan.

## MinIO application storage

Use the existing private MinIO service for uploaded source revisions, artifacts and published campaign report files in the Compose API. Preserve scope checks, size limits, checksums and idempotent uploads. Write immutable objects, pin exact versions and read them back by version. Scope the API credential to the source, artifact and report buckets. Keep the deterministic test entry points usable with in-memory storage. Verify the normal API flow against a stubbed S3 transport and check the Compose wiring. PostgreSQL-backed metadata and continuity across API restarts remain a separate V1 integration gate.

## LiteLLM architecture and verification plan · December 1, 2026

### Scope and current architecture

The immediate deliverable is a verified standalone M3 research workflow. The CLI reads operator-owned route, pricing, quota and credential-variable configuration. The model runtime binds one LiteLLM SDK adapter to each route and shares a ledger with Recursion's gateway. LangGraph calls the planner first, validates the resulting specialist specs, dispatches up to three bounded specialists and merges findings by task ID. The gateway owns route admission, replay, quotas and local pricing. LiteLLM translates the structured provider request and returns usage evidence. The research graph receives only the public fixture baseline and bounded task context in the default live command.

The campaign API and worker execute frozen retrieval configurations, with evaluator-owned scoring and campaign-owned budget and status. Their existing usage and rate-card interfaces are separate from the standalone planner. Future campaign integration should use a research worker operation with an explicit campaign reservation, scoped context and durable operation identity. Provider calls should occur outside queue and database transactions. The evaluator retains protected labels and official score writes. Any proposal that advances to execution still needs deterministic validation and the existing candidate admission checks.

### Implementation order and acceptance

1. **Restore a runnable baseline.** Check the optional SDK against the lockfile and the research image's generated requirements. Use a separate environment or the existing compatible cached stack for verification. Restore the budget approval contract used by the existing campaign service and API if the merged code lacks it. Run the deterministic research smoke, adapter and graph tests, then the broader campaign/API suite. Record environment failures separately from product failures.
2. **Strengthen offline preflight.** Check route references, active pricing and quota coverage, configured credential and API-base variables, and whether the installed SDK exposes structured response support for the exact route. Reuse the adapter's probe for the CLI and dispatch. Use bundled SDK metadata in the one-shot commands so preflight does not need a remote catalogue. Keep approval evidence operator-owned. Check that valid config reports route metadata, a missing dependency or unsupported route fails before completion, and diagnostics do not disclose keys, provider error bodies or invalid response text.
3. **Make dispatch and settlement consistent.** Claim each operation and reserve request/token quota under one admission lock before releasing it for the provider call. Keep successful replay idempotent and ambiguous dispatches blocked for reconciliation. Capture usage per dispatch so a failed specialist cannot settle another specialist's tokens. Reject inactive pricing before admission. Apply usable provider 429 cooldown hints to the shared request bucket and prevent shorter hints from shortening an existing cooldown. Distinguish actual provider-stated charges from the SDK's cost estimate. Retain both as evidence and suspend a verified-zero route when a confirmed positive charge contradicts its approval.
4. **Select provider models from the environment.** Allow an exact LiteLLM model string for each of planner, research and reasoning. An optional provider account alias resolves ambiguity where multiple approved routes share a model string. Select only referenced routes and validate their pricing, quota and credentials. Keep the configured defaults when selectors are unset. Pass model and generic per-role key and API-base variables into the Compose research service, and use explicit dotenv loading for the local CLI. Keep SDK auth requirements provider-specific. Support native schema, JSON mode with the schema in the prompt, and prompt-only JSON for chat models without either native mode. Use one request and validate the returned JSON against the same contract in all modes.
5. **Verify the actual planner-to-specialist entry point.** Exercise a public-fixture run with fake completions, including budget and policy denial, concurrency, actual usage, structured validation and stable replay. If the pinned SDK can be installed, check its local capability probe and exercise structured completion with a stubbed provider transport. Validate Compose rendering, the mounted config and dependency export. A hosted smoke requires an approved exact route, current pricing and quota evidence, a credential and a bounded public-fixture run. Record any unmet prerequisites.
6. **Publish the verification and remaining gates.** Update the runbook and the research and progress logs with commands, observed results and remaining SDK or Docker checks. Keep PostgreSQL-backed operation and quota persistence, campaign settlement of research calls, persisted progress and restart recovery as separate integration gates. The existing in-memory runtime only verifies behavior within a process.

## Campaign UI workflow

Use the existing draft and freeze commands for the four setup steps. Save immutable corpus manifests in Knowledge, attach a catalog version during setup, and hold the exact freeze request and campaign precondition through confirmation. Compose pending approvals from authorized campaign routes and use the current membership role to show owner actions. Use recorded validation attempts and metrics for the comparison and research trajectory. The development evaluator imports public or synthetic benchmark versions for immutable protocol selection. Private benchmark imports still require a role-isolated staging and vault implementation.

## V1 endpoint expansion

Use scoped development state for immutable corpora, project administration, experiment inspection and budget decisions. Local workspace membership is authoritative for every read and mutation. Corpus freeze accepts an immutable revision manifest, and experiment inspection exposes development and validation records. Budget decisions apply once against a server-computed digest during a draft or after the campaign has stopped executing.

The remaining 14 specified operations are the four OIDC/session operations, seven dataset and protocol operations and three agent, task and finding reads. Their acceptance gates include provider-backed session revocation, evaluator-owned benchmark import, and worker-owned activity and provenance records. Run the existing Compose role and persistence acceptance checks when the engine is reachable.

## Local UI and API repair · November 30, 2026

Use the existing API store, campaign service and knowledge retrieval to make the local workflow coherent from sources through reports. Preserve exact source-version identity, require matching scopes for each reference and use content-derived retry identities for multipart uploads. Present only selectable capabilities of the default BM25 launcher. Keep the remaining durable runtime gates in the V1 plan. [Screen audit and evidence](research.md#ui-audit-and-repair--november-30-2026)

## November 30 repair pass

The local repair uses dependency-only exports from the existing Python lock and one base runtime for the CLI and execution image. The development campaign now ranks the configured chunks with local BM25. Vector and hybrid runs require a configured semantic embedder. The Compose API runs development jobs in the background and labels its reports as development evidence. The public smoke protocol and fixture retain their original ranking behavior.

Open V1 integration gates cover PostgreSQL-backed API and worker state, a separately credentialed evaluator and versioned S3 inputs, campaign OpenSearch and knowledge indexing, provider quota/checkpoint integration and local OIDC. The existing in-memory paths continue to exercise the application logic. Live service validation requires an accessible Docker engine. Frontend build and lockfile generation require the pinned npm dependencies.

The [V1 implementation specification](docs/architecture/Research_V1_Implementation_Plan.md) governs the local build. The [architecture specification](docs/architecture/Research_Architecture_and_Preproduction_Specification.md) describes the long-term platform. Build V1 around retrieval configuration experiments. A campaign freezes its inputs and constraints, evaluates changes independently, and returns verified evidence or a no-improvement outcome.

| Order | Implementation | Acceptance gate |
| --- | --- | --- |
| M0 | Use the existing Recursion checkout. Record decisions and benchmark protocol in the working docs. Use a synthetic benchmark for the first pass. | Existing branch and remote identified. Public fixture and production data boundaries defined. |
| M1 | Scaffold the Python package and Docker image. Add private Compose services with named volumes, readiness checks, resource limits and explicit local credentials. Add migrations and idempotent storage initialization when the first durable entities are introduced. | Compose renders. On a working engine, images build, services become healthy, initializers are repeatable and data survives recreation. |
| M2 | First prove the evaluator on a small synthetic corpus with a fixed lexical operator, one bounded configuration change and ranked document IDs. Record fingerprints, protocol and scores. Then connect the registered OpenSearch operator and establish the protected evaluation path. | Known metric cases pass. The CLI reproduces baseline and candidate, including incomplete output rejection. The live run verifies frozen versions and evaluator-only label access. |
| M3 | Add typed specialist specs and results, deterministic capability validation, LangChain model adapter and LangGraph fan-out/merge with checkpointing. Use a fake model in default tests. | Task-specific team creation, replay-safe merge and policy/budget denial tests pass. |
| M4 | Ingest approved text/Markdown, version chunks and embeddings, implement scoped BM25 and vector retrieval with rank fusion, and index prior findings via outbox. | Known evidence is retrieved, stale versions and cross-project results are denied, and failed experiments remain searchable. |
| M5 | Persist campaigns and attempts in PostgreSQL. Add budget reservations, fenced leases, retries, protected holdout confirmation and immutable reports. | Restart recovers logical jobs without duplicate promotion or charges. No-improvement and inconclusive outcomes are exercised. |
| M6 | Build the FastAPI BFF and React application. Add local OIDC, project/resource authorization, upload, campaign commands, persisted SSE and artifact downloads. | Authenticated end-to-end flow passes with reconnect, pause/resume/cancel and cross-workspace denial. |
| M7 | Add CI, clean-machine installation, backup/restore and capacity measurements. | The local release passes the specification gates on a clean Docker machine. |

## First implementation pass

1. Build the package/image and data-service Compose configuration. Validate the resolved configuration with placeholder credentials, then attempt runtime verification with the available Docker engine.
2. Implement separate retrieval and evaluation modules. The operator sees documents and question text. The evaluator alone receives the public smoke fixture labels and rejects mismatched question IDs, duplicate ranks and malformed output. Use document-level macro Recall@10 and MRR@10 with a fixed cutoff. The synthetic fixture is development evidence. Protected holdout verification belongs to M5.
3. Run both whole-document term-frequency and length-normalized retrieval with fixed tie-breaking. Persist a versioned JSON report with the fixture hash, per-run fingerprints, metrics and development comparison. Use atomic file replacement for report writes and require an explicit output path to persist results.
4. Cover known metric scores, invalid output, stable ranking and repeatable CLI behavior. Record measured results and any verification gaps in `progress.md`. Keep only concise source findings and decisions in `research.md`.

Use no hosted model credentials, paid calls, or cloud services for this pass. Keep provider and local identity choices open until their respective integrations.

## M1 and M2 integration plan

The master architecture covers the long-term service boundaries. The V1 plan governs local scope, the [complete data architecture](docs/database/Research_V1_Complete_Data_Architecture.md) owns physical schema, and the [feature and codebase specification](docs/architecture/Research_V1_Feature_and_Codebase_Specification.md) refines application contracts and test requirements. The [M1/M2 review](docs/database/m1-m2-review.md) records schema dependencies and proposed corrections. The [storage decision](docs/adr/0001-local-s3-storage.md) defines the S3 contract.

1. **Docker gate.** Compare `docker version` and `wsl --status` from the normal host shell and the agent session. Establish an authorized runtime route before making service health or restart claims. Validate Compose statically in either case.
2. **M1 storage gate.** Use PostgreSQL 17 and only `ar.workspaces`, `ar.projects`, `ar.artifacts`, `ar.sources`, and `ar.source_versions` in the first revision. Verify schema owner separation, forced RLS, scoped composite FKs and immutable artifact/source identities. Bootstrap `ar-sources`, `ar-artifacts` and `ar-benchmarks` before M2 with versioning and separate credentials. Use MinIO for local S3 storage. Verify signed bucket access, network exposure, resource limits and data after recreation with existing volumes.
3. **M2 schema gate.** Add corpus/version membership, dataset/version/split metadata, `vault.split_objects`, frozen protocols, campaigns, experiments/attempts, evaluations/metrics, attempt artifact links and jobs. Defer inactive identity/task/hypothesis references to their owning migrations, with explicit nullability and candidate provenance rules at M2. Validate claim/heartbeat/finalization fencing, paired attempt identity, evaluator-only official writes, and immutable split metadata. Keep graph checkpoints, agent knowledge and finalization tables in their later milestones.
4. **M2 execution gate.** Compare BM25 `b=0.0` and `b=0.75` under the same frozen corpus, analyzer, `k1`, query cutoff and scorer. Use strict candidate-only indexes under `ar-cand-*` and keep benchmark labels out of execution containers. In the durable slice, preserve canonical `retrieval_mode`, `top_k` and `rrf_k` fields and version the registered operator settings. Give the evaluator control of query dispatch and official result writes. Measure completed runs and repeat rankings, reject partial results, verify resource bounds, persist checksummed artifacts by exact version and tie official scores to the recorded attempt. Record image digests, schema versions, measurement policy and commands. Keep the offline report reproducible.
5. **M2 failure gate.** Test invalid and duplicate output, wrong credentials, attempted cross-scope access, expired lease, partial index writes, missing artifacts and interrupted job recovery. Capture engine versions, service status and measured results in `progress.md`. Start M3 only when essential M1 and M2 integration checks pass.

### M2 persistence implementation pass

1. Add two reversible schema revisions after `0001_storage`. The first introduces frozen corpus/dataset inputs, private exact-version benchmark references, and immutable protocols. The second introduces logical experiments, attempts, official evaluations and artifact links. Leave job claims and build lifecycle integration for the next runtime pass.
2. Use scoped foreign keys and forced RLS. Require all three benchmark splits with both object references before a dataset freezes. Serialize membership changes against freezing and keep benchmark metadata away from the control and execution roles.
3. Add `development` as an explicit attempt purpose. Tie each official result to its scoped experiment, attempt and stage. Use the validation split for confirmation. Record registered-operator provenance for the M2 candidate until hypothesis records arrive in M3.
4. Render upgrade and downgrade with Alembic. Prepare a transactional PostgreSQL integration check covering role denial, frozen-input changes and duplicate scoring. Run it against PostgreSQL 17 only if authorized Docker runtime is available. Keep the public smoke report and runtime acceptance status separate.

### M2 durable job pass

1. Add the existing `ar.jobs` design after the evaluation revisions, with forced workspace RLS and project-scoped attempt references. Defer the task foreign key until tasks exist. Keep mutation behind routines callable only by the trusted control role.
2. Make admission idempotent by project and operation key. Claim due jobs in priority order with `SKIP LOCKED`. Require the current owner, fence and unexpired lease for renewals and completion.
3. Move expired jobs to reconciliation and invalidate their fences. Allow retry or terminal completion only after an explicit reconciliation decision. Keep external calls and evidence publication outside queue transactions.
4. Add PostgreSQL checks for replay, scope, permissions, stale leases, expiry, retry limits and completion. Verify offline SQL rendering and exercise the live harness when permitted. Connect worker execution and evidence reconciliation in the next M2 pass.

## V1 implementation sequence

Continue M3 development alongside the unresolved live M1/M2 gates at the user's direction. Before releasing V1, prove the Docker stack and run one durable experiment end to end. Add later features against the same authenticated, persisted workflow instead of creating a separate demo for each milestone.

1. **M3 agents.** Add versioned Pydantic proposals, server-assigned scoped task IDs, model and capability allowlists, bounded LangGraph fan-out and result merge. Exercise a deterministic model through the real graph first. Then add agent/task persistence, a PostgreSQL checkpointer, resource reservations and one approved provider integration.
2. **M4 knowledge.** Add scoped ingestion and OpenSearch lexical/vector search over authorized, versioned content. Use a separate namespace from experimental indexes. Measure the selected embedding and rank-fusion settings before widening the supported retrieval modes.
3. **M5 durable campaign.** Run baseline, candidate and protected confirmation through the existing queue, evaluator and S3 artifact contract. Validate restart recovery, budget enforcement, cancellation, scoped access and no-improvement reporting.
4. **M6 local application.** Put the verified use cases behind FastAPI and the local OIDC BFF, then build the React research studio and progress stream. Verify an authorized user journey and cross-workspace denials in the running application.
5. **M7 release.** Run the clean Compose install, end-to-end tests and backup/restore drill. Publish the verified local setup and identify any remaining environment or provider decisions.

### M3 durable specialist state

1. Add scoped agent and task tables with restricted research-role grants and immutable accepted specifications and completed results.
2. Persist each nonempty plan in one transaction with stable task IDs. On replay, load the accepted plan and recheck current model and tool policy before dispatch. Claim each pending task once and reuse any completed result. An interrupted running task stays blocked until explicit reconciliation.
3. Verify graph replay and policy changes offline. Render the Alembic revision in both directions and prepare the role checks for PostgreSQL. Track durable graph checkpoints, provider reservations and live restart validation as separate M3 acceptance criteria.

## Status — 2026-11-29

M3–M6 were built in parallel at the user's direction and integrated into this repository with per-file hash verification; 112 tests pass on both the PC cache stack (Python 3.11) and a newer stack. This is an offline-verified increment, NOT milestone sign-off: an independent audit set a fix order — (1) unify the campaign lifecycle on the campaigns core behind the API, (2) freeze one canonical candidate retrieval config with converters, (3) wire model usage into budget settlement via a rate card, (4) route scoring through the official evaluator record writer. Live Docker gates for M1/M2 and for the Postgres behaviour of migrations 0006/0007 remain open and require the user's own shell. The React UI is in progress under `apps/web/`. M7 remains deferred by the owner. Full detail: the 2026-11-29 section of [progress.md](progress.md).

## Private benchmark and local storage follow-up · November 30, 2026

- Use migration `0009_private_importer` to grant the trusted importer the four corpus reference columns it needs under workspace RLS.
- Validate the three splits against a frozen corpus, write six versioned and encrypted benchmark objects, and freeze the dataset only after exact-version verification. Use the same version UUID for an interrupted import retry.
- Verify the live PostgreSQL and MinIO path with a scoped importer, version-only evaluator, unrelated artifact credentials and anonymous requests. Preserve prior provider volumes and inspect their object versions before any cutover.

## Initial second-audit remediation plan

This section records the plan before the December 3 follow-up. See the current code gate above for its outcome.

The remaining code gate is **NOT_READY_FOR_LIVE_VALIDATION**. Close the following in order. The full per-ticket file, test and acceptance references are in the [remediation matrix](docs/audit/pre-live/04_remediation_matrix.tsv).

1. Resolve N01 in `apps/web/package.json`, `apps/web/Dockerfile` and `.github/workflows/offline-verification.yaml`. Generate the lock with reachable approved npm metadata, fetch from the lock, and run the standard frontend TypeScript, Vitest and Vite checks. The managed proxy refused the approved registry request.
2. Fix N07 exact release-version authorization in `infrastructure/storage/ranking_policy.py`, `src/research/evaluation/holdout_reservation.py` and `src/research/persistence/validation_ranking.py`. Complete N08 confirmation lease and staging recovery through `src/research/evaluation/confirmation_worker.py` and `src/research/evaluation/private_confirmation.py`.
3. Complete N03 quota-window and hosted embedding retry parity across `src/research/intelligence/postgres_quota.py`, `src/research/persistence/research_calls.py` and `src/research/knowledge/embedding_usage.py`. Cover N10 cumulative round, task and resource limits and remaining interruption boundaries in `src/research/orchestration/durable_draft.py` and `src/research/persistence/tasks.py`.
4. Complete N04 and C19 typed development evidence tools through `src/research/agents/contracts.py`, `src/research/orchestration/research.py` and the scoped knowledge and experiment readers. Finalize N05 no-signal coverage and asset provisioning evidence in `src/research/experiments/local_word_vectors.py` and `src/research/experiments/opensearch.py`.
5. Complete N09 manifest provenance in `src/research/campaigns/reporting.py` and `src/research/persistence/report_publication.py`. Close N11 and N12 worker capability health, remaining command and pagination parity, role checks, and artifact/index reconciliation. Run the offline gates again before the user-authorized [live sequence](docs/audit/pre-live/10_live_pending.md).
