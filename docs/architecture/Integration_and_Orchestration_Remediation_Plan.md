# Integration and orchestration remediation plan

Status — durable workflow code and the listed UI corrections are implemented. Service-backed acceptance, representative retrieval measurements and rendered browser verification remain open. [Current progress](../../progress.md#v1-durable-workflow-and-ui-issue-list)

## Intended result

A user signs in locally, creates a project, uploads supported documents, freezes exact source revisions, imports a benchmark, creates a protocol and submits a natural-language objective. The application persists every accepted operation. Workers build searchable knowledge, propose bounded experiments, obtain independent evaluation and decide whether to continue. Restarting an API or worker preserves completed work and exposes recoverable failures. Reports identify the evidence, configuration and costs behind the result.

The immediate scope fixes the six findings recorded in progress.md. The broader product roadmap continues to govern additional document parsers and research domains. Current document ingestion supports UTF-8 text and Markdown. Additional formats need their own parser selection, limits and acceptance work.

## Constraints and design choices

- Use PostgreSQL for authoritative state and existing job leases, MinIO for exact versioned objects, OpenSearch for derived indexes, and LiteLLM for provider routing.
- Keep the embedding route in environment configuration and require 1536 values from the actual provider response.
- Retain the user's current local sign-in decision. AWS and OIDC remain deferred.
- Reuse existing repository adapters, gateway accounting, scoped roles and evaluator isolation. Introduce dependencies or change a technology's default role only after user confirmation.
- Prefer short transactions, explicit lifecycle states and bounded work. Add tables or abstractions only for demonstrated persistence or recovery requirements.
- Treat timing targets, concurrency and quality thresholds as measurements to establish. Passing mocked tests does not close a live acceptance gate.

## Execution order and dependencies

| Phase | Deliverable | Depends on | Completion evidence |
| --- | --- | --- | --- |
| 0 | Reproducible baseline and live environment diagnosis | Existing source | Recorded versions, migration head, service access |
| 1 | Durable browser benchmark workflow | 0 | Upload through protocol creation survives restart |
| 2 | Recoverable asynchronous knowledge builds | Existing leases and content catalog | Duplicate requests, crashes and lost leases exercised |
| 3 | Embedding quota and spend accounting | 2 dispatch identity | Charged and uncertain calls reconcile correctly |
| 4 | Short content transactions and bounded reads | 1 catalog contracts | Concurrent uploads and pagination verified |
| 5 | Iterative research orchestration | 1, 3, durable evaluation | Multiple rounds recover and stop correctly |
| 6 | Measured retrieval improvement | 2, 3 | Reproducible quality, latency and cost comparison |
| 7 | Full application acceptance | 1–6 | Browser journey and recovery checks on real services |

Implement in small reviewable changes. Phase 4 may follow phase 1 before the indexing work if lock contention obstructs live validation. Phase 5 must use the accounting and durable evaluation contracts established earlier.

## Phase 0 — establish the baseline

1. Record the current working-tree changes and migration head. Preserve existing local changes.
2. Read planning.md, progress.md and the feature contract together. Label historical completion notes so they cannot override current open findings.
3. Verify available Docker contexts, engine access, running services and installed dependencies without displaying secrets.
4. Diagnose the actual Docker startup or permission failure. Avoid image deletion, volume deletion or permission resets as a troubleshooting shortcut.
5. Render Compose, inspect scoped identities and verify required configuration names. Record missing settings without copying secret values.
6. Run focused existing tests for the components being changed. Record skips separately from passes.
7. When the engine becomes available, run empty-database upgrade and upgrade from the previously deployed revision. Verify source/corpus creation against real PostgreSQL constraints and MinIO versions.

Exit criteria — reproducible commands and explicit live-service status. Development may continue while an external environment blocker exists, but live acceptance stays open.

## Phase 1 — complete the durable browser workflow

### Map each normal entry point

Inspect dataset upload, dataset listing/version lookup, protocol creation/listing/lookup, development preview, campaign creation, project updates and report navigation in src/research/api/app.py. Identify every dependency on the in-memory project resolver. Produce a route checklist showing durable implementation, authorization and frontend caller.

Keep existing request and response shapes where possible. Route durable projects through persisted membership and project state. A missing durable record must not fall back to an unrelated in-memory record. Recheck write authority inside each committing transaction.

### Dataset import

1. Reuse the existing benchmark importer and evaluator-owned object handling. Trace which identity can read query and relevance data before adding a public API adapter.
2. Validate upload size, syntax, question IDs, split names, referenced corpus document IDs and required split coverage.
3. Persist an import request and its immutable input reference with an actor-scoped idempotency key.
4. Queue import work using the existing PostgreSQL job mechanism where processing exceeds a short request.
5. Have the importer publish dataset versions only when every required object and manifest is registered and verified.
6. Return an operation identifier immediately for queued work. Expose pending, processing, ready and failed status with a safe actionable error.
7. Make retries reuse the same request. A reused key with a changed payload returns conflict. Two workers must not publish duplicate versions.
8. Expose sanitized dataset metadata through the API. Preserve evaluator-only relevance data and existing holdout restrictions.

### Protocol creation and campaign handoff

1. Resolve the selected dataset version and corpus through scoped database keys.
2. Require a ready, frozen dataset and valid metric, cutoff, operator and experiment configuration.
3. Reuse canonical fingerprinting to pin the protocol and all inputs.
4. Persist protocol creation and replay identity atomically. Concurrent equivalent requests must resolve consistently.
5. Make the normal protocol list and detail routes read PostgreSQL.
6. Verify the campaign creation form receives the newly created protocol without manual database seeding.
7. Trace development preview and candidate proposal through durable inputs. Fix any remaining in-memory dependency before marking this journey complete.
8. Update browser cache invalidation, loading states, errors and refresh behavior.

### Acceptance

- Create a project, upload two source revisions and freeze the earlier one.
- Import a benchmark referencing that corpus, create a protocol and create a campaign.
- Restart the API after each accepted write and verify discovery and exact versions.
- Reject cross-project references, missing membership, viewer writes and archived-project mutations.
- Interrupt import after object write and before database publication. Retry and verify a single visible dataset version.
- Check scoped credentials cannot read protected benchmark labels.

Primary files — api/app.py, api/durable_content.py, api/durable_reports.py, existing benchmark importer modules, migrations, browser API client and benchmark/campaign screens.

## Phase 2 — make knowledge builds asynchronous and recoverable

### Durable operation identity

Use workspace, project, frozen corpus identity and complete build fingerprint as the deduplication identity. Include model route, dimension, parser/chunker configuration, vector mapping and retrieval-index settings that affect stored content. Reuse ar.search_builds where its existing constraints fit.

Reserve the build and enqueue its job in one transaction before any embedding request. Concurrent callers receive the same operation. A ready matching build returns immediately. Define explicit retry behavior for failed or cancelled builds.

### API and browser

1. Change build submission to return 202 with operation/build ID and state for unfinished work.
2. Add a scoped status read that reports processed documents/chunks, last update and safe failure reason.
3. Keep ready builds returning a stable result. Update OpenAPI and client contracts together.
4. Replace the two-minute waiting request with bounded status polling. Resume status after refresh or navigation.
5. Display the selected corpus and source revisions. Prevent stale results from appearing under a different selection.

### Worker execution

1. Claim using the existing lease and fencing mechanism. Verify it supports a project-level build without a campaign.
2. Read exact MinIO objects and validate checksums and sizes.
3. Chunk deterministically and embed bounded batches. Make batch sizing explicit and validate token/input limits for the configured provider.
4. Persist completed batch progress or reusable vector artifact references when required to avoid paying for an entire corpus again after restart.
5. Renew the lease independently of slow provider calls. A worker that loses its fence cannot publish readiness.
6. Write into a generation-specific index. Check every bulk item and the final refresh and expected chunk count.
7. Publish the ready generation with the current fence in one transaction.
8. Continue serving the previously ready compatible generation while a replacement is being built, where the user's selected corpus and model policy allow it.

### Failure and cleanup

Record index ownership before creating external state. A recovery worker must distinguish an incomplete index, a complete unpublished index and a published index.

If the database acknowledgement is lost, query authoritative state before deleting or repeating work. A stale worker must never delete a generation that another worker published. Reconciliation should clean confirmed abandoned generations and report cleanup failures. Use bounded retention and explicit references before removing older indexes or vector artifacts.

Acceptance — simultaneous submissions, worker termination during each stage, database outage after indexing, provider timeout, bulk failure, expired fence and refresh during progress. Verify one published generation and no search against partial data.

## Phase 3 — put embeddings through shared provider controls

1. Review ModelGateway's request, result, operation and quota contracts for embedding support.
2. Add an embedding operation to that gateway using the existing route configuration and accounting representation.
3. Resolve provider/model and optional endpoint/key from environment configuration. Keep credentials out of persisted fingerprints and diagnostics.
4. Use a stable operation ID for each build batch and a separate scoped identity for query embedding operations.
5. Reserve estimated tokens, request quota and spend before dispatch. Reconcile actual usage and pricing after the response.
6. Validate response cardinality, input-index correspondence, finite numeric values and exactly 1536 dimensions before publication.
7. Persist confirmed results so recovery can reuse them. Handle an unknown dispatch outcome explicitly instead of blindly retrying a potentially charged request.
8. Honor provider throttling with bounded retries and delay metadata. Separate retryable rate limits from invalid model configuration and invalid vectors.
9. Require a rate card or explicitly configured free route. Unknown costs remain visible.
10. Show indexing usage and query usage at their appropriate project/operation scope.

Acceptance — exhausted budget blocks dispatch, provider throttling does not spin, response reordering is handled, malformed vectors fail, retries do not duplicate ledger settlement, and route credentials are absent from logs and responses.

## Phase 4 — shorten content transactions and bound catalog reads

### Upload and freeze transactions

The current project lock covers MinIO calls. Split the work into authorization/preparation, external object write, and a short committing transaction.

1. Authorize the scope and validate the request before external I/O.
2. Compute content identity and check for a committed replay.
3. Write the content-addressed object and capture its exact version.
4. Start a short transaction, recheck membership and active project state, then claim the request key.
5. Allocate revisions using a source-level lock or another existing serialization primitive scoped to that source.
6. Register the artifact, source version and replay result together.
7. On a concurrent winner, verify the payload and return the winning result.
8. Treat an object without committed metadata as an orphan eligible for later reconciliation. Never delete a shared content-addressed object immediately after rollback.

For corpus freeze, collect exact ready revisions, compute and write the manifest, then revalidate references and permissions before committing the draft, members and frozen transition together. Preserve canonical ordering and enforce byte and document limits.

### Pagination

Move filtering, stable ordering and limit-plus-one pagination into SQL for sources, revision history, corpora, datasets and protocols. Bind cursor values to the requested scope and sort order. Fetch corpus documents for the returned page only. Add indexes after inspecting query plans against representative data.

Keep existing response shapes. Preserve meaningful errors for invalid cursors and test concurrent inserts between page requests.

Acceptance — slow MinIO upload does not block unrelated source uploads in the same project, simultaneous revisions receive unique sequential numbers, replays survive restart, and catalog query memory/latency scale with page size.

## Phase 5 — implement bounded iterative orchestration

### Persist the research round

Extend the existing task and campaign persistence with only the missing round identity, parent-task references, phase, accepted plan and stop reason. Keep model outputs, task completion and evaluated evidence versioned.

First recover through existing persisted task/campaign state. If full LangGraph checkpoint persistence requires a new package, prepare its integration and request confirmation before adding the dependency. Avoid building a second generic checkpoint framework.

### Round lifecycle

1. Interpret the natural-language objective into a structured plan with measurable criteria and explicit assumptions.
2. Resolve available evidence and supported tools for the current project and domain.
3. Estimate required work and admit a bounded set of tasks against remaining cost, token, tool and experiment budgets.
4. Dispatch independent specialists in parallel using provider quota and task limits.
5. Persist findings and their source references. Dependent tasks consume completed predecessor outputs.
6. Validate candidate configurations through the registered operator's schema.
7. Run eligible experiments through the durable execution worker and obtain evaluator results.
8. Supply development and permitted validation evidence to the next planning round.
9. Decide to continue, request clarification, pause for budget, or finish with an explicit stop reason.
10. Reserve final holdout confirmation for the existing sealed decision path.

### Dynamic sub-agents

A specialist may request a child task with objective, required tools, expected output and reason. The scheduler validates scope, depth, total task count, remaining budget and duplicate work before admitting it. Persist parent/child relationships. Reject unbounded recursion and unsupported capabilities with a visible reason.

Use structured task inputs and finding references for communication. Persist decisions before dispatch. Reuse matching completed tasks where evidence and configuration identity still match.

### Stopping and recovery

Define explicit limits for rounds, depth, concurrency, experiments, elapsed time and cost. Stop when the target is met, evidence is insufficient, no candidate improves by the configured threshold, work repeats, the user cancels, or resources are exhausted.

Pause stops new dispatch and lets existing operations settle or reconcile. Resume reuses persisted outcomes. Cancellation invalidates future publication authority where necessary while preserving audit and usage records.

Acceptance — a second round uses first-round evidence, child tasks are bounded, duplicate delivery does not rerun completed work, restart resumes the accepted plan, cancellation prevents new dispatch, and repeated/no-improvement proposals terminate.

## Phase 6 — establish retrieval quality before tuning

Build a small representative evaluation set with exact corpus versions and known relevant source passages. Include terminology queries, paraphrases, exact identifiers, long documents, repeated passages and queries with no relevant answer. Separate development tuning from final evaluation.

Compare current BM25, vector retrieval and a hybrid reciprocal-rank-fusion variant using the same corpus and evaluation inputs. Record Recall@k, MRR or nDCG, unique-document coverage, latency, embedding usage, index size and build duration.

Test a small declared grid of chunk sizes/overlap and candidate counts. Change one parameter group at a time. Examine misses manually before expanding the grid. Select a configuration from measured quality/cost tradeoffs and document its limitations. Treat 1536 dimensions as the user's configured requirement, not evidence of retrieval quality.

Expose a new retrieval mode only after configuration validation, scoped filtering, deterministic tie handling and no-hit behavior are tested. Ask before changing an established default role or technology choice.

## Phase 7 — live acceptance and rollout

Run through the normal browser entry points using local sign-in and dedicated scoped service identities.

1. Apply migrations to a disposable database and an existing installation copy.
2. Upload supported documents and a second revision, freeze the first revision, then restart the API.
3. Import a benchmark, create its protocol and submit a natural-language campaign.
4. Build the knowledge index, refresh the browser during indexing and search a known passage.
5. Run multiple research rounds and obtain a completed or explicitly inconclusive report.
6. Restart workers during import, embedding, experiment execution and report publication.
7. Exercise provider rate limits and object/search/database outages, then restore service.
8. Verify viewer/read-only behavior, removed membership, cross-workspace denial and protected-label isolation.
9. Confirm original source versions, model/configuration identity, evaluation inputs and costs appear in provenance.
10. Record observed failures and performance. Fix reproducible defects before declaring the affected gate complete.

Preserve existing data during rollout. Schema changes should be additive where feasible. If rollback cannot safely reverse published data, document a forward-repair procedure and verify it on a copy.

## Review and completion discipline

### UI consistency findings and implementation work

This table records the original UI issue list. Each entry has a code correction in the current implementation. The rebuilt React bundle covered the primary behavior in simulated DOM checks. Rendered layout, responsive behavior and assistive technology still require browser inspection.

| Priority | Observed inconsistency | Required change | Verification |
| --- | --- | --- | --- |
| High | ProjectScreen hides Benchmarks and Reports for durable projects. A URL selecting either displays Campaigns without changing the URL. | Restore sections as their durable reads and writes become available. Until then, show an explicit unavailable state or normalize the route. Keep tab, URL and panel aligned. | Direct links, refresh and browser Back/Forward show the expected panel in both project modes. |
| High | SourcesTab permits uploads unconditionally when semanticSearch is absent, including development viewers and archived projects. The durable branch checks roles. | Use the same role and project-status predicate for uploads and revisions in both modes. Derive permissions from data rather than the presence of a React element. | Owner/developer/viewer crossed with active/archived project states. Unauthorized writes remain rejected by the API. |
| High | CampaignsTab presents its creation form without a role or archived-project guard. ProjectScreen does not pass archived state to it. | Apply the common permission predicate to campaign creation and display why creation is unavailable where useful. | Viewer and archived-project screens cannot submit creation. Membership changes invalidate permission-dependent UI. |
| High | Durable campaign detail collapses to a pending/ended notice while development campaigns show commands, experiments and activity. | Wire durable status, experiment and command endpoints into the existing components as backend support lands. Show the actual phase and last update. | Queue, run, wait, pause, failure, cancellation and completion each show accurate status and available actions. |
| Medium | Knowledge search accepts a query before a ready index exists, leading to a generic 404. Build state disappears on reload. | Use the durable build status endpoint to distinguish unconfigured, unbuilt, building, failed and ready. Enable search against an identified ready generation. | First-use journey, refresh during indexing, provider failure and successful recovery. |
| Medium | Search results remain visible when query text changes. An automatically changed corpus selection can also retain results from the previous selection. | Associate results with submitted query, corpus and build ID. Reset or explicitly label previous results when the active context changes. | Edit a query, refresh corpus options and change projects while a request is pending. Old results never appear attributed to the new context. |
| Medium | Settings says membership management has no API endpoints, although membership routes exist in app.py. It also mixes current behavior with deferred production implementation details. | Replace stale claims with current user-facing capabilities. Verify which membership operations support durable projects before exposing controls. | Compare visible copy to actual routes and supported project modes. |
| Low | Project status always uses a positive chip, including archived projects. New semantic search success/empty states use plain paragraphs while other search states use status announcements. | Map archived status to a neutral style and apply consistent accessible loading, success, empty and error states. | Screen-reader announcements and light/dark status contrast checks. |

Implement permission, stale-copy and URL corrections alongside phase 1. Implement indexing-state UI alongside phase 2. Implement durable research progress alongside phase 5. Avoid a separate visual redesign while correcting these behaviors.

Use a shared screen-state checklist for each affected page:

1. Initial loading and background refresh.
2. Empty data with a permitted next action.
3. Missing permission, archived project and unavailable capability.
4. Validation failure with preserved form input.
5. Network failure with a bounded retry and accurate operation status.
6. Mutation in progress, success and replay after refresh.
7. Workspace/project switching and expired session.
8. Keyboard focus, labels, status announcements and Back/Forward navigation.

Run browser acceptance at narrow mobile, tablet and desktop widths in both themes. Inspect long filenames, long objectives, UUIDs and excerpts for overflow. Verify focus returns sensibly after forms close and tab navigation works by keyboard. Record actual screenshots and observed failures when the application is running. These visual checks are pending.

Each change includes its normal entry point, schema/permission implications, replay and concurrency behavior, focused regression checks and documentation update. Regenerate OpenAPI whenever the public contract changes.

Tests should cover behavior and failure boundaries. Use real PostgreSQL for constraints, RLS, transactions and concurrency; real MinIO for versioned object contracts; and real OpenSearch for mappings, bulk responses and search. Mocked provider responses are appropriate for deterministic error cases. A configured live model run is required to establish provider compatibility and retrieval quality.

Update planning.md with the next executable phase, research.md with measured decisions and progress.md with implemented versus live-verified status. Do not report all coding complete while a normal user path still depends on development memory state.

The plan is complete when all seven phase gates have evidence, outstanding issues are explicitly listed, and the complete user journey runs after API and worker restarts. OIDC and AWS deployment retain their separately deferred status.
