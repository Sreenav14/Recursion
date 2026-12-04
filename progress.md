# Implementation progress

## Repository research approval checkpoint

Extended the design and interactive prototype with archive attachment, source/scope inspection, baseline mismatch, concurrent evidence, candidate rejection, code differences and patch approval gates. [Verification](docs/design/research-redesign/verification.md#repository-backed-research) records 15 offline DOM scenarios and nine interactive visual reference states. Production work awaits approval.

## Objective-first redesign approval checkpoint · December 3, 2026

Prepared the [architecture and migration plan](docs/design/research-redesign/architecture-and-approval.md), [standalone simulated prototype](docs/design/research-redesign/prototype.html) and [offline verification](docs/design/research-redesign/verification.md). Ten prototype interaction scenarios and eight supplied reference tests passed. Both domain diagnostics ran locally. Browser rendering of the revised prototype and integrated acceptance remain pending. Production changes await Phase 3 approval.

## December 3 final code pass

**READY_FOR_LIVE_VALIDATION** for the single-project local V1 workflow.

- Scoped project knowledge and findings search is available to authorized draft tools. Model admission persists the tool evidence digest and references, enforces campaign-wide token, attempt, time and tool limits, and preserves cancellation and stale-result fences.
- Added worker capability status, observable queue counts, backpressure and graceful stop. Catalog workspaces, projects, campaigns and the knowledge selector use bounded PostgreSQL pagination.
- Benchmark import claims commit before MinIO transport and publish with a fenced acknowledgement. Staged object and index intents support safe dry-run inventory and explicit fenced cleanup. Evaluation and ranking workers renew or defer bounded work and classify terminal failures.
- Reports include frozen input and output digests, runtime source/dependency fingerprints, validation aggregates, confirmation constraint failures, and sanitized provider rate and usage receipts.
- Passed 528 offline Python tests and 20 frontend tests, TypeScript, Vite, OpenAPI snapshot checks, Compose configuration rendering and Alembic SQL rendering through `0053_import_claims`. PostgreSQL/MinIO/OpenSearch integration, crash and lease races, browser accessibility and provider acceptance remain in the [ordered live sequence](docs/audit/pre-live/10_live_pending.md).

## December 3 remediation follow-up

**NOT_READY_FOR_LIVE_VALIDATION**

- Generated `apps/web/package-lock.json` using the authorized registry and installed 228 locked packages. The standard TypeScript check, 19 Vitest cases, production Vite build, and isolated Docker-mode Vite bundle passed.
- Added migration `0044_holdout_download` and denied direct release-bucket reads by ranking credentials. The evaluator issues a short-lived signed capability for the exact version and PostgreSQL releases it to a fenced job for the sealed pair. Added tests for origin, object, version, encryption metadata and payload integrity without reaching MinIO.
- Added migrations `0045_embedding_retry` and `0046_embedding_quota_windows`. Known embedding declines persist through retries. Unknown transport outcomes still require reconciliation. Chat and embedding attempts reserve all registered minute, day and concurrency windows.
- Scoped the draft tools to active revisions in the frozen development corpus, development experiment history and previous completed rounds. Confirmation checks its fence before external phases. Report manifests record frozen input, source and ranking artifact digests, operator and evaluator identities, and ranking attempts and engine versions when available.
- Passed 522 distinct offline Python tests, OpenAPI snapshot equality, Compose configuration parsing and Alembic SQL rendering through `0046_embedding_quota_windows`. No live Docker, migration, browser or provider checks were performed.
- Still open are project-wide knowledge/findings access and per-tool audit for C19, cumulative resource limits, complete execution-build and provider provenance, and worker and artifact lifecycle work. Verified real quota limits and concurrency acceptance also remain pending. See the [ticket matrix](docs/audit/pre-live/04_remediation_matrix.tsv) and [reserved verification](docs/audit/pre-live/10_live_pending.md).

## December 2 pre-live remediation

The audit pinned to `a0b1855a5178bfd8dcf375b3299e27217b6b3837` supersedes the earlier local acceptance assessment. **NOT_READY_FOR_LIVE_VALIDATION**.

Implemented query error-rate and query provider-fee eligibility through both evaluators, the API and benchmark UI. Migration `0037_query_eligibility` is the linear head. Exported and verified a digest-pinned 384-dimensional local model from cached MiniLM learned token vectors. Standard npm verification is still blocked by the missing declared cache entries. Live acceptance has not started.

Added the separate versioned holdout release bucket and ranking access policy, minimum-query and p95 eligibility constraints, shared account admission and settlement for verified-zero hosted knowledge embeddings, and durable local vector/hybrid protocols through the API, web form, ranking, and evaluator workers. Updated the migration head to `0036_embedding_shared_quota`. The final suite passed 501 unique offline cases, cached TypeScript and bundling, static Compose parsing, and offline SQL rendering in both directions. Required live services were not started. A pinned local model asset and the locked frontend dependency set are still needed for full acceptance.

The follow-up implemented bounded scoring claims, inconclusive reports, ranking lease renewal, idempotent concurrent holdout reservation replay, and atomic accounting for verified-zero durable chat. It also fixed draft quota waits that violated the original stop-reason constraint. SSE now drains full replay batches before marking a snapshot current and stops reconnecting after access is denied. The updated offline suite passed 490 distinct tests. Alembic renders through `0033_research_receipts`. The locked frontend suite and live checks remain pending.

- Added explicit durable launch requirements and a one-project BM25 worker profile. Pinned campaign gain to the registered protocol and checked the registered backend before ranking and confirmation evidence reads.
- Moved development review and finding projection out of long claim transactions. Added the linear migrations `0028_review_leases`, `0029_research_retry` and `0030_outbox_leases`, and fixed the outbox insert's missing required attempt counter.
- Handled all-rejected candidates, preserved known quota waits, improved scoped pagination and updated the UI's activity, quota and report states.
- Passed 482 distinct offline Python tests, cached application TypeScript checks, cached JS/CSS bundling, Compose configuration parsing and offline SQL rendering both directions. The standard frontend install and tests remain blocked by missing npm cache entries. No live work was run.
- Remaining work includes broader research evidence tools and recovery, exhaustive source/schema review, and UI and runtime acceptance. Hosted embeddings remain opt-in.

See the [changed files](docs/audit/pre-live/09_changed_files.md), [offline test results](docs/audit/pre-live/08_test_evidence.md) and [reserved live sequence](docs/audit/pre-live/10_live_pending.md).

## V1 durable workflow and UI issue list

- Durable projects now have draft creation, evaluator-owned development reviews, bounded research rounds and one supervised follow-up per round. Replay uses persisted tasks and model results. Budget approvals, project and membership administration, campaign commands, public evidence artifacts, and sanitized experiment and research activity run through PostgreSQL-backed routes.
- Knowledge indexing uses fenced PostgreSQL jobs. Embedding batches reserve requests, tokens and cost before dispatch and reuse completed batches after interruption. Uncertain calls require operator reconciliation. Source search supports keyword, semantic and hybrid modes. Research findings and independently evaluated validation observations use a scoped OpenSearch outbox.
- The retrieval study compares chunk sizes and reports coverage, no-answer hits, scoring, elapsed time and embedding spend. The bundled public fixture runs without a provider. Representative corpus and metered semantic measurements remain live acceptance work.
- The [UI consistency list](docs/architecture/Integration_and_Orchestration_Remediation_Plan.md#ui-consistency-findings-and-implementation-work) now has code for each listed issue. The rebuilt bundle passed simulated DOM checks for tab links, Back/Forward, keyboard navigation, viewer and archived write restrictions, index readiness after reload, stale result rejection, campaign pause, update timestamps, and Settings access and health text.
- All 467 combined Python checks passed, including the new lease-fencing, embedding admission, sampled evaluation and follow-up regressions. Production TypeScript, OpenAPI parity, Alembic SQL rendering in both directions and the combined Compose overrides passed. The schema acceptance harness now includes a live embedding reservation, settlement and role-isolation check for the next Docker run.
- Verification runs use cached dependencies. The Windows Docker engine pipe remains absent. The browser access host was unavailable, and the local headless Chromium launch was denied by the Windows environment. Live migration, worker recovery, service and provider behavior, rendered reflow, native focus and screen-reader checks remain open.

## V1 benchmark intake and catalog fixes

- PostgreSQL-backed projects can submit public or synthetic benchmark JSONL in the Benchmarks tab. Migration `0019_benchmark_imports` records scoped, replayable submissions. The existing private importer can claim them in queue mode, publish frozen versions, and clear staged bytes. The browser shows persisted status and refreshes the dataset catalog when a version becomes ready.
- Source lists, revision histories, corpora, datasets and protocols now apply scoped cursor limits in PostgreSQL. Revision uploads check the source before touching MinIO. Knowledge builds reject incomplete or mismatched OpenSearch bulk results before publication.
- Durable campaign screens show scoped PostgreSQL activity using the existing SSE reconnect flow. Replay tests verify cursor handling and omission of private fields.
- All 463 combined Python unit, contract, integration and agent-evaluation tests passed with cached dependencies. Production TypeScript checks, OpenAPI parity, Alembic upgrade and downgrade SQL rendering, and Compose configuration rendering passed. The rebuilt local web bundle passed simulated DOM checks for benchmark submission, status after reload, viewer permissions, catalog refresh and campaign event reconnect.
- The live acceptance harness covers an interrupted import, retry to the same version and control-role denial of staged bytes. The Docker engine is unreachable in both local contexts, so this PostgreSQL and MinIO test and live browser checks remain pending.
- Open implementation work includes durable development previews and proposals, asynchronous knowledge builds with recovery, embedding spend accounting, iterative research, durable campaign and administration controls, and retrieval quality measurements. The full browser, restart and independent evaluation journey remains an acceptance gate.

## Earlier durable workflow and UI corrections

- Durable projects can browse frozen benchmark metadata, create and read replayable protocols, and open published reports through the existing project tabs. Benchmark file ingestion for durable projects still uses the scoped operator importer.
- Viewer and archived-project controls are consistent for source uploads and campaign creation. The Knowledge tab reads index readiness after refresh and associates results with the selected corpus and index generation. Durable campaign messages reflect the recorded phase. Published report labels reflect independent evaluation.
- Uploads and corpus freezes perform MinIO writes outside the project lock. The committing transaction rechecks permissions, request replay and the pinned inputs. Concurrent requests for the same index generation are rejected before embedding while another request owns the PostgreSQL advisory lock.
- Remaining code includes durable browser file import and preview, index workers with restart recovery and reconciliation, embedding budget accounting, SQL pagination, iterative orchestration and retrieval evaluation tooling. Browser visuals and live integration remain unverified. File, model and live-service runs were deferred by the user.

## UI consistency review

Added source-level UI findings and acceptance checks to the remediation plan. Findings cover hidden durable tabs and mismatched URLs, inconsistent upload and campaign permissions, limited durable campaign progress, missing persistent index status, stale search context, outdated Settings copy and status presentation. Rendered visual and responsive checks remain pending. This review changed documentation only.

## Detailed remediation plan

Created the [integration and orchestration remediation plan](docs/architecture/Integration_and_Orchestration_Remediation_Plan.md) covering durable benchmark routes, asynchronous indexing, embedding accounting, content transaction and pagination improvements, iterative research and retrieval evaluation. It specifies implementation order, failure recovery, scoped permissions and live acceptance. These phases are planned work. This update changes documentation only.

## Code review after browser persistence

The earlier three-item remaining-work summary was incomplete. This review inspected the browser content catalog, API routing, semantic index builder, LiteLLM adapters and research graph. It identified these open items.

- Dataset import and protocol creation still depend on the in-memory project resolver. Persisting source uploads and corpora does not complete the browser benchmark workflow.
- Index builds run synchronously inside the API request. The browser stops waiting after 120 seconds. Concurrent requests can both embed the same corpus before publication chooses one generation. A database publication exception can leave an unregistered OpenSearch index.
- Embeddings invoke LiteLLM directly and bypass the planner/specialist gateway's quota and spend accounting.
- Content writes hold a project row lock while writing to MinIO. A slow object operation serializes other uploads and corpus freezes in that project. Catalog reads fetch every matching row before API pagination.
- The research graph performs one planner round and dispatches up to three specialists. The graph ends after specialist completion, uses an in-memory checkpointer by default and does not implement recursive research and experiment feedback.
- Durable semantic search currently uses vector similarity only. Retrieval quality and the selected chunk sizes have not been measured against a representative corpus.

Docker's Linux engine pipe remained absent during this review. The recent browser persistence regression mocks the content catalog, so it verifies API routing rather than actual PostgreSQL execution. Live migration, concurrency, restart and provider checks remain necessary. This turn made documentation changes only.

## Browser source uploads and corpus creation

- PostgreSQL-backed projects use the normal Knowledge screen to upload UTF-8 text and Markdown, browse and append revisions, and create frozen corpora. PostgreSQL keeps the exact revisions and request replays, and MinIO stores versioned source files and corpus manifests.
- Newly saved corpora appear in the index selector. Creating a corpus pins the selected revisions even when a later upload advances the source. Migration `0017_browser_content` adds the browser write path under existing workspace authorization.
- The API regression covers upload, listing, corpus creation and discovery, and cross-workspace denial. The schema harness includes creation and freeze under the scoped control role. Live PostgreSQL and MinIO verification still requires a reachable Docker engine.
- Verified 432 Python tests passed with four skips. Frontend application type checking and Alembic upgrade and downgrade SQL generation passed.

## Durable semantic knowledge

- The browser Knowledge tab can build and search a persisted frozen corpus. The API reads exact parsed MinIO versions, uses the LiteLLM model from `RECURSION_EMBEDDING_MODEL`, validates all 1536 values per vector and publishes the OpenSearch generation in PostgreSQL after refresh. Search results identify the exact source versions.
- Verified 431 Python tests passed with four storage skips. The new regression covered dimension rejection and cleanup, scoped search and idempotent replay. Application TypeScript, Compose rendering and Alembic SQL generation passed. The new PostgreSQL policy is covered by the live schema harness.
- The user chose to keep the current local sign-in and defer OIDC and AWS deployment. Live acceptance remains open. In this session Docker Desktop cannot write its host log and the engine pipe is absent. The local environment still needs the user's embedding route. The durable Knowledge tab currently consumes already-registered frozen corpora.

## Durable workspace and project catalog

- Home and workspace pages now discover persisted workspaces, roles and projects when the PostgreSQL catalog is enabled. Existing browser forms create workspace and project records through the normal API.
- Workspace creation links the verified account as owner in the same transaction. Scoped idempotency keys support safe replay. Project writes recheck the stored membership in their transaction.
- The SQL acceptance suite checks workspace discovery under the identity role. Live end-to-end acceptance, OpenSearch knowledge indexing and OIDC remain open.
- Verified 430 Python unit and integration tests passed with four storage skips. The six focused API and catalog tests passed, and Alembic and Compose configuration rendered. Docker Desktop's Linux engine pipe remained unavailable for a live run.

## Automatic candidate selection and holdout dispatch

- The durable campaign worker selects candidates from complete validation results. When no candidate clears the threshold, the publisher can finish with a keep-baseline report. An eligible candidate is sealed with its baseline.
- The evaluator reserves the normalized holdout before PostgreSQL releases its query reference. The worker ranks the reserved pair with the same backend used during validation and atomically registers both artifacts and the evaluator job.
- The publisher uses a confirmed report when scores arrive and an inconclusive report when confirmation is unavailable or fails. The browser can open validation-only and confirmation reports through the existing durable catalog.
- Verified 426 Python unit and integration tests passed with four storage skips. All 14 focused selection, ranking, confirmation and report tests passed. Alembic identified `0014_holdout_dispatch` as head and rendered the migration. Compose rendered. Docker Desktop's Linux engine pipe remains unavailable.
- Live end-to-end acceptance, workspace discovery and creation, the OpenSearch knowledge projection and OIDC remain open.

## Durable validation ranking and semantic dimension

- The campaign launcher can claim browser-queued PostgreSQL jobs, read exact MinIO objects, rank the full frozen BM25 experiment set and register versioned validation artifacts. The separate private evaluator worker scores those artifacts and commits aggregate metrics.
- Production semantic embedders must declare 1536 dimensions. The 64-dimensional hash test fixture remains available. The actual campaign worker uses BM25.
- Verified 344 unit tests passed with four storage skips. The 38 focused validation and knowledge tests passed. Alembic and Compose rendered. The Docker Desktop Linux engine pipe was unavailable for live verification.
- Automatic selection and holdout dispatch after validation, workspace discovery and creation, the OpenSearch knowledge projection and OIDC remain open.

## Durable campaign creation from the browser

- The PostgreSQL-backed project page lists campaigns and saved frozen protocols. Owners and developers can select the protocol, enter BM25 weights and queue the campaign.
- Campaign, configurations, queued event and job commit together. A replay of the same request returns the same campaign. The browser reads and polls persisted status and opens its completed report when available.
- Verified 341 unit tests passed with four storage skips. TypeScript passed on all 48 production frontend files, the staged bundle was rebuilt and the Compose override rendered. The Docker Desktop Linux engine pipe was unavailable for a live database and browser run.
- The durable ranking worker still needs to consume the queued jobs and hand their artifacts to the independent evaluator. Workspace discovery and creation, knowledge projection and OIDC remain open.

## Automatic report publication and browser reads

- Added a project-scoped publisher polling mode for completed private confirmations. It reuses the same atomic publication and replay behavior as the single-campaign command.
- Added an opt-in PostgreSQL report catalog to the API launcher. The completed campaign URL serves the independently evaluated report and exact MinIO download for users with persisted workspace membership.
- Verified 339 unit tests passed with four storage skips. The 48 production frontend files passed TypeScript checks, the staged web bundle was rebuilt, and the durable report Compose override rendered. Docker Desktop's Linux engine pipe remains unavailable for the live browser-to-MinIO check.
- Browser-created durable campaigns, workspace and project catalogs, ranking dispatch, the knowledge projection and OIDC still require implementation.

## Report publication

- Added an aggregate-only PostgreSQL projection and a separate report publisher command. The publisher verifies exact MinIO versions and commits the report and manifest references, campaign outcome and events together.
- Tests cover report contents, stale revision during staging and idempotent replay. The SQL acceptance suite checks the boundary between the control and evaluator roles.
- Unit discovery passed with 337 passing and four storage skips. The focused publication and OpenAPI checks passed. Alembic rendered the projection migration and the Compose tools configuration rendered. The Docker Desktop Linux engine pipe remained unavailable for live verification.
- Automatic dispatch from the browser and control worker still needs durable campaign and ranking-producer wiring. The report publisher is an explicit tools command. The knowledge projection and OIDC remain open.

## Confirmation worker launcher

- Added a scoped polling mode to the existing private evaluator service and a PostgreSQL enqueue method for registered sealed pairs. The database grants the evaluator only confirmation job operations.
- The worker checks its lease before committing scores and uses fenced acknowledgement. Expired jobs can be reclaimed within the attempt limit. The scorer reuses a completed exact-input pair after an interrupted acknowledgement.
- Verified 334 unit tests passed with four storage skips. Thirteen focused worker, scorer and campaign tests passed. Alembic rendered migration `0011_confirmation_jobs`, and Compose configuration rendered. Docker Desktop's Linux engine pipe was unavailable for the live role test.
- The browser campaign and ranking producer still need durable launcher wiring and a call to enqueue the sealed pair. Sanitized report publication, the knowledge projection and OIDC remain open.

## Durable campaign admission

- PostgreSQL now has Python commands to queue a registered campaign atomically with its event and job, and to record the worker start under a current lease. The job pins the protocol, baseline and candidates. Repeating the same revision returns the original job.
- Added tests for scoped commit, replay, stale revision, rollback when enqueue fails, stale worker fencing and one started event. The disposable PostgreSQL and MinIO harness now exercises enqueue and claim across separate connections.
- Python unit and integration suites passed with 409 passing and four storage skips. All ten focused campaign and job adapter tests passed. The live acceptance harness compiled, and Docker Desktop's Linux engine pipe was unavailable for execution.
- API and worker launcher cutover, durable execution through evaluation and report publication, the OpenSearch knowledge projection and OIDC still require implementation. The disposable live stack requires a working local container engine.

## Private holdout confirmation

- Added evaluator-only confirmation of a sealed PostgreSQL pair using registered exact-version ranking artifacts. A durable holdout consumption pins the input digest before scoring. The evaluator writes versioned private evidence and commits both score rows together. Replays with changed inputs are rejected.
- Added migration `0010_holdout_input` and extended the existing private evaluator command. The CLI returns the finalization ID and leaves holdout metrics in the evaluator vault.
- Unit discovery passed with 324 passing and four storage skips. All seven focused private scoring tests passed, including artifact tampering and changed-input replay. The migration rendered with Alembic and the tools Compose configuration rendered. Docker Desktop's Linux engine pipe remains unavailable for a live run.
- Campaign launchers still need durable state, ranking-job admission and evaluator handoff. Holdout reservation before query distribution and sanitized report publication remain open. The knowledge projection and OIDC also remain open.

## Private validation evaluator

- Added a standalone evaluator command and Compose tools service using separate evaluator PostgreSQL and MinIO credentials. It checks the protocol, corpus, exact encrypted object versions, digests and query count before scoring ranked document IDs.
- Added adapter tests for successful scoring, missing scope and digest failure. Extended the PostgreSQL and MinIO acceptance harness with private validation, cross-project denial and execution-role denial.
- Python unit and integration suites passed with 399 passing and four storage skips. The tools Compose configuration rendered. The live PostgreSQL and MinIO harness could not run because the Docker Desktop Linux engine pipe is unavailable.
- The normal API campaign still needs to submit ranked artifacts to the evaluator and persist the returned result. Final holdout confirmation, restart recovery, durable campaign and worker wiring, the knowledge projection and OIDC remain open.

## OpenSearch campaign ranking

- Added an opt-in OpenSearch BM25 backend for the normal API launcher. Draft preview, candidate comparison and campaign execution share the configured ranker. Reports record the ranking backend.
- Campaign indexing uses bounded bulk batches, one result per parent document, and a dedicated candidate index family. Existing smoke and local BM25 entry points retain their behavior.
- The unit, integration, transport contract and agent-evaluation suites passed with 420 passing and four storage skips. The rebuilt local bundle shows the retrieval backend in reports. Combined Compose configuration rendered with the search, model and web overrides. Live OpenSearch and role verification remain open because Docker Desktop's Linux engine pipe is unavailable.
- Remaining release work includes shared PostgreSQL campaign state and workers, the independent private evaluator handoff, the OpenSearch knowledge projection and OIDC sessions.

## PostgreSQL queue and research task adapters

- Added scoped Python calls for PostgreSQL enqueue, claim, get, heartbeat, finish, reconciliation and resolution. The adapter preserves existing worker job names and returns the database's fencing result.
- Added persistence for specialist retrieval evidence and match checks on claim, replay and completion. Existing task rows without evidence remain readable.
- The unit, integration, OpenSearch contract and agent evaluation suites passed with four storage skips. The four targeted adapter tests passed with simulated connections and cursors.
- The API and worker launchers still use development stores. Switching them requires durable campaign state and one transaction for the campaign transition and job enqueue. The live PostgreSQL adapter gate remains open.

## V1 integration repairs

- Added scoped MinIO readiness checks and switched the Compose API health check to readiness. Reapply the storage initializer when upgrading an existing API credential policy.
- Added a Vite build mode for the local Compose web bundle, documented the build command and refreshed the mounted assets from current source using cached esbuild and Tailwind.
- Added a fingerprinted report manifest for frozen inputs, source versions, baseline configuration and the evaluator build. Older reports may omit the manifest.
- Unit and integration suites passed with 391 passing and four MinIO adapter tests skipped because botocore is unavailable in the test environment. Compose rendered with the tools, web and model profiles. The staged bundle contains the candidate proposal and reproducibility manifest controls. The standard npm build could not run because the frontend dependencies are missing.
- Remaining integration work covers PostgreSQL-backed API state and shared queues, the private evaluator handoff, normal campaign and knowledge OpenSearch wiring, OIDC and live browser, MinIO and provider acceptance.

## V1 integration audit after candidate proposals

Traced the normal launchers and reproduced loss of workspace, source and campaign access across API instances with retained object bytes. Confirmed that the readiness endpoint returns 200 even when a required storage operation returns 503. Ran 416 Python tests across unit, integration, agent-evaluation and contract suites, with 413 passing and three skipped for the missing storage extra. Compose rendered with tools, web and model overrides. Both Windows Docker pipes were unavailable for the live checks. [Integration audit](docs/architecture/Research_V1_Feature_Audit.md#integration-audit-after-candidate-proposals)

## Production Phase A · Candidate proposal and comparison

- Connected draft campaigns to the existing LiteLLM specialist route. An explicit request uses the objective and the pinned protocol's development misses. The gateway reserves estimated spend and settles observed usage against the campaign budget. An identical operation replays in the running API process.
- Added controls to compare a proposed BM25 candidate on development questions, review the relevant documents gained and lost, and explicitly add the configuration before freeze. The normal campaign evaluator scored the accepted configuration in the API fixture.
- The metered provider simulation verified a zero-budget refusal before dispatch, one paid call on replay, and settlement of 150 micros. The unit, integration and agent-evaluation suites ran 412 tests with 409 passing and 3 skipped. TypeScript checked 48 production files. The optional Compose configuration rendered successfully.
- The Docker Desktop Linux engine pipe is missing in this session. A live browser, MinIO and approved-provider pilot, development evidence in the issued report, and the later production phases remain open. [Model setup](docs/operations/model-runtime.md#campaign-candidate-proposals)

## Production Phase A · Baseline diagnosis

- Added **Check development queries** to the draft campaign's Limits step. It runs the configured BM25 baseline on the selected protocol's pinned corpus and shows missed and retrieved documents with source-version IDs. The action is available to owners and developers before freeze.
- Added endpoint contract coverage for the exact development example, access denial and frozen-state rejection. Regenerated the OpenAPI snapshot. Python unit discovery ran 315 tests with 3 skipped. TypeScript checks passed for all 48 production frontend source files using the cached dependencies.
- Provider-backed proposals, query-level candidate comparisons and live browser and MinIO acceptance remain pending. [Phase A plan](planning.md#phase-a-implementation)

## Production roadmap · December 1, 2026

Documented eleven long-term product goals, five delivery phases and their acceptance evidence in the [production product roadmap](docs/architecture/Production_Product_Goals.md). This entry records planning work only.

## Agent orchestration review

Traced the standalone planner, task factory, LangGraph dispatch, specialist prompts and report assembly. A synthetic three-way synchronization check confirmed parallel execution. Three identical specialist specifications also produced three calls and three results because task identity includes the plan position. The standalone runner creates an in-memory checkpoint per invocation, uses fixture-level baseline metrics, and returns runtime-wide usage summaries. Hosted latency, cost and research quality were unmeasured.

## V1 feature audit

- Fixed the five findings from direct code review. Campaign claim and attempt admission now coordinate with pause and cancel. Failed model-backed attempts account for captured usage and retain the estimate when dispatch outcome is unknown. Source and artifact object writes and campaign freeze reads run outside the shared API lock, with authorization and replay checked again before committing metadata. The gateway rejects changed requests or routes on an existing operation key, and malformed JWT fields return 401.
- All 416 Python tests passed with cached dependencies and the Windows temporary-directory adaptation. Compose configuration rendered. Docker's Linux engine pipe was unavailable for a live MinIO round trip.

- Direct source review and synthetic reproductions confirmed five code defects. Campaign execution can start after pause, failed ranking can omit incurred usage from settlement, a stalled storage write blocks unrelated authenticated reads, a changed gateway request can replay an earlier result, and malformed JWT fields can escape validation. The [audit findings](docs/architecture/Research_V1_Feature_Audit.md#confirmed-code-defects) record the code locations and observed results.

- Matched 50 of the 57 planned API operations against the current OpenAPI snapshot. The feature-by-feature audit identifies the seven missing operations and traces the remaining runtime and acceptance gaps. [V1 feature audit](docs/architecture/Research_V1_Feature_Audit.md)
- Re-ran 410 Python tests on the cached Python 3.11 environment. All 315 discovery tests, 19 agent evaluations and 76 integration tests passed after adapting the test runner's temporary directory creation to the Windows sandbox. The offline fixture reproduced Recall@10 and MRR@10 of 0.667 for baseline and 1.000 for the candidate across three questions.
- Compose rendered for tools and local web. Docker Desktop's Linux pipe was missing during the audit, so fresh live data-service and browser end-to-end checks did not run. A fresh frontend test run was also blocked by missing dependencies, a missing npm lockfile and the offline cache missing TanStack Query.
- The prior container check passed with LiteLLM Core 1.111.1, a temporary mount for the read-only runtime, and a synthetic model config. No provider completion ran. The MinIO initializer now builds the official pinned `mc` source after the registry denied the client image. The MinIO build and live versioned-object acceptance check still need confirmation.

## MinIO API and LiteLLM verification

- On 2026-12-01, local image inspection confirmed `recursion-research-live` (`551f4c8ae60e`) runs by default as `10001:10001` and declares no ports or volumes. The Docker engine version probe still returned access denied. Docker Scout required sign-in before it could scan for vulnerabilities.

- The Compose API now stores uploaded source revisions, artifacts and published report files in MinIO. It pins exact object versions and checks size and SHA-256 on reads. A failed object write prevents upload acknowledgement or report publication. The storage initializer provisions a dedicated API identity for just those three buckets. Missing API credentials were generated in the ignored local `.env`; existing root credentials and the MinIO encryption key were preserved.
- LiteLLM now serializes canonical candidate configurations in research output. The adapter explicitly disables SDK fallbacks, caching and logging callbacks, estimates only missing token counts, and rejects truncated or filtered output after accounting for its usage.
- The combined offline suite passed **410 tests** with cached Python dependencies. The MinIO API tests also passed after adding a corruption check. A stubbed MinIO-client check verified the initializer's bucket policy and refusal to reuse root credentials. Default, tools and local web Compose configurations all point to private MinIO and wait for initialization.
- Live verification remains open. Docker Desktop is running and the same Linux engine worked in the user's host build. This session uses a restricted Windows process token, and opening the engine pipe returns access denied. The network tunnel refused the locked LiteLLM wheel download, and the private `.env` has no approved model route selected. No hosted model call or live data migration ran in this pass. Project metadata still needs PostgreSQL wiring for continuity across API restarts.

## Default Compose MinIO cutover

- Replaced the remaining SeaweedFS service definition with the existing pinned MinIO source build and a dedicated `minio-data` volume. The initializer and private benchmark importer now share the internal S3 endpoint on port 9000. The previous volume remains available for a separate migration if needed.
- Verified the rendered Compose topology for default, tools and local web configurations. Live startup and bucket verification for this Compose change remain pending.

## LiteLLM runtime review · December 1, 2026

- Rechecked the research service dependencies against the Compose profiles and the Python entry points. Re-ran the standalone smoke and all three LiteLLM graph integration tests on the cached Python stack. The smoke reproduced baseline Recall@10 of 0.667 and the graph tests passed with a stub completion. [Service audit](research.md#services-by-workflow)
- The first host Docker build found an editable local-project entry in the research dependency export. The research image copies the application source and sets `PYTHONPATH`. The requirements export now excludes the project install and matches the locked dependency export. A host rebuild remains pending.
- Implemented model selection through `RECURSION_PLANNER_MODEL`, `RECURSION_RESEARCH_MODEL` and `RECURSION_REASONING_MODEL`. Each selected route uses matching approval evidence, pricing, quota and auth settings. Added per-route native schema, JSON-object and prompt-only output modes.
- Fixed gateway admission and concurrent usage attribution. Added pre-dispatch pricing checks, provider cooldown hints and verified-zero charge handling. Restored the campaign budget approval types required by the API and preserved uncertain reservations during bulk release.
- Passed **405 tests** across unit, contract, agent evaluation and integration suites on the cached Python 3.11 stack. The runner adapted temporary-directory ACLs for the Windows sandbox. A separate CLI check loaded a synthetic dotenv file through `uv run --env-file` and selected different planner and specialist provider models. The stubbed SDK received zero completions during `model-check` and two during `research-live`. The deterministic research smoke retained its public baseline Recall@10 of 0.667.
- `uv lock --check --offline` passed after regenerating the lock. The exported model and agent package pins match the research image requirements. Compose rendering passed, including the read-only config mount and research-only forwarding of a synthetic provider key.
- Docker's Linux engine pipe returns access denied from this session. The pinned SDK install could resolve the lock but failed to download wheels from `files.pythonhosted.org` through the network tunnel. The private `.env` has no Recursion model selector or runtime config path assignment. No hosted model was called. Durable campaign integration and cross-process reconciliation remain open. [Runbook](docs/operations/model-runtime.md) [Implementation plan](planning.md#litellm-architecture-and-verification-plan--december-1-2026)

## Benchmark and gateway verification

- Implemented the seven dataset and protocol routes for public and synthetic development data. OpenAPI now matches 50 of the 57 planned operations. The headless UI suite passed 14 checkpoints against a newly built Docker API, including JSONL import, split inspection, protocol creation and a complete campaign pinned to that protocol.
- All 340 Python tests passed. The formerly skipped gateway check now sends a request to a real gateway with an exhausted synthetic quota and verifies zero provider usage, no score or report, and a truthful terminal reason.
- Vite’s production build and all 19 Vitest checks passed in an isolated install of the app’s pinned frontend dependencies.
- Chromium caught horizontal overflow at 320px, skipped heading levels and a keyboard-inaccessible event history. The corrected workflow passed 12 viewport checks, native dialog and mobile navigation focus restoration, an accessibility tree check and axe scans. The public sample passed four widths in each of Chromium, Firefox and WebKit, and passed its axe scan in Chromium. A manual spoken screen-reader pass remains open.

## Campaign UI follow-up verification

- Strict TypeScript, JavaScript bundling and Tailwind compilation passed with cached frontend dependencies.
- The freshly built API container passed readiness. Thirteen headless React checkpoints passed against that real API, including guided setup with a saved corpus, draft edits across tab switches, budget approval and denial, validation trajectory and side-by-side comparison. Report and artifact downloads verified their checksums.
- Python discovery passed 338 tests and skipped the existing gateway integration check. API assertions cover role visibility, the original cap on approvals, recorded failed attempts and exclusion of confirmation data from experiment responses. OpenAPI was regenerated.
- The standalone prototype passed a Back navigation check. Browser layout and assistive-technology validation remain open.

## V1 route expansion verification · November 30, 2026

- Implemented 16 additional operations from the V1 contract. OpenAPI now matches 43 of 57 planned operations plus four development-only operations.
- Python discovery ran 339 tests. 338 passed and the existing live gateway test was skipped. Coverage includes scoped corpus freeze, the member role and revocation matrix, archive guards, failed validation attempts, private confirmation inspection and scoped budget approval.
- Strict TypeScript, a staged JavaScript bundle and Tailwind compilation passed with cached dependencies. All 12 headless UI checkpoints passed against the loopback API, including a deliberately delayed initial project query and the planned-to-scored experiment workflow.
- Compose validated with its tools profile. Docker's Windows daemon pipes denied access, and the configured loopback readiness route returned HTTP 404. Live container, migration and role-isolation tests are pending. [Route audit](research.md#v1-route-verification--november-30-2026)

## UI and API repair verification · November 30, 2026

- Python discovery passed 332 of 333 cases, with the existing campaign gateway-denial test skipped. New coverage exercised multipart and revision replay, immutable source pinning, the current-revision search path, unauthorized source access, baseline configuration and report checksums. The updated OpenAPI snapshot matched the app.
- A strict TypeScript check, an esbuild bundle and Tailwind compilation succeeded in an isolated staging directory using compatible cached dependencies. The rendered React headless checks exercised the loopback API from sign-in through verified report and artifact downloads. The compiled CSS was served successfully. The browser access host was unavailable and the pinned npm install remained blocked.
- Compose configuration parsed. Real Docker integration, PostgreSQL-backed state, separate evaluator holdout protection, OpenSearch/S3 role tests, OIDC and quota recovery remain open. [UI audit](research.md#ui-audit-and-repair--november-30-2026)

## Feature and integration audit · November 30, 2026

- Python discovery ran 331 cases. 330 passed and the campaign gateway-denial integration remained skipped.
- A synthetic ASGI probe exercised all 24 registered endpoint operations across 38 HTTP checks, including pause during active ranking, resume, terminal report, source revision and artifact digest paths. It reproduced duplicate source uploads with the same key and loss of campaign state on a fresh app instance.
- Cached TypeScript parsed all 50 source and test files and checked 195 relative imports. The actual TypeScript API client replayed seven captured FastAPI responses, including SSE reset and artifact SHA-256. Browser build and Vitest remain blocked on dependencies.
- Compose configuration and offline Alembic upgrade/downgrade rendered. Docker engine access was denied, and the separate OpenSearch benchmark harness reported missing runtime credentials. No Docker service, database restart, S3 authorization or OIDC login test completed.
- [Per-feature and integration evidence](research.md#feature-and-integration-audit--november-30-2026)

## Repair verification · November 30, 2026

| Check | Result |
| --- | --- |
| Python suites | 331 tests with the cached Python 3.11 dependencies. 330 passed, and the existing campaign-to-provider gateway test is skipped. The four former expected failures now pass. The OpenAPI snapshot test passed. |
| Developer workflows | Both CLI smoke commands passed. The public retrieval fixture SHA-256 and Recall@10 gain of 0.333 were unchanged. The execution launcher imported with the repaired stage layout. |
| Docker and Alembic | `docker compose --profile tools config --quiet` passed. Alembic reports a single head, `0008_gateway_identity`, and rendered its upgrade SQL. Both Docker engine pipe contexts denied access, so image builds, live SQL and service restart checks remain unverified. |
| Web | Git now includes the frontend library sources in normal status output. Cached TypeScript 5.9.3 parsed the three edited frontend files. npm lockfile generation failed because the registry was unreachable through the configured proxy and the pinned packages were unavailable in cache. The frontend build and browser flow remain unverified. |

The deployed API launcher still uses in-process stores and the development bearer verifier. PostgreSQL-backed runtime state, the separate holdout evaluator, OpenSearch/S3 campaign integration and local OIDC are open. [Repair findings](research.md#repair-findings--november-30-2026)

## Repository review reproduction · November 29, 2026

| Check | Result |
| --- | --- |
| Synthetic retrieval CLI | Passed on the existing Python 3.13 environment. On three public synthetic questions, macro Recall@10 and MRR@10 both rose from 0.667 to 1.000. Report status was `development_only`. |
| Research CLI | `research-smoke` completed two specialist tasks using the deterministic model and in-memory LangGraph checkpointer. |
| Python test discovery | Python 3.11.13 with the checkout's existing cached dependency paths reproduced 328 tests across `unittest discover -s tests` (237), `tests/agent_evals` (19) and `tests/integration` (72). Of these, 323 passed, one was skipped and four were expected failures. OpenAPI snapshot comparison ran in the first group. The skipped test covers gateway denial propagation into campaign execution. The expected failures cover known persistence parity gaps. |
| Locked environment | A full `uv sync --locked --offline` could not install all extras because the cache lacked the pinned Botocore and Psycopg packages. The Python suite above used cached versions, including Pydantic 2.12.4, FastAPI 0.142.4, LangGraph 1.0.3 and LangChain Core 1.0.7. |
| Alembic heads and SQL rendering | Single head `0008_gateway_identity`. `upgrade head --sql` and `downgrade 0008_gateway_identity:base --sql` rendered successfully with cached Alembic and placeholder migration settings. |
| Docker configuration and service tests | `docker compose config --quiet` passed. Docker Desktop denied access to the Linux engine pipe. Image builds, PostgreSQL migration execution, live OpenSearch, SeaweedFS role/version checks and restart scenarios could not run. An execution-stage file-layout probe independently reproduced the missing `research.kernel` import. |
| Frontend | Source and API contract reviewed. The local npm cache lacked `@tanstack/react-query` and the registry request was refused by the configured proxy. The build, Vitest suite and browser workflow could not run here. |

See [research.md](research.md#repository-review--november-29-2026) for subsystem findings and the distinction between the current launchers and the proposed architecture.

## November 29, 2026

| Milestone | Status | Evidence or remaining gate |
| --- | --- | --- |
| M0 · Initialize | Local baseline recorded | Reviewed both specifications, identified the existing `main` branch and `origin`, and documented the V1 sequence and first benchmark protocol. Remote visibility is unverified. |
| M1 · Docker foundation | Configuration implemented | Added the locked Python package, offline CLI image, and PostgreSQL, OpenSearch and SeaweedFS definitions. Compose validation passed with the tools profile and placeholder credentials. Docker engine calls returned `Access is denied` on both available contexts. Image build, service startup, scoped runtime credentials and volume persistence still need live verification. Database migrations and index initialization are pending. |
| M2 · Baseline and evaluator | Offline slice verified | The installed CLI and source invocation reproduced the same baseline, candidate and report. The rubric validates question IDs, relevance labels and document rankings. The registered live OpenSearch operator and separate evaluator process remain pending. |
| M3–M6 | Built offline 2026-11-29; live gates open | Agents/orchestration, knowledge, campaigns and the FastAPI backend were implemented and integrated on 2026-11-29 — 112 tests pass on both the PC cache stack (Python 3.11, LangGraph 1.0.3, Pydantic 2.12.4, FastAPI 0.142.4) and a newer stack (LangGraph 1.2.24, Pydantic 2.14.4, FastAPI 0.165.0). Milestone sign-off is NOT claimed: see the 2026-11-29 section at the end of this file for the audit verdicts, the campaign state-machine unification blocker, and the remaining live Docker gates. M7 is deferred by the owner. |

| Synthetic development run | Recall@10 | MRR@10 |
| --- | ---: | ---: |
| Baseline term frequency | 0.667 | 0.667 |
| Candidate with length normalization | 1.000 | 1.000 |

Five automated tests passed on Python 3.13.4. They cover metric cutoff and aggregation, invalid rankings and labels, deterministic retrieval, repeatable fingerprints and CLI report replacement. The wheel built offline and contains the fixture. `git diff --check` passed.

The generated [JSON report](.local/smoke-report.json) is a local artifact. Regenerate it with `uv run --locked research smoke --output .local/smoke-report.json` after creating the output directory. Report SHA-256 `06295c42e2073eed9935a6c7d723247c20de2ab243efcef9eeddd1ec9a47b634`.

## M1/M2 review and repository organization

| Gate | Current evidence | Remaining validation |
| --- | --- | --- |
| Repository layout | Experiments and evaluation now live in separate packages. Docker worker entry points, synthetic fixtures, Alembic revisions, architecture/database documents and tests have dedicated directories. The offline wheel installed in an isolated Python 3.13 environment and found its benchmark data. The report hash stayed `06295c42e2073eed9935a6c7d723247c20de2ab243efcef9eeddd1ec9a47b634`. | Create the future app and M3+ package directories as their code lands. |
| Compose | Configuration resolves for PostgreSQL, OpenSearch, S3 and the tool targets, with private data/storage networks, named volumes, memory and CPU settings and zero published ports. PostgreSQL, OpenSearch and S3 have authenticated health probes in the configuration. | Both Docker engine pipes and WSL returned access denied. The build stopped at a denied Buildx lock. The host shell has yet to provide a comparison. No image build, authenticated health response, runtime resource limit, restart or persistent-volume behavior was observed. |
| PostgreSQL | M1 Alembic revision and role bootstrap are authored. The upgrade and downgrade rendered offline on Python 3.12 with cached Alembic and SQLAlchemy. An integration test covers two-workspace RLS, unset context, composite FK rejection and restricted digest updates in a rolled-back transaction. | Apply on PostgreSQL 17; run the role checks and live migration/restart tests. Then add M2 corpus, vault, protocol, experiment, metric, artifact-link and queue tables after resolving the dependencies in the [data review](docs/database/m1-m2-review.md). |
| S3 | Compose targets the supported S3 interface. The initializer uses signed commands to bootstrap and check versioning for three milestone buckets. The real SDK contract exercises conditional writes, exact version reads, SHA-256 and denied protected reads. | Runtime proof is pending, including versioning, scoped artifact and evaluator identities, S3-only client reachability, and version persistence across restart. SeaweedFS is provisional. [Storage ADR](docs/adr/0001-local-s3-storage.md) |
| OpenSearch and evaluator | The adapter implements a BM25 baseline and candidate behind authenticated TLS, restricted to temporary `ar-cand-smoke-*` indexes. The evaluator runs as a separate process with the labels, and the execution Docker target receives only the public projection. Nine Python 3.13 tests passed, including the real evaluator subprocess with constructed rankings and mocked OpenSearch response/transport tests. | Run the actual Docker benchmark twice, compare the real rankings and metrics, verify denied cross-family index access, and measure resource use. Add evaluator-only versioned benchmark reads, durable official metric writes and artifact persistence. No live OpenSearch score is recorded. |
| M3 | Superseded — M3 development began at the user's direction while the live M1/M2 gates remained open (see below), and its first slices are built. |

The [feature and codebase specification](docs/architecture/Research_V1_Feature_and_Codebase_Specification.md) and [complete data architecture](docs/database/Research_V1_Complete_Data_Architecture.md) are both incorporated in the [M1/M2 review](docs/database/m1-m2-review.md). The review distinguishes the public benchmark harness from the official evaluator and adds explicit missing-build, duplicate-admission, latency and exact-version evidence gates.

## M2 persistence pass

- `0002_benchmark_inputs` adds seven scoped tables for frozen corpus/dataset versions, the evaluator vault, and protocol metadata. It requires ready source and manifest evidence, the three benchmark splits with exact-version query and label objects, and an immutable protocol bound to a frozen dataset.
- `0003_evaluation_records` adds six scoped tables for campaigns, experiments, attempts, evaluations, metrics and attempt artifacts. Official writes require the evaluator role, a succeeded attempt, the matching stage and a split from the campaign protocol. Candidate provenance comes from the registered operator in M2. Jobs and candidate-build lifecycle are separate remaining M2 work.
- **Verified offline.** Alembic reports one head and rendered upgrades from base and downgrades to base on Python 3.12. All 18 milestone tables have forced RLS in the rendered SQL. Nine Python 3.13 tests passed, the package lock is current, and the Compose file validated. These checks do not execute PostgreSQL DDL or exercise role behavior on a server.
- **Runtime blocked.** The schema harness stopped at `docker version` with Windows named-pipe access denied, before applying any revision. Both Docker contexts still report access denied. The PostgreSQL role, scoring and post-restart tests are prepared under `tests/integration/` and `tests/e2e/`. The live OpenSearch comparison, exact-version artifact round trip, durable job fencing and independent evaluator persistence remain open. M1 and M2 stay open, and M3 stays on hold.

The user's normal PowerShell successfully ran `docker ps` and listed two running MarketTwin containers. The same command in this coding session still returned access denied on the Docker Desktop Linux engine pipe. Host Docker client-to-engine connectivity is confirmed. The restricted session requires a separate authorized runtime check. Generated independent Recursion development credentials in the ignored `.env` and verified that Compose resolves with them. No Recursion service startup has been observed.

`0004_job_leases` adds scoped queue admission, lease renewal, fenced completion, and explicit reconciliation of expired jobs. The PostgreSQL harness includes rollback-only checks for replay, stale leases, retry limits and role denial. Nine Python tests passed, Compose validated, and Alembic rendered the job upgrade and downgrade offline. Live queue checks and concurrent claim verification remain pending because the harness stops at Docker engine access. The evaluator still needs to be connected to the live OpenSearch, PostgreSQL and S3 paths. M1 and M2 remain open.

## Packaging gate and M3 start

- `uv lock --check --offline` passed for the core package on Python 3.13. uv built the source distribution and then the wheel offline. The wheel includes the fixture and console entry point. Installing it into an isolated uv environment and running `research smoke` reproduced the baseline 0.667 and candidate 1.000 development Recall@10 values.
- At the user's direction, M3 development began while the live M1/M2 gates remained open. The first slice runs a typed principal plan, validates specialist limits and available tools, and dispatches and merges results through LangGraph. Six tests passed against cached LangGraph 1.0.3, LangChain Core 1.0.7 and Pydantic 2.12.4 on Python 3.11. The configured worker uses separate pinned direct dependencies. The live Docker build and resolution of its exact dependency set remain pending because Docker and PyPI are inaccessible in this session. Durable M3 agent state and provider execution remain open.

The active package, CLI, imports, worker entry points, and specification paths now use `research`. uv rebuilt the renamed wheel and source distribution offline, and the isolated wheel ran `research smoke`. Nine core tests and six research tests passed after the rename. Compose configuration validated.

## 2026-11-29 — M3–M6 parallel build, PC integration, independent audit

At the user's direction, the remaining M3–M6 scope was built by a supervised agent team (one agent per feature plus technology specialists) in a local copy, then integrated into this repository file-by-file with SHA-256 verification of every uploaded file (44 files). Nothing was blind-overwritten: the PC tree had not changed since the 13:30 M3 slice, and the integration diff was exactly the planned ownership set.

- **Test evidence.** 112 tests pass (17 baseline + M3 completion 11, campaigns 14, knowledge 15, API 20, evaluation pipeline 20, intelligence 15) on TWO stacks: the PC cache stack (Python 3.11, LangGraph 1.0.3, LangChain Core 1.0.7, Pydantic 2.12.4, FastAPI 0.142.4, httpx 0.28.1, Alembic 1.19.1 — resolved from the uv cache into `.local/marley-pythonpath.txt` by `.local/marley_resolve.py`) and a newer stack (Python 3.12, LangGraph 1.2.24, Pydantic 2.14.4, FastAPI 0.165.0). Alembic has exactly one head, `0007_campaign_execution`; the 0005→head render adds exactly 12 tables. Compose parses with 12 services; only `api` publishes a port (127.0.0.1:8000). The CLI gained an opt-in `--measure` flag that provably does not change the default report.
- **What landed.** M3: in-memory durable task store mirroring 0005, LangGraph checkpointer helpers, plan-budget admission checks. M4: `research/knowledge` — versioned chunking, deterministic hash embeddings, scoped BM25/vector/hybrid (RRF) retrieval, findings outbox. M5: `research/campaigns` — lifecycle, budget reserve/settle/release in integer micros, fenced job queue mirroring 0004, sealed holdout confirmation, fingerprinted immutable reports (all in-memory mirrors of the Postgres semantics). M6 backend: `research/api` — FastAPI BFF with HS256 verifier interface, workspace scoping with no existence leak, campaign commands with If-Match/idempotency, SSE with Last-Event-ID replay, source upload/versioning, artifact download. Evaluation: evaluator record writer mirroring 0003, frozen exact-version benchmark reads, OpenSearch index-family guard. Migrations 0006 (knowledge: search builds, findings, outbox) and 0007 (budget reservations, usage ledger, campaign events, finalizations, vault holdout/final scores, reports). Infra: knowledge/campaigns/api compose services and worker launchers; `ar-reports` and `ar-final-evidence` buckets added to storage init.
- **Independent audit (manager-auditor + principal engineer).** Every claimed test count was re-run and matched — no fabricated numbers. Safety invariants hold at the layer built: labels never reach rankers, holdout is sealed and evaluator-only, scope denial is structural, no silent fake-model fallback, and no document claims a live Docker gate passed. Verdict: GO for the file integration; NO-GO for milestone sign-off.
- **Blocker before sign-off.** Three incompatible campaign lifecycles exist (spec, campaigns core, API) and the API does not call CampaignService — its lifecycle is a parallel in-memory one. Fix order: (1) unify on the campaigns core behind the API; (2) canonical candidate RetrievalConfig with converters (four incompatible config shapes exist today); (3) wire model usage into budget settlement (a rate card; today settlement takes a caller-supplied amount); (4) route campaign scoring through the official evaluator record writer with a shared holdout registry. Further gaps are recorded in the audit: M3 remainder (Postgres checkpointer, contract widening, tool registry), knowledge findings vocabulary vs 0006 kinds, API pagination cursor, missing M6 identity tables (users/sessions/memberships), and worker job loops for knowledge/campaigns (launchers exist and fail honestly until the loops land).
- **Still open, unchanged.** All live Docker gates (M1/M2 runtime, Postgres behaviour of 0006/0007, live OpenSearch) require a working Docker engine from the user's own shell; the prepared PowerShell sequence is in the infra notes. M7 remains deferred by the owner. The React UI is being built under `apps/web/` from the design handoff in `docs/design/`.

## 2026-11-29 — Slice 0: unification to frozen contracts (manager study + supervisor integration)

Process change (owner directive): deep research before code. The owner's engineering
handbook Rev 1.1 (00-09 + audit_checks.json) was studied against the actual tree
(STUDY-AND-ASSIGNMENTS.md): conflict register (5 owner decisions, 16 manager-decided),
reality check (33 tables not 40; 17 API routes; 12 newest tables had zero consumers),
9-agent roster, Slice 0 = thinnest end-to-end path under the frozen contracts.

Landed in Slice 0:
- Kernel v1 (src/research/kernel/): one fingerprint, one Contract base, UUID Scope,
  RFC 9457 Problem. Duplicated copies deleted from evaluation/agents/intelligence/
  knowledge/experiments. 16 golden values byte-identical before/after (zero behaviour
  change), pinned in tests/unit/test_kernel.py.
- Campaign core split (campaigns/): state.py (11-state machine; frozen is an event,
  not a state; cancelling is a state), events.py, budget.py, jobs.py, service.py,
  finalization.py, reporting.py; core.py is a re-export shim. Local Evaluator and
  per-instance holdout flag deleted: scoring goes through the official evaluation
  writer with registered UUID attempts; holdout consumed via the shared
  HoldoutRegistry (evaluation/registry.py) keyed (workspace, corpus digest) —
  second consumption fails the campaign truthfully. JobQueue is workspace/project
  scoped (no cross-campaign claims). Freeze validates candidates via
  validate_candidate (CandidateConfig only). AUDIT M4 fixed: plan_token_budget
  (campaign total) split from specialist_max_tokens (per-task), regression-tested.
- API is a thin adapter over CampaignService: parallel CampaignRecord/TRANSITIONS/
  private event log deleted from api/store.py. C-3 frozen: Idempotency-Key REQUIRED
  on commands (missing 400), replay before If-Match, keyset cursors, decimal-string
  money/versions, PATCH draft editing, freeze + report endpoints, SSE replay of the
  service event log. OpenAPI snapshot committed at docs/api/openapi.json with a
  drift test; QA gate G2 regenerates and diffs.
- Workers: campaigns/worker_loop.py (claim/heartbeat/fenced finish, expired leases
  reconciled never blind-retried, poison jobs cannot spin) executes campaigns via
  service.start + run_campaign; knowledge/worker.py drains the findings outbox;
  workers/campaigns + workers/knowledge launchers are 6-line direct calls.
- Dependencies declared the uv way: pyproject.toml carries core pydantic plus
  api/agents/data/storage extras and a dev group; requires-python >=3.11 (matches
  the proven PC stack); real uv.lock; all workers/*/requirements.txt,
  migrations/requirements.txt and infrastructure/storage/requirements.txt are
  exported from the lock. The fresh-env proof caught python-multipart undeclared
  (source upload) — now in the api extra.

Evidence: local gates all green (run_gates.sh): G0 static PASS; G1 181 tests OK;
G2 OpenAPI regenerate-and-diff PASS; G3 integration 5 ok + 1 expected skip
(usage->settlement is Slice 1). A fresh `uv sync --all-extras --group dev`
environment also runs 181/181. PC integration: 59 files uploaded, each SHA-256
verified; PC suite result recorded below after the run.
Still open: live Docker gates (owner PowerShell only), Slice 1 (usage->settlement
rate card, persistence parity, migration 0008 zero-dollar + identity/approvals),
UI frozen until it binds to the committed OpenAPI snapshot.

## 2026-11-29 (evening) — Slice 0 closed locally; Slices 1+2 built in parallel

Slice 0 (kernel, unified campaign core + API, evaluator wiring, worker loops,
frozen C-3 OpenAPI snapshot) completed locally: gates G0-G3 green.
Dependencies declared the uv way (pyproject extras + real uv.lock; the lock
caught an undeclared python-multipart dependency FastAPI needs).

Slices 1+2 were built by 8 parallel agents under lead-monitor + integration
supervision (reports: MONITOR-REPORT.md, INTEGRATION-CHECK.md, GATES.md in
the build workspace):
- Settlement: money is derived from recorded usage through a versioned rate
  card (intelligence/pricing.py); settle_from_usage is the only settlement
  path; verified-zero campaigns settle at exactly 0; unexpected charges on
  zero routes suspend the campaign with the charge recorded.
- Model gateway: sole provider-invocation boundary, free-only by default,
  quota windows separate from money, no silent fallback, no resend of
  uncertain operations.
- Migration 0008: zero-dollar reservation semantics (charge_class +
  provenance trigger), gateway/quota tables, campaign wait columns, the 7
  identity/approvals tables. Schema 33 -> 44 tables; single head
  0008_gateway_identity; offline upgrade/downgrade renders verified.
  NOTE: migrations/bootstrap_roles.sql must gain the ar_identity role
  before the live upgrade.
- Campaign widening: pause/resume/cancel through the worker, exactly-once
  attempt resume (recorded attempts are never re-executed or re-settled),
  crash recovery with stale-fence rejection, service-level approvals,
  freeze-time rate-card pin.
- Knowledge: C-7 findings vocabulary with citations and required
  evaluation links, durable fenced ingestion queue, hash-embedder refused
  for real corpora.
- Persistence parity: repository protocols + 57-test parity battery;
  remaining divergences are named DEBT with owners (durable phase).
- Frontend (apps/web): shell + full campaign path against the frozen API
  contract; npm build green; 19/19 tests incl. contract tests; honest
  empty states where the API has no surface (no invented endpoints).

Final local gates (supervisor-run): G0 PASS, G1 PASS (313 tests),
G2 PASS, G3 PASS (15: 14 ok, 1 skipped - the gateway<->campaign wiring
seam, the top Slice 3 item), G4 NEVER RUN (owner-shell only).

Open items for Slice 3 (from INTEGRATION-CHECK.md): wire the gateway into
campaign execution + wait_reason writer; let create_app inject the usage
ledger/rate card (API-driven campaigns currently settle $0); align the 4
named 0008<->code mismatches; add the findings producer (campaign outcomes
-> findings); define crash recovery for campaigns stranded in finalizing.

PC integration: the full tree (Slices 0-2) syncs to the PC repo and the
suite runs there on Python 3.11; result recorded below.
PC suite result (2026-11-29 late, Python 3.11 + uv-cache stack):
328 tests ran - OK (skipped=1, expected failures=4). The skip is the
gateway<->campaign wiring seam (Slice 3); the 4 expected failures are the
persistence-parity DEBT markers. PC tree verified by hash manifest:
195 files match the build tree; uv.lock was regenerated on the PC
(uv 0.9.7) and differs from the canonical local lock (uv 0.13.10) -
unify at the next uv update. Two non-blocking files remain untransferred
(tests/integration/test_integration_audit.py, apps/web/package-lock.json;
both regenerable). G4 live Docker gates still never run (owner shell).

## Private benchmark and MinIO verification · November 30, 2026

- All 340 Python tests passed in the managed local environment. The PostgreSQL 17 disposable stack migrated to `0009_private_importer`. Migration 0008 handles the constraint names found on both a fresh schema and a downgraded schema.
- The Docker MinIO smoke initialized all five private buckets and verified versioning. The protected import test passed against the initial MinIO server with an actual interrupted write, retry, replay and CLI invocation. It checked encryption and byte integrity for exact versions, PostgreSQL role denials, separate MinIO credentials and anonymous denial.
- The existing `recursion-validation` SeaweedFS endpoint returned zero versions and zero delete markers across its five buckets. Its PostgreSQL database had no artifact or benchmark object catalogs.
- All seven live PostgreSQL SQL suites passed against migration head, covering scope and permissions, frozen inputs, job leasing, knowledge invariants, budget and reporting, and gateway identity. The M4 fixture now supplies required outbox lifecycle fields and its negative assertions preserve failures. M5 checks vault schema access separately from privileged trigger inspection. M6 provisions a valid frozen corpus and benchmark before creating its protocol.
- The initial MinIO restart preserved all 12 test versions and their AES256 read-back status. A digest covering every key, version ID and object checksum matched before and after restart.
- The screen-reader harness verified keyboard focus on the bearer-token field and the sample trajectory table. Orca's Chromium diagnostics identified the token field and its accessible label. The isolated desktop did not emit speech for the three UI targets, so spoken screen-reader verification remains open. [Orca workflow](tests/e2e/orca_workflow.cjs)
- The pinned MinIO October security release built and started as a non-root container. The disposable PostgreSQL and MinIO suite passed again on the final image. All six encrypted benchmark object versions had identical keys, version IDs and SHA-256 values after restart.
- Replaced the running validation stack's empty SeaweedFS endpoint with that MinIO image. The live initializer verified all five private versioned buckets. The old volume mounted read-only after cutover. The API at port 8001 returned ready, and the API, PostgreSQL, OpenSearch and MinIO containers all reported healthy.

## Second audit pre-live remediation · December 3, 2026

**NOT_READY_FOR_LIVE_VALIDATION**

- Added enforced model output caps, versioned transport receipts and persisted known-429 retries. Added frozen eligibility to development candidate selection and stored active-round inputs for deterministic research replay.
- Added BM25 knowledge search without hosted credentials, explicit no-signal handling for local semantic requests, and scoped knowledge and draft worker launch settings.
- Added bounded holdout release claims and protected paired confirmation evidence on constraint failure. Reports state outcome reason, evaluation stage, available sample counts and baseline or candidate recommendation. Draft pause/resume uses scoped idempotency receipts and a control version.
- Wired the source-built web overlay, kept cached assets opt-in and bounded local proxy requests. npm registry access was authorized and attempted. The configured proxy refused the connection, so the frontend lockfile and stock frontend checks remain blocked.
- Passed 517 offline Python cases and OpenAPI snapshot equality, strict cached TypeScript over 52 source files, proxy syntax, Compose parse checks and Alembic rendering through `0043_draft_control_receipts`. No live services, database migrations, LLM/embedding requests, browser checks, commits or pushes were performed.
- Remaining code includes exact storage release authorization, scoped agent evidence tools, quota period and hosted retry parity, cumulative research limits, full report provenance and certification of worker and artifact recovery. See the [changed files](docs/audit/pre-live/09_changed_files.md), [ticket matrix](docs/audit/pre-live/04_remediation_matrix.tsv) and [reserved live steps](docs/audit/pre-live/10_live_pending.md).
