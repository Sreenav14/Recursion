

## Step 1 verification

Targeted API and persistence checks and frontend type checking passed with stubbed model completions.

The existing supervisor brought up the API and UI against `recursion-db-rehearsal-071-087` on port `60485`. One pending automatic start was revoked, and its existing plan displayed the cancellation. The browser saved and reloaded one synthetic objective as pending (`a03ce0bd-538d-55f6-ae9e-43afc000352c`). PostgreSQL confirmed the new draft, all 51 prior plans, 35 runs, zero pending automatic starts, and unchanged job counts.

Live interpretation remains blocked. The UI disables interpretation because the configured planner is metered and this deployment has no active interpretation-only spending approval. A saved LLM interpretation still needs end-to-end verification.

## Fix 1 startup verification

`research dev down` stopped the app and workers while keeping infrastructure running. `research dev up --local-sign-in --detach` restarted the same components. `research dev status` reported API live and ready HTTP 200 on port 18000, Vite HTTP 200 on port 5175, and all four workers running on the selected primary at port 60485 and revision `0106_python_active_owner`.

After restart, the authenticated API returned HTTP 200 for the project list, saved plans, and a saved-plan detail. Chrome displayed the existing `Testing_1` project and reloaded its saved plan, including the previously canceled automatic start. PostgreSQL showed unchanged role and grant fingerprints, 35 projects, 52 plans, 35 runs, all six historical fences, unchanged job counts, and zero pending automatic starts.

## Fix 2 verification

Two separately approved calls were initiated from the normal Interpret objective control. The first returned an invalid constraint quote error. The browser timed out during the second attempt. Both one-use approvals were consumed. A replayable provider response was not found in local artifacts, so successful live result display remains unverified.

The focused backend tests cover exact-request admission, single use, formatted quotes, rejection of invented constraints, and no research start. The web tests cover the normal preview screen and an interpretation-specific browser deadline. PostgreSQL retained 52 plans, 35 runs, unchanged job counts, and zero pending automatic starts.

## Fix 4 verification

Read revision 2 of the existing persistent-agent memory architecture plan from PostgreSQL. The checkpointed research path produced one planner request and one specialist request with stub responses. Both messages contained the saved understanding, including two quoted constraints and four success criteria. The specialist used the saved criteria instead of the stub planner's criteria. The plan had no research run. All 25 focused tests passed. No interpretation, provider call or research run was started.

In the approval follow-up, 39 backend checks passed, including the normal UI payload through the primary middleware with a stubbed catalog. All 81 frontend tests in the research workspace and API client suites passed using TypeScript transpilation after the sandbox blocked the esbuild subprocess. Frontend type checking passed. No live approval or paid research was initiated.

Paused plan `19260014-78e2-5200-b996-0be4d1ffe3b9` at control revision 1. Both original jobs remain queued at attempt zero without leases, and the approval and zero-call count were verified in PostgreSQL. The discovery and criteria changes passed 68 focused tests, and migration `0107_shared_research_scopes` rendered as offline SQL. Docker Desktop denied engine access before the live migration rehearsal could run. The live worker was left running on the prior code and the run remains paused pending live verification.

## Live recovery and limited investigation · 2026-12-11

The selected container was stopped. Docker reassigned its loopback port to 62181. Only the selected primary was used. The private pre-upgrade pg_dump was read through pg_restore to a null sink (1,521,784 bytes, SHA-256 c5696ea70fd64955933ff60c882e5ea21ebd05a5b3f5ad5c53702129ba342480). No restore database was created. CLI rollback rehearsals preceded both 0107 and 0108. The final supervisor status showed API live and ready 200, web 200, healthy MinIO and OpenSearch, and all four workers running.

Revision 2 resumed via the normal command API at control revision 1. Original investigation and criteria jobs each transitioned queued → running → succeeded once. No model calls, no matching prior outcomes, four saved criteria. All six historical job fences remained cancelled. Revision 3 changed work limits, retained identical understanding and used two Luna calls with 2,032 and 2,402 reported tokens against 8,000 estimated tokens and zero follow-ups. One specialist, two unverified hypotheses, no external sources or experiments. Both outbox records published once and matched consumer commits on partition 0 at offsets 20 and 21. Restart retained four completed jobs, one attempt each, and two calls. Existing evidence was preserved.

Final local verification passed 1,209 backend tests, 211 web tests, production build and Alembic upgrade and downgrade rendering through 0104. Vite warned about large chunks. The isolated child cleanup test passed in python:3.13.18-slim. GitHub Actions run 48713284878 at 17ad3ff failed Python with three failures and seven errors. The full Linux workflow awaits a new run.

### Changed files by local commit
- 51dbdf4 Recover active project polling and Kafka routing and review saved objective criteria

migrations/versions/0107_shared_research_scopes.py
migrations/versions/0108_research_schema_usage.py
src/research/api/primary_app.py
src/research/development/primary_profile.py
src/research/persistence/research_kafka.py
src/research/persistence/research_notifications.py
src/research/persistence/research_runs.py
src/research/persistence/research_worker_scopes.py
tests/unit/test_primary_evaluator_schema.py
tests/unit/test_regular_workflow_routes.py
tests/unit/test_repository_fixture_runs.py
tests/unit/test_research_kafka.py
tests/unit/test_research_worker_scopes.py
workers/api/main.py
- 8035570 Restore API snapshot and repair portable worker and repository checks

.github/workflows/offline-verification.yaml
docs/api/openapi.json
src/research/development/supervisor.py
tests/unit/test_numeric_import_handoff.py
tests/unit/test_python_storage_live.py
- 773f0e0 Distinguish offline checks from specialist research and scope report caveats

apps/web/src/screens/research/ObjectiveRunViews.tsx
apps/web/src/screens/research/ResearchWorkspace.test.tsx
apps/web/src/screens/research/ResearchWorkspace.tsx
src/research/orchestration/objective_research.py
tests/unit/test_objective_research.py

The documentation commit updates planning.md, research.md and progress.md and restores docs/architecture/Research_V1_Implementation_Plan.md, docs/architecture/Research_V1_Feature_and_Codebase_Specification.md and docs/database/Research_V1_Complete_Data_Architecture.md.

## Source reading, startup and intake follow-up · 2026-12-11

Live verification after canonical restart showed both research capabilities ready in Testing_1 and matching fresh health timestamps across seven active projects. Six historical fences remained intact. The revision 3 report matched the plan digest with two unverified proposals and zero public sources. Model ledger remained at two calls and 4,434 tokens, with no additional provider use. Direct reader probes were separate from the persisted investigation.

Local checks passed 1,212 backend and 212 frontend tests and the production build. Initial compressed JavaScript dropped from 193.79 kB to 142.62 kB. Opening the research screen loads another 53.44 kB. The new plan fields were exercised with controlled responses only. The live evaluation, import and sandbox gates remain open. No new numeric workspace was authorized.

Changed files by local commit follow. Documentation updates are in README.md, planning.md, research.md and progress.md.
- d164b0a Verify shared research readiness and reduce idle database work

src/research/development/commands.py
src/research/development/primary_runtime.py
src/research/persistence/research_kafka.py
src/research/persistence/worker_health.py
tests/unit/test_dev_environment.py
tests/unit/test_pre_live_recovery.py
workers/api/main.py
- 64b53fc Collect bounded public passages and preserve competing investigation proposals

src/research/knowledge/public_references.py
src/research/orchestration/objective_research.py
tests/unit/test_objective_research.py
- 2abe3f3 Simplify objective intake, disclose source gaps and load research on demand

apps/web/src/App.tsx
apps/web/src/screens/research/ObjectiveRunViews.tsx
apps/web/src/screens/research/ResearchScreen.test.tsx
apps/web/src/screens/research/ResearchScreen.tsx
apps/web/src/screens/research/ResearchWorkspace.tsx

## Step 1 · Requirement discovery before approval

56 focused backend tests and 97 frontend tests passed. Production build and OpenAPI snapshot validation passed. Tests used controlled provider responses for empty and populated lists, tampered receipts, invalid permissions, saved plan display and planner/specialist reuse. After canonical restart the live API advertised needs and returned Testing_1 revisions 2 and 3 with the completed investigation and four original criteria. No new provider call, research approval, acquisition or execution. Live quality of the new model output remains unverified. M1 and M2 live gates remain open.

Files in this change
- apps/web/src/lib/research.ts
- apps/web/src/screens/research/ObjectivePreview.tsx
- apps/web/src/screens/research/ResearchScreen.test.tsx
- apps/web/src/screens/research/ResearchWorkspace.test.tsx
- apps/web/src/screens/research/ResearchWorkspace.tsx
- docs/api/openapi.json
- planning.md
- research.md
- progress.md
- src/research/kernel/research_contracts.py
- src/research/orchestration/objective_plan.py
- src/research/orchestration/objective_research.py
- tests/unit/test_objective_preview_api.py
- tests/unit/test_objective_research.py

### December 11 — Reviewed resource acquisition

Implemented project-first candidate matching, checkpoint reuse, version checks, approved public fallback and per-need source display. Required gaps keep the investigation incomplete. The live checks used standalone acquisition with synthetic needs and real HTTPS reads, with no provider calls or workspace permission changes. PostgreSQL discovery worked without URLs. Explicit arXiv and PostgreSQL passages matched. Redis remained unresolved.

Passed 1,221 backend tests, 213 web tests and the production web build. No jobs were active before the canonical restart. Authenticated API checks showed public references enabled and both objective worker readiness flags true. M1 and M2 live gates remain open. M3 still needs an authorized study and separate registration and missing-input recovery validation.

- apps/web/src/screens/research/ObjectiveRunViews.tsx
- apps/web/src/screens/research/ResearchWorkspace.test.tsx
- src/research/knowledge/public_references.py
- src/research/knowledge/requirement_evidence.py
- src/research/orchestration/objective_research.py
- src/research/persistence/research_runs.py
- tests/unit/test_objective_research.py
- tests/unit/test_requirement_evidence.py
- planning.md
- progress.md
- research.md

### December 11 — Permanent reference registration

Enabled the owner-approved SJ_Test document namespace. Verified MinIO versioned writes and reads, OpenSearch ingest and query, refusal of cross-role writes and historical namespace access. A separate rollback-only Testing_1 probe used an approved live PostgreSQL documentation excerpt, a controlled receipt, in-memory objects, the actual PostgreSQL catalog, knowledge job and a temporary OpenSearch generation. Duplicate replay required no second object write. The job reached ready and scoped search returned its exact version. Removed the test generation and rolled back the database changes. After restart the API reported storage enabled and the knowledge worker had a current ready heartbeat.

Final regression passed 1,225 backend tests, 213 web tests and the web production build. Regenerated the OpenAPI snapshot. A keyboard shortcut test failed on the first run and passed in both subsequent full web runs. No Luna calls or permission changes for datasets, models or sandbox. M1 and M2 live gates remain open alongside M3. A permanently saved live study and later reuse by Luna remain untested.

- apps/web/src/api/client.ts
- apps/web/src/lib/research.ts
- apps/web/src/screens/research/ResearchScreen.tsx
- apps/web/src/screens/research/ResearchWorkspace.test.tsx
- apps/web/src/screens/research/ResearchWorkspace.tsx
- docs/api/openapi.json
- src/research/api/app.py
- src/research/api/durable_content.py
- src/research/api/primary_app.py
- src/research/api/reference_library.py
- src/research/development/primary_profile.py
- src/research/development/primary_runtime.py
- src/research/kernel/research_contracts.py
- src/research/persistence/research_runs.py
- tests/unit/test_regular_workflow_routes.py
- tests/unit/test_reference_library.py
- workers/api/main.py
- planning.md
- research.md
- progress.md

### December 11 — Approved numeric dataset acquisition

Added SJ_Test to the local import-only list with explicit owner approval. After restart the Testing_1 API reported a ready importer and skipped public dataset discovery for its current exploratory study. The eligible workflow still attaches one exact version to a new plan and requests fresh independent review. No sandbox or provider grants changed.

Live bounded NOAA downloads yielded 359 CO and 800 CO2 training rows, each with 12 separate development targets. A rollback-only database probe queued each source and verified reuse for a second plan without another read. A separate rollback probe used two temporary in-memory stores, the real importer database role and required staging lifecycle. Both datasets froze and replayed successfully. No test datasets remained. Permanent MinIO dataset publication and model execution were not exercised. M1 and M2 acceptance gates remain open during M3 work.

Passed 1,230 backend tests and 214 web tests. An intermittent global shortcut failure was addressed separately in e4a208f by binding the listener before paint in apps/web/src/components/AppShell.tsx. The original shortcut contract passed on the full rerun.

- apps/web/src/screens/research/PublicDatasetSetup.tsx
- apps/web/src/screens/research/ResearchWorkspace.test.tsx
- apps/web/src/screens/research/ResearchWorkspace.tsx
- src/research/api/app.py
- src/research/api/durable_content.py
- src/research/evaluation/noaa_monthly_co.py
- src/research/evaluation/dataset_discovery.py
- tests/unit/test_dataset_discovery.py
- planning.md
- research.md
- progress.md

### December 11 — Movie recommendation preview and dataset check

One newly approved metered Luna preview returned HTTP 200 and a signed interpretation using 1,104 prompt and 1,137 completion tokens. It requested one clarification and identified comparable movie recommendation data and baseline results as required. Before the adapter change, the selector returned no source for the draft. A scoped read found zero frozen dataset versions in Testing_1. No plan, import or experiment was submitted. This verifies interpretation only. The earlier root validation error was not specific enough to prove which cross-field rule failed.

### December 11 — Parallel project and recovery checks

The signed-in local API returned true for numeric import availability and false for automatic acquisition on the unrelated current Testing_1 plan. The selected primary reports schema 0108. The API, web app, four workers, object storage and search were healthy after the restart. The supervisor had lost live process records. Status now only reads them, and a startup port conflict preserves them.

A real authorized MovieLens download yielded 4,429 training ratings and 20 development cases within the evaluator budget. Explicit simulation yielded 4,000 and 55. Scoped PostgreSQL queue reuse, registration, freeze and replay passed with rollback-only transactions and separate temporary in-memory feature and case stores. Zero project test imports remained. No permanent MovieLens publication, MinIO worker handoff, model call or sandbox run occurred during this pass.

Full offline suites passed with 1,257 backend and 217 web tests. Production web build passed. The subsequent supervisor change passed 20 focused checks. Broker failure and lost acknowledgment tests used mocks. M1 and M2 live acceptance remain open. Further M3 work includes live worker publication, approved ranking baselines and runtime enrollment, general debugging, semantic disagreements and evidence-led revisions.

Changed files by local commit

- 8425fba `src/research/knowledge/requirement_evidence.py` `src/research/orchestration/objective_research.py` `src/research/persistence/research_runs.py` `tests/unit/test_analysis_output_budget.py` `tests/unit/test_requirement_evidence.py`
- bfefac5 `src/research/api/app.py` `src/research/api/objective_report.py` `tests/unit/test_objective_report.py`
- e400929 `apps/web/src/screens/research/PublicDatasetSetup.tsx` `apps/web/src/screens/research/ResearchWorkspace.tsx` `src/research/api/app.py` `src/research/api/durable_content.py` `src/research/development/primary_runtime.py` `src/research/evaluation/dataset_discovery.py` `src/research/evaluation/movie_ranking.py` `src/research/evaluation/noaa_monthly_co.py` `src/research/evaluation/noaa_monthly_co2.py` `src/research/knowledge/public_references.py` `tests/unit/test_movie_ranking.py` `tests/unit/test_python_evaluation_api_gate.py`
- 0c7628a `tests/unit/test_research_notification_recovery.py`
- 5a9d371 `apps/web/src/screens/research/ResearchWorkPanels.test.tsx` `apps/web/src/screens/research/ResearchWorkPanels.tsx` `src/research/api/objective_report.py` `tests/unit/test_objective_report.py`
- f47739a `src/research/development/python_baseline_setup.py` `src/research/persistence/python_evaluation_packages.py` `src/research/persistence/research_intake.py` `tests/unit/test_clarified_metric.py`
- 90f6403 `src/research/development/commands.py` `tests/unit/test_supervisor_state_guard.py`

### December 12 — Shared memory and warm workspace

Offline suite passed 1,270 tests. Frontend passed 221 tests across 29 files after restoring direct sign-out access and focusing the missing-route heading on layout. TypeScript and Vite production build passed. Local browser checks at 1360 and 390 pixels covered Home, setup and seven study tabs. No paid run, new dataset publication or sandbox execution. Live acceptance remains open. Scoped lint review flagged import ordering, dict construction and an existing broad exception.

- 3eb153d `src/research/api/objective_report.py` `src/research/orchestration/objective_research.py` `src/research/orchestration/study_memory.py` `src/research/persistence/research_runs.py` `tests/unit/test_study_memory.py`
- fb3f9ab `apps/web/index.html` `apps/web/src/App.tsx` `apps/web/src/components/AppShell.tsx` `apps/web/src/components/ui/AgentFace.tsx` `apps/web/src/components/ui/BrandMark.tsx` `apps/web/src/components/ui/Button.tsx` `apps/web/src/components/ui/Dialog.tsx` `apps/web/src/components/ui/Input.tsx` `apps/web/src/components/ui/Notice.tsx` `apps/web/src/components/ui/Select.tsx` `apps/web/src/components/ui/Tabs.tsx` `apps/web/src/index.css` `apps/web/src/screens/DiscoveryArt.tsx` `apps/web/src/screens/Home.tsx` `apps/web/src/screens/Login.tsx` `apps/web/src/screens/NotFound.tsx` `apps/web/src/screens/ProjectScreen.tsx` `apps/web/src/screens/ResearchSky.tsx` `apps/web/src/screens/WorkspaceScreen.tsx` `apps/web/src/screens/dashboard.css` `apps/web/src/screens/research/AgentBrief.tsx` `apps/web/src/screens/research/ObjectivePreview.tsx` `apps/web/src/screens/research/ObjectiveRunViews.tsx` `apps/web/src/screens/research/ResearchExperimentStudio.tsx` `apps/web/src/screens/research/ResearchHistory.test.tsx` `apps/web/src/screens/research/ResearchHistory.tsx` `apps/web/src/screens/research/ResearchIntro.tsx` `apps/web/src/screens/research/ResearchRunHeader.tsx` `apps/web/src/screens/research/ResearchScreen.tsx` `apps/web/src/screens/research/ResearchWorkPanels.test.tsx` `apps/web/src/screens/research/ResearchWorkPanels.tsx` `apps/web/src/screens/research/ResearchWorkspace.tsx` `apps/web/src/screens/research/RunJourney.tsx` `apps/web/src/screens/research/research.css` `apps/web/src/smoke.test.tsx` `tests/unit/test_research_theme.py`
- Decision records in planning.md, research.md and progress.md.

### December 12 - Adaptive routing and bundled experiment approvals

The routing suite passed 1,284 backend and 223 web tests. After the additional report and approval changes, 83 focused backend tests, 6 workflow checks and 24 client tests passed. The final production web build succeeded. Compared the saved inventory plan read-only against both rules. The old investigation check rejected it and the bundled check accepted it. No live POST, model spending or new experiment.

- 959e307 `apps/web/src/screens/research/ResearchWorkPanels.test.tsx` `apps/web/src/screens/research/ResearchWorkPanels.tsx` `apps/web/src/screens/research/research.css` `src/research/api/objective_report.py` `src/research/evaluation/dataset_discovery.py` `src/research/knowledge/requirement_evidence.py` `src/research/orchestration/objective_research.py` `src/research/orchestration/resource_routing.py` `src/research/orchestration/study_memory.py` `src/research/persistence/research_runs.py` `tests/unit/test_dataset_discovery.py` `tests/unit/test_objective_report.py` `tests/unit/test_requirement_evidence.py` `tests/unit/test_resource_routing.py` `tests/unit/test_study_memory.py`

- a23b13e `apps/web/src/api/client.contract.test.ts` `apps/web/src/api/client.ts` `src/research/api/primary_app.py` `src/research/development/primary_profile.py` `tests/unit/test_regular_workflow_routes.py`

## 2026-12-12 · Objective preview and investigation depth

| Requirement | Implementation | Evidence | Remaining issue | Result |
|---|---|---|---|---|
| Dataset and evaluator isolation | Check ranking inputs before registration and revise against development feedback | Offline coverage | End-to-end independent evaluation pending | Partial |
| Model configuration and activity | Role environment and resource-aware status schema | Synthetic routes and live GET 200 after earlier 500 | Parcel trial expired after planner and two unsettled calls | Partial |
| Preview | Match exact source spans and show progress and next action | Two earlier greenhouse previews rejected. No saved driving intake found. Timer and focus tested with mocked response | Cannot recover a discarded unsaved reply. New grounding behavior awaits live reload | Partial |
| Budget | Separate ordinary and experimental limits | Deadline and preset tests passed | No new paid trial. Running API retains old deadline until reload | Offline pass |

Working tree verification including existing local edits passed 1,298 backend tests, 228 web tests and the production web build. No push. M1 and M2 live gates open, M3 partial.

Files by local commit

- 20698ef `src/research/evaluation/development_inputs.py` `tests/unit/test_numeric_dataset_registration.py` `tests/unit/test_numeric_import_handoff.py`
- 3720464 `apps/web/src/screens/research/AgentBrief.tsx` `apps/web/src/screens/research/ObjectiveRunViews.tsx` `apps/web/src/screens/research/ResearchWorkPanels.test.tsx` `apps/web/src/screens/research/ResearchWorkPanels.tsx` `src/research/api/objective_report.py` `src/research/knowledge/requirement_evidence.py` `src/research/orchestration/objective_completeness.py` `src/research/orchestration/objective_research.py` `src/research/orchestration/resource_routing.py` `src/research/persistence/research_runs.py` `tests/unit/test_objective_completeness.py` `tests/unit/test_objective_report.py`
- 0e0bb39 `apps/web/src/lib/research.ts` `docs/api/openapi.json` `src/research/kernel/research_contracts.py` `tests/unit/test_resource_routing.py`
- 2d998d3 `.env.example` `apps/web/src/screens/Home.tsx` `src/research/api/app.py` `src/research/api/primary_app.py` `src/research/development/model_environment.py` `src/research/development/primary_runtime.py` `src/research/orchestration/objective_plan.py` `tests/unit/test_model_environment.py` `tests/unit/test_objective_preview_api.py`
- 23e91a2 `apps/web/src/api/client.ts` `apps/web/src/screens/research/ObjectivePreview.tsx` `apps/web/src/screens/research/ResearchScreen.test.tsx` `apps/web/src/screens/research/ResearchScreen.tsx`
- a851378 `apps/web/src/screens/research/ResearchWorkspace.test.tsx` `apps/web/src/screens/research/ResearchWorkspace.tsx` `src/research/persistence/research_runs.py` `tests/unit/test_live_study_limits.py`
- Tracking files planning.md, research.md and progress.md

## 2026-12-12 · Local restart and preview protection

Restarted all nine active local services with volumes intact. API readiness, frontend, four workers, primary DB schema 0108, OpenSearch and object storage verified. Authenticated Testing_1 capabilities live_ready and history readable. No new paid dispatch. Isolated Vite watcher saw only study.tsx out of three files including .test.tsx and .spec.ts. All 17 ResearchScreen tests and production build passed. Changed apps/web/vite.config.ts, apps/web/src/screens/research/ObjectivePreview.tsx, apps/web/src/screens/research/ResearchScreen.test.tsx, planning.md, research.md, progress.md.

## 2026-12-12 · Clarifications and dataset setup

Clarifications preserve oversized pastes and count Unicode characters. Preview and intake accepted 12,000 with stub transport and rejected 12,001 at preview. The current session stays on the old API (600) until a later restart. Setup guidance now surfaces the actual blocker. Working tree passed 78 API/metric tests, 28 preview/discovery tests with overlap, 18 research form and 76 workspace/journey tests, production build for form and subsequent typecheck. No paid replay or plan mutation. Files including planning.md, research.md and progress.md — apps/web/src/screens/research/ObjectivePreview.tsx, apps/web/src/screens/research/ResearchScreen.test.tsx, apps/web/src/screens/research/ResearchScreen.tsx, apps/web/src/screens/research/RunJourney.test.tsx, apps/web/src/screens/research/RunJourney.tsx, docs/api/openapi.json, src/research/kernel/research_contracts.py, src/research/orchestration/objective_plan.py, tests/unit/test_objective_preview_api.py

## 2026-12-12 · Phase 1 setup dependencies

Pending review surfaces independent checks, including dataset source diagnosis for plans without data. Explicit setup requests use server attachment on compatible API versions. Old APIs retain their current browser path. Backend offline suite passed 1,309 tests with local edits. API integration used test doubles for storage, approvals and plan revision. No live writes, paid dispatch, restart or driving experiment. Files including planning.md, research.md and progress.md — apps/web/src/screens/research/PublicDatasetSetup.tsx, apps/web/src/screens/research/ResearchWorkspace.test.tsx, apps/web/src/screens/research/ResearchWorkspace.tsx, apps/web/src/screens/research/SetupReadiness.test.tsx, apps/web/src/screens/research/SetupReadiness.tsx, docs/api/openapi.json, src/research/api/app.py, src/research/evaluation/dataset_discovery.py, src/research/orchestration/dataset_setup.py, src/research/persistence/python_evaluation_packages.py, src/research/persistence/python_plan_review.py, tests/unit/test_dataset_setup.py, tests/unit/test_dataset_source_diagnosis.py, tests/unit/test_python_evaluation_api_gate.py, tests/unit/test_python_setup_checks.py

## 2026-12-12 · Live dataset handoff

Production frontend build and 233 frontend checks passed. Live primary API on 18000 accepted one paid NOAA interpretation, created ec57039d-78b6-5a1e-958e-b03659f32b9a and requested review. A separate instance of the updated application used the real scoped API, PostgreSQL and running importer. Published version af8723fc-6a39-4c2f-92a3-741f48099b05, 12 development cases. Confirmed via primary API that revision c07bf562-c666-53cc-b5d7-c3e078e9e25d pinned that version, proposed MAE and requested review without transferring execution consent. Blocked at approved_runtime_required. No sandbox run or independent score. Original driving plan untouched. No service restart.

## 2026-12-12 · Live runtime and comparator review

Registered and approved the existing Python runtime manifest 2d5620d0755084ec1432d36d760e8af95ab0e4f753ea793d3db8d3883a6fccd2 for Testing_1 only. Live primary review changed to approved_baseline_required. Separate updated API against the live catalog returned HTTP 200 for review, public source and run. Dataset, feature receipt and MAE ready. Specific comparator guidance returned. No run exists. Legacy constant proposals now guarded in provisioning and package submission. Exact runtime compatibility, project storage/worker enrollment, matching approved baseline, independent review and start remain outstanding. No restart or change to sjjj.

## 2026-12-12 · Phase 2 objective intake and plan review

Live Chrome in Testing_1 used two metered planner requests for initial interpretation and one clarification. Saved e3c9c52e-232b-5f3a-a56d-6e15e90103eb via Review research plan. API confirmed plan_ready, exploratory_research, one saved answer, no dataset, blockers or experiment, and no run. Verified agent opt-in and offline review in the browser. 82 focused UI checks passed. No service restart. No new execution or permission changes. NOAA independent evaluation remains pending.

## 2026-12-12 · Phase 3 dynamic requirement discovery

One metered preview through an isolated updated API using the live provider returned HTTP 200. NOAA produced separate development_dataset and evaluation_data needs and zero clarifications. Replayed that reply against the actual saved experiment configuration. Dataset and MAE selected, baseline, exact runtime and independent evaluation pending. Only the development need matched the NOAA adapter. The live shared-memory plan produced zero requirements and no dataset candidate. Live review still reports approved_baseline_required. 70 focused checks passed including the schema snapshot. No run started or plan rewritten. The serving API and workers still need a coordinated reload to accept new typed plans. Keep the current user session open.

## 2026-12-12 · Approval conflict recovery

Testing_1 live shared-memory plan e3c9c52e-232b-5f3a-a56d-6e15e90103eb had one run, both review jobs succeeded. Approved limits were 96,000 tokens and three follow-ups. No new approval sent. 19 backend checks, targeted UI recovery and TypeScript passed. Updated API diagnostics need a service reload.

## 2026-12-12 · Synthetic retrieval development data

The updated API in a separate process generated a retrieval bundle for sjjj plan 89e1484e-468a-5d4b-af93-912c545810cb. Live importer froze c7a9806a-0913-4479-b9ae-a1d1f943c9e3. Both content hashes matched replay, with 36 queries over six sessions. The serving API attached it to revision ec60eb83-475e-5e77-bb78-64e85428657f. Review now waits for confirm_independent_scoring_rule. No start consent transferred. 25 focused checks passed. Serving API reload pending.

## 2026-12-12 · Read-only planning check

Revision 2 now reports automatic start authorized, scoring rule pending, review profile absent, Python capability false and zero runs. The objective ends mid-word at 1,000 characters. Recorded the implementation sequence and live acceptance criteria in [the experiment readiness plan](docs/architecture/Research_Experiment_Readiness_Plan.md).

## 2026-12-12 · Production readiness plan

Planning only. Verified the 30 audit mappings, 24 live scenarios and relative document links. No new live acceptance result or change to service state. See the [production readiness plan](docs/architecture/Recursion_Production_Readiness_Plan.md).

## 2026-12-12 · Phase 0 validation

The backend workflow now fetches history and checks that the pinned historical fixture commit exists. Local historical fixture checks and all 1,313 offline tests passed. Two bootstrap runs and migration to head succeeded on a fresh isolated PostgreSQL volume. M1 through M6 SQL checks and the durable V1 checks passed after cycling that database. Live API and web health returned HTTP 200, but the API still omitted three schema fields present in the checkout. The active app was not restarted. Remote CI and full M1/M2 acceptance remain open.

The public BM25 benchmark ran against isolated Compose services with a temporary CA. A separate evaluator scored a baseline with b=0 and a candidate with b=0.75. Both scored Recall@10 and MRR@10 of 1.0 over three questions. Rankings differed, the outcome was no_observed_gain, and the full report matched after OpenSearch restarted. The benchmark is development-only. Fresh scoped MinIO publication and remote CI still require verification.

## 2026-12-13 · Phase 0 storage and service status

The isolated MinIO startup initialized all six versioned buckets and provisioned the API identity. The existing project ranking policy allowed conditional publication and exact-version reading of a synthetic artifact. After restart, the policy and digest held. Cross-project reads and writes, protected benchmark reads and conditional overwrite were denied. The test object store was stopped after validation.

The development status command compares the served OpenAPI document with the checked-in snapshot. The mismatch regression and snapshot tests passed. The configured local API, web and host workers were stopped at the live check. MinIO and OpenSearch were healthy and the selected database was at 0108_research_schema_usage. Live contract comparison requires the app to be serving. No push was made and the GitHub push-event query returned no workflow runs for the current base commit. The local workflow fix still needs a remote run on a commit containing the change.

## 2026-12-13 · Parallel implementation

- Phase 0. Started the current API in isolated demo mode. Readiness passed and the served OpenAPI matched the checkout. The production frontend build passed. Remote CI and the active durable profile still need verification.
- Phase 1. Preview uses a configurable transport and accounting cap, defaulting to the existing 2,400-token plan allowance. Metered prompts retain method and experiment preferences. The editor preserves pasted objectives and blocks only over-limit submissions. Passed 78 focused backend checks and 19 editor checks.

- Phase 2. Self-contained objectives skip implicit source searches and citation-only retries. An approved-budget synthesis produces the answer and criterion self-check in the workspace and export.
- Phase 5. Movie ranking imports record sample coverage and exclusions so scores can be interpreted against the retained population. Candidate inputs exclude protected coverage metadata.
- Phase 6. Setup shows known data, metric, runtime and baseline blockers together. Approval checks still apply to the exact package.
- Phase 8. Experiments distinguishes proposals, sandbox attempts and scored candidates. Overview and Findings lead with the answer. All 237 frontend tests and the production build passed.

## 2026-12-13 · Live integration
- Restored the primary API, UI and four workers. Readiness and served contract passed. Fixed missing evaluator polling. Testing_1 inventory efb85110 recovered across restart (8 to 3 calls, four verified cases). Feature flags 17186de3 completed without restart (6 to 4). No model dispatch or Python sandbox in either fixture.
- Isolated PostgreSQL recovered the exact dataset attachment twice without duplicate import or transferred consent. Unattended resumption still needs durable owner intent. NOAA c07bf562 lacks an approved seasonal baseline and exact runtime verification.
- Hardened malformed report handling and removed demo history conflicts. Public evidence requires provenance. Database-only restore passed M1/M2 SQL. Coordinated recovery and remote CI remain open.
- Final checks passed for 1,323 offline backend tests and 11 frontend routing tests. Live Chrome reload showed 8 to 3 calls with preserved output. Newly created workspaces need a supervisor restart for fixture discovery.
