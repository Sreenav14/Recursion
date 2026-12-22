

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

### 2026-12-13 · NOAA live validation
- Applied migration 0109 after backup. Scoped feature reads and independent review to Testing_1. Fixed comparator selection and domain preservation. Seasonal reference approved with a 12-month lag.
- Revision 3 truncated planning. Revision 4 reached the sandbox but expected CSV instead of prepared JSON. Revision 5 failed requirement validation. Unified the guest contract and structured planner requirements. Offline suite ran 1,380 tests with one skip and no failures.
- Revision 6 asked again for verified chronological inputs. Passed verified split facts and frozen dataset metadata to planning and building. Revision 7 (858a2674) ran both guests and independent scoring. Report matched both receipts. Development MAE on 12 months was 1.90917 baseline vs 11.10955 candidate. No admissible revision. Source coverage remains incomplete.
- Preview request req-eeb4c9d163374d31b7800c01ffd9440f hit the 2,400 output cap before dataset setup. Added a configurable, explicitly approved interactive allowance and draft recovery. No automatic paid retry.
- Web build and 242 tests passed. Updated OpenAPI snapshot for preview fields and verified parity after the sole backend failure (1,381 tests, one skip). Activation awaits safe restart.
2026-12-14 · Pruned forced context and obsolete schema copies. Added layout and bounded regression checks. Offline suite passed 1,388 tests with one skip. Live M1/M2 gates unchanged.
2026-12-14 · Fixed duplicate iterations, rounded score ordering, reversed deltas and tie-based revision stops. Saved NOAA replay unchanged. Backend 1,392 passed, one skip. Additional 900-case order check passed separately. Web 243 passed and build passed.
2026-12-14 · Added per-preview output control and scoped document, dataset and repository inputs. Combined repository context shares metadata only. Verified dataset receipts can satisfy matching development needs. Mixed literature and web requests share the read budget. Revision guidance uses the score gap and rejects cosmetic Python edits. Focused backend checks passed 109 with one skip, web checks passed 25 and production build passed. Docker started. App startup blocked by approval review, so live verification remains open.
2026-12-14 · Preview now recovers missing required flags and marks omitted purposes for review. Missing resource names remain errors. 23 checks passed. Restart verified API, web, four workers and live OpenAPI. Original paid preview not repeated.
2026-12-15 · Added [autonomous experiment preparation plan](docs/architecture/Autonomous_Experiment_Preparation.md). Live gates require the original concrete objective and an unrelated dataset to demonstrate transfer. Implementation pending.
2026-12-15 · Enabled UCI catalog discovery for compatible public numeric regression plans. Live checks prepared concrete (823/207) and real estate (332/82) in memory. Revision 2 now offers preparation. Optional search uses reviewed public terms and approved result hosts. No Brave key configured. No final holdout or candidate scores yet.

## 2026-12-16 — Concrete research handoff
- Confirmed the stabilization branch and preserved the existing dirty checkout. Started six GPT-6.3 Astra workstreams with exclusive ownership.
- Started the existing Docker engine and selected primary, MinIO and OpenSearch containers. Primary schema matches head (0109). Read-only preflight: zero queued/running jobs and zero pending auto-start grants. No paid calls, live job submission, migration or unrelated project changes.
- Effective Brave settings still need live worker verification. Neither the normal launcher dotenv nor the invoking shell showed a Brave key; UCI source checks continued without it.
- Live UI: concrete revision 2 (6189a6bf-f00e-5a6f-aa4c-0643cb90582c) had no dataset, unresolved metric and expired start authorization. Restored the original CPU-only wording through Revise objective; revision 3 (317c670c-5a2b-5009-be2b-b13300165b9b) is byte-identical to revision 1 and survives reload. The earlier revision is still browsable.
- One separately approved 4,000-output-token preview dispatched under the existing one-use consent, then the browser returned OBJECTIVE_PREVIEW_TIMEOUT at 75 seconds. No automatic retry, usable receipt, provider cost, or experiment run. The exact objective is retained as pending.
- Live UCI source preparation (not registration): concrete 618/215/197 train/development/reserved rows, raw SHA-256 8d4b15b6fc68cd932d745cbd663d5ceae66dd54422e99c1e4865f2936ab7e2af, split 2131c3e2f343dc6de5895bd0b180633967ea2950de837c3ae9c37453582a9414; real estate 247/82/85, raw SHA-256 0730a5687ec285a3c2f9921a808855bd1bde21fc53e6377561cbdce2dda9cbb1, split 5db5ac5018c90cdded7f48c65bec0a5aa96f0675261c0a5c6f544804a70527c6. Reserved data were omitted from development and committed by digest, not registered in a scoring vault.
- Integrated scoped setup-intent reconciliation, exact dataset reuse and input schema projection, generic comparator selection, source diagnostics, revision checks and status UI. 19 focused integration checks passed; real ar_control setup query compiled without reading raw rows. Supervisor reload: API and UI 200, live OpenAPI parity, existing primary 0109, four workers. Full restart/replay of an actual import remains open.
- Remaining gates: fresh valid interpretation and run-specific approval; durable import/MinIO readback; baseline and candidate receipts, cost and revision decision on both datasets; approved Brave configuration; regularized comparator and separately authorized numeric final scoring. Current evaluator supports development scalar scoring; protected final confirmation is ranking-only. No schema change, new services, commits or push.
- Final integrated checks: documented offline runner 1,436 tests, one skipped, no failures; 248 web suite tests, then 37 targeted after the final display change; TypeScript and production build passed. Offline migration upgrade and rollback range rendered. Authenticated API reopened revision 3 and read revision 2's expired grant; 132 total jobs unchanged, zero queued/running, zero concrete runs.
- Kafka authenticated metadata: both configured research and dead-letter topics reachable without producing or joining a consumer group. No fresh delivery verified. Brave key absent from repo .env and Windows process/user/machine settings checked by presence only; provider not selected.

## 2026-12-16 — Live UI workflow QA
- SJ_Test disposable project 53fb54ba-4141-5579-8249-508097504ac7. Live API-only checks (not UI acceptance): uploaded source version 1183597a-d0a8-4446-b34d-78c2d26ea979, indexed corpus ba6aa499-a400-4c8f-98c2-a86e35293587, exact BM25 hit; synthetic numeric v95da1451-509b-46d5-b12b-a65aaed46f71 ready, same ID on replay. Synthetic data not used for concrete.
- Live UI: one authorized 4,000-output-token interpretation succeeded with CPU-only, grouped unseen mixes and MAE. Saved plan cfdff0d8-b55b-5e29-8372-6a39385361b6. The Prepare evaluation and Prepare dataset buttons independently registered real Concrete Compressive Strength version a1b58b11-4d55-4486-9a5e-3aec5dda92bc. No manual approval, attachment, candidate, or dispatch.
- Registration survived reload; automatic successor was blocked. Primary API background commits previously defaulted to rollback and its launcher omitted the importer workspace allowlist. Reused the existing scoped import discovery and added a narrowly scoped transaction context around checks for recorded owner, exact plan/review and import. 20 targeted checks passed. Live recovery verification pending.
- After the owner saved .env, Brave selected and key present; no value printed. Current automatic experiment approval explicitly forbids external reference reads. A live Brave search and new sandbox receipts still unverified.
- Live resume verified after the scoped loader/reconciliation fix and reload. The original UI request created exactly one successor, 8254e314-2f44-5b07-99e4-b84441ce329b, without reimport or manual writes. The successor UI marks dataset, features and MAE ready; this fresh project still lacks an approved Python runtime and independent baseline. Sandboxes shows no attempts; zero QA research runs. The existing approved image is cached, not authorized for this project by cache presence alone. Brave settings loaded from .env at normal app startup; live search not exercised by the automatic execution lane. No manual queue, protected data access or additional paid call.

## 2026-12-16 - Six-agent blocker pass
- Live UI revision 8254e314: dataset, feature receipt and MAE ready; runtime and baseline blocked. Verified new runtime operator guidance and baseline-proposed versus independently approved wording in the running UI. No run started.
- Runtime review is sealed to a different workspace and enforced independently in PostgreSQL (0104); that workspace was not in the signed-in Projects list. Scope-specific commissioning is required; do not borrow another project's approvals.
- Baseline review now records policy_mismatch for a noncanonical recipe instead of waiting forever. 24 evaluator, 22 durability/Kafka, 52 execution/revision, 39 evidence and 3 readiness checks passed. No new live sandbox or Brave receipt.
- Brave is configured, but durable Python plan approval does not bind public-read consent. No direct-only bypass shipped. Exact scoped runtime authorization and a durable public-read consent path remain open.

## 2026-12-16 - Fresh workspace acceptance
- Created Recursion End-to-End QA (76b3c43e-ab0a-5713-aaae-9f18f9d7429a) and Concrete Strength E2E (fe23c3da-614e-54a9-b85b-2880bf4b0cf4) in the actual UI at the user's request. Original SJ_Test draft unchanged.
- Uploaded a small labeled Markdown QA fixture through Knowledge; API rejected it with WORKSPACE_KNOWLEDGE_UNAVAILABLE. Benchmarks UI reports trusted development importer not ready. No document/dataset write was accepted in the fresh scope and no preview, paid call or job started.
- Six-agent fixes: explicit workspace knowledge commissioning with exact namespace checks (7 tests), runtime review exact-project option preserving existing reviewer rights (12 tests), baseline mismatch/retry (25 tests), and importer vs execution separation (34 focused tests). Durable Brave consent defaults off, pins provider and host policy to the exact plan and rejects changed replay; API snapshot plus focused regressions and frontend typecheck passed.
- Wired startup/schema proof (6 tests). Offline 0109→0111 SQL renders. Only the fresh QA workspace importer and exact project discovery scopes were staged in existing local config; no credentials changed, no grants issued, no migration applied or services reloaded. Live acceptance requires bounded exact QA permission changes, verified rollback/rehearsal, reload, then actual UI upload, import, Brave, sandbox, score and report.
- Approved rollout: full pre-0110/0111 backup parsed and decompressed with pg_restore (1,713,547 bytes; SHA-256 8c87c85f2e58a71c5594a0ea3264a5c798de518ba5dc23b95d7a02549bba2455). Same selected primary rollback rehearsal returned 0109; then 0110 and 0111 applied. Existing pinned CPU image cache and sealed manifest matched; added exactly this project to runtime review policy without minting a decision. Existing approved subject/path retained. MinIO/OpenSearch exact QA permission additions retained old grants, with 403 denial on unrelated workspace. No service added.
- Same-port reload passed: API live/ready 200, Vite 200, live OpenAPI matches checkout, all four workers healthy. UI retry saved Markdown revision 1 (249 bytes), froze corpus ae5f8048, OpenSearch indexed one excerpt and keyword search found the precise QA marker. UI synthetic numeric test went queued → Dataset ready; one import row, not concrete research data. Six historical job fences intact; zero active jobs and zero QA research runs after these checks. No model or Brave calls. Fresh objective entered but interpretation is gated by paid preview. No sandbox, report, or independent candidate score yet.
- One explicitly authorized QA Luna preview (4,000 output cap; no retry) returned valid CPU-only, held-out-group MAE experiment intent. Saved exact plan 9c80e50a-f50a-52cb-8f95-a8845e239c3a. The signed preview omitted typed runtime and metric despite explicit user criteria; old server saved investigation_only. Exact read-only replay of this stored interpretation passes the conservative generic proposal fix. Ordinary Revise objective can create an unchanged-input successor using that saved interpretation; exact checksum/current-plan, no-run, permission and idempotency guards preserved; no inherited approval or spend. 15 focused backend tests, 2 exact UI revision tests, TypeScript and OpenAPI passed. No research started.
- Live reroute: saved unchanged Luna interpretation in revision 2 f6f85e0d-b0b2-5d79-a181-d2decd9c28b7. UI prepared real UCI Concrete Compressive Strength, import/version 3d7a5549-9f19-451a-996b-fe95fdd1b82f; successor 577ecadc-558e-511e-8dea-50c1a9d55b0a pinned 618 training / 215 development, manifest prefix 04b9e4be2171, and proposed training-only median (MAE). No retry, model calls after preview, experiment authorization, run or scores.
- Live preflight identified separate gates: exact runtime registration exists, but old five RLS policies still omit the exact 0111 pair; no runtime approval. Verified feature bytes 75,869 exceeded prior dataset/file caps (4,096/65,536); development scoring metadata 8,280 bytes for 215 cases, within separate 65,536 cap. Local corpus/document behavior unaffected. Brave durable consent was hidden because it incorrectly required an already commissioned worker; revised capability remains authenticated owner/scoped-review/allowlist gated. Deterministic size fix and same-input resource revision tested offline. Batch rollout, independent review and actual run remain pending.
- 0112 rollout: fresh 0111 rollback archive validated by pg_restore (1,719,857 bytes, SHA-256 1917dfd2bab362321c29eb0d6da40492af46814969ba19be89ea8ddedd4b14a1); transaction rehearsal rolled back to 0111, then 0112 committed. API live/ready and web 200 on existing ports, four workers running, live OpenAPI parity. All five exact reviewer RLS policies verified; one unrevoked matching runtime approval for exact QA project; no generic role grants.
- Actual UI saved sole revision 4 7e06ed29-a967-5436-9897-af21e009d898 using unchanged Luna interpretation and real frozen UCI version 3d7a5549-9f19-451a-996b-fe95fdd1b82f. Corrected dataset/file caps 75,869 B, prediction cap 6,882 B; retained 1 vCPU/256 MiB/40 s wall. UI Prepare evaluation only led to one independently approved package for baseline and 215-case development evaluation; exact runner and evaluator both fresh for the pinned approved image. UI public lookup opt-in now visible and unchecked. No run, dispatch, additional model call or Brave request. No sandbox performance or final holdout result claimed.
- Owner approved one paid Concrete QA run on exact rev4 (6 calls / 24,000 tokens / 15 min / at most one justified follow-up; no retry). Clicked bounded public-reference opt-in and Approve and start once in actual UI. Exact same-plan grant created at 04:06:44 UTC and consumed by one run; one outbox event de205804-2d65-448b-a8c8-e1878552a52f published on attempt 1. UI showed investigation and criteria review running. No claim of external retrieval, sandbox execution or scoring until receipts are recorded.
- Exact paid run terminal: one Kafka commit (partition 0/offset 32) and attempt 1 of each orchestration job; no duplicate, sandbox phase, comparison, score or revision. Luna settled two planning operations: plan invalid_structure 5,816 tokens; Recursion automatically sent plan:concise, which returned valid proposal using 6,041 tokens (11,857 total). No Python builder provider operation; admission stopped at approved model limit. Dollar cost unavailable. App report is investigation-only, not a scored experiment. No manual retry or Continue action.
- Public lookup permission reached the worker: attempted, search_policy_denied and two pages no_readable_passage, zero public sources/citations. This verifies consent/attempt only, not successful Brave retrieval. Original run and independent review preserved; no new campaign or attempts authorized.
- Follow-up fixes were prepared offline and reviewed independently by GPT-6.3 Astra: the exact selected metered scalar planner uses compact instructions on its first call and no automatic planner/builder retry; unrelated metered routes do not affect a verified-free selection. Builder estimate and authorized limits unchanged. Evidence distinguishes pre-dispatch denial from no approved results; terminal UI identifies the model guard without blaming requirements. Focused agent suites and 25 combined objective/provider tests passed. Backend not reloaded or paid-tested; fresh authorization would be required for any further run.
- Owner requested no cumulative token cap for live local functional testing only. Implemented exact new metered-owner approval opt-out over existing immutable plan grant, with no migration. Usage accounting and all per-request, call count, wall time, sandbox, provider and independent evaluation guards preserved. Legacy grants and other modes unchanged. Focused authorization proved 23,000 used + 2,000 estimated local admitted only with exact opt-out; capped/free/priced/other-lane equivalent denied or unchanged, seventh call denied. TypeScript and UI tests passed. Local same-port reload health 200, live OpenAPI parity; exact QA capability true. Original Concrete grant still 24,000 without flag, one historical run and two model rows totaling 11,857; zero active jobs and no new model or Brave call.

### Live QA campaign — 2026-12-17 UTC
- Owner authorized billable local UI QA without artificial aggregate call/token/spending ceilings. Scope is Recursion QA only; prior Concrete, protected resources and paused campaigns unchanged.
- Fresh actual UI Luna interpretation returned and saved plan 7dade992-88fa-5790-9951-22c53aef6f5d with the reviewed Python lane, CPU-only, grouped unseen-mixture MAE and no essential questions. Used Prepare evaluation only, then Prepare dataset and request review through the UI. No automatic-start grant or experiment at this checkpoint.
- Exact local metered consent now supports independent aggregate call/token opt-outs in source (no migration); authorization, accounting, per-request/provider/hardware/time and evaluator guards remain. 20 focused authorization tests, 32 builder tests and focused frontend/contract tests passed. Call opt-out not loaded at this checkpoint.
- Consolidated specification and evidence: docs/RECURSION_QA_ACCEPTANCE.md. No fresh sandbox or score yet.
- Concrete successor 5c377659-5041-5046-a3c1-f83f11718925 reused frozen UCI dataset 3d7a5549 without duplicate import; exact independent review approved. Same-port app/worker reload exposed both opt-outs. First UI click returned 422 before any grant; with fresh worker readiness, next click persisted one exact grant, flags both true, one outbox b028ff1e-d1ee-4035-913b-5a975f0d62e7, Kafka partition 0 offset 33. Six historical jobs fenced. Source fix separates transient worker heartbeat from exact authorization; still not deployed.
- Fresh Concrete attempt stopped before builder: single Luna plan operation invalid_structure, 5,392 provider-reported tokens, no reported cost, no retry, no code/sandbox/score. Brave returned a scoped lead but page read was unavailable; zero public excerpts/citations. UI keyboard ArrowRight+Enter activates Agents, signed-in dark/light toggle and restore pass at 1280px; no fabricated outcomes surfaced.
- Unrelated UCI Real Estate Valuation: fresh real Luna interpretation saved 511c1852-e490-50ae-a1c5-5c01122656e9, reviewed numeric lane, catalog preparation requested from UI. No Real Estate research start at this checkpoint.
- Batched local same-port reload: corrected compact planner required fields with only genuinely optional defaults; worker readiness now checked at dispatch rather than mislabeled as missing consent; terminal model-schema errors are separate from budget stops; new public read receipts use sanitized HTTP/failure reason only. No migration. Host 2,021 MiB free before restart. Scope and all six historical fences preserved.
- Corrected Concrete retest revision 97fe95b4-8f49-589d-a253-5d4152447c26 independently approved with same frozen dataset. Live UI exact grant at 04:32:43 UTC with both opt-outs, one outbox 1b1f62bc-0b69-4d71-b0a7-a29c2b89fe65, Kafka partition 0 offset 34. Planner call in flight; no score claimed.
- Real Estate durable import 8f6b31d3-a491-43c0-a17e-34a9a1bf19c8 frozen 247 training / 82 development / 85 reserved. Fixed misread of delegated training-only comparator and empty unknown feature units without weakening exact pin checks. Existing unchanged-input UI revision saved 31d95a92-59aa-5d0e-8938-cefc521e6580 with same signed objective/data and current training median; requested independent review only. No grant inherited or execution.
- No-dataset self-contained mathematical proof: separate live UI interpretation requested without external tools/code/data.
- Corrected Concrete 97fe95b4… terminal: one Luna plan invalid_structure, 5,573 actual tokens, zero retries/builder calls/candidates/manifests/sandbox/score. Prompt tightening alone insufficient; require safe optional specialist fallback to trusted experiment binding before another paid experiment. UI shows invalid model response (not a quota failure) and actual investigation report download worked; never a final experimental report. Brave returned results but none allowlisted; two bounded fallback reads yielded no readable passage.
- Real Estate 31d95a92… independently approved live: median baseline baseline-7f92c4256b68c238035fa718c0683ed78dc1a6c1, development cohort f5a28f95a409565d6b2ed2896d60635565d9519a528cd1c274a86453b97f0711, 30,335-byte dataset cap. No experiment or score yet.
- No-dataset proof genuine Luna interpretation persisted da4dcf4c-4b13-5ddf-8152-d950a5317c0e. UI showed no additional resources and investigation/criteria stages only; no dataset, code, sandbox or numeric-evaluation gate imposed. Verification of the mathematical argument itself not yet run.
- Measured Live E2E-06 Real Estate: exact 31d95a92-59aa-5d0e-8938-cefc521e6580, one grant with both opt-outs, outbox 1f8999f9-6cc1-4bd5-afd6-bff6ff91b944, Kafka p0/35. Luna optional planner invalid_structure (5,732), trusted fallback progressed to actual builder (8,592), one version dd80a805d0c8559ab27939f20850d2c734ddbbbb690ed398bcb9f817f972e10a published/read back and independently admitted. Comparison e03261a9-4dff-5d24-a651-d7ce469e7a9c, evaluator d5c9f7d8-abbf-4a03-900b-72dbf02fe221: 82-case MAE 11.24390243902439 to 6.294789200743401 (44.016% lower). Baseline receipt 2f0b2fa8a390f43a788d6358f176a3107617820d6430f00f332cfcae929e401a; candidate ca31811081ec8355e87a984d006dd21480c6d141046f78783135d306dbc797d0. Candidate command 0.6228182 s, 191811584 B memory. UI and exact UI-downloaded JSON both matched scores and both receipts, stopping reason development_improvement_threshold_met, no forced revision or holdout access.
- No-code proof da4dcf4c-4b13-5ddf-8152-d950a5317c0e: attempted while Real Estate active, 409 busy and zero new grant/run. After terminal, ordinary exact uncapped local approval through UI queued and finished attempt 1, Kafka p0/36, 8,653 actual provider tokens across four operations including concise recovery. UI returned a correct self-contained argument and separate algebraic check, accurately labeled model self-check, not formal or independent system verification. No code, dataset, external reads or sandbox. No active QA jobs at checkpoint.
- Latest Concrete clarification saved through UI as f35f0c8d-04fa-54a2-af31-5f88bde3f95b. Luna preserved exact frozen grouping, median baseline, CPU/Python, 215-case MAE and strictly positive improvement. Actual save nevertheless chose investigation-only: legacy broad same-sentence negation mistook 'no new split, runtime, metric or baseline decision is needed' for a ban on runtime. Targeted negation fix and same-input successor planned; no further paid interpretation required for this persisted draft.
- Live Concrete semantic repair: existing unchanged-input Revise objective rederived exact persisted interpretation f35f0c8d… as reviewed Python successor 965f59aa-273a-54e1-bb5e-0ec1ec188cc1, without another preview. Scope and MAE negation parsing now distinguish direct prohibitions from no-holdout/no-new-decision constraints. No execution authorization transferred.
- Exact user-specified frozen version binding wired through existing app/project import setup. Multiple or negated pins fail closed, independent reviewer unchanged, no public fetch or import duplicate. Live UI Prepare dataset generated successor 057d196e-79d4-57a6-a763-d54ee628274d with the same frozen version 3d7a5549… and independent review requested. Exact review still waiting: alternate ordinary wording "by independently scored MAE, keeping ... groups separate" was misread as a different comparator. Source fix pending. Verified UI report label now reflects measured Real Estate scores.
- Final Concrete GUI repair: unchanged-input successor 348d8545-8bdf-561c-93a7-50c605a1d8c3 preserved 3d7a5549… and canonical training median manifest 04b9e4be…, same 215-case cohort 9f1f2235…, approved with MAE strict improvement, min 0.0. Same-port reload plus existing UI only, no new model preview or import. Exact grant both opt-outs, outbox f7f45074-4778-4215-b48e-fe94a8945cfd / Kafka p0 offset 37.
- Measured Live E2E-05 numerical path: Luna planner 6,815 tokens invalid_structure and safely fell back to builder 7,019; retained candidate 1dbc6d949de2e9548a837a16440659447eb91e00e3a12cb357cacdaa019346f8, automatic manifest/admission and real Microsandbox. Evaluation f1dc3855-21c3-48a2-b1cd-21f91434301f: 215 unseen-mixture development cases, MAE 15.49706976744186 -> 8.828141462196506 MPa (43.0% lower). Baseline receipt 678c29f5499f06eec2bcf0ac0474695e51de39aa37534c416429c26f051e083d; candidate f2e2f6cb9ae28f5becc89510e2f2d9318533a6df8b5129a91c2b2a1b3e3ff2c3. Candidate command 1.3124051 s, 67,796,992 B. UI and exact downloaded JSON agree: development_improvement_threshold_met, no justified second iteration and final holdout remained sealed.
- Actual sanitized schema disposition identified overlength fields in design/methodology/questions/success criteria; schema-derived limit hint tested offline, not yet deployed. Literature receipt remains invalid for acceptance: a synthetic QA project snippet caused the earlier source matcher to skip approved Brave. Provenance-gating fix tested offline; no literature/PDF pass claimed.
- Public evidence live: ff9828c6… (Kafka p0/38) returned no external evidence because the objective URL was not copied to the direct reader; 1b0c514f… (p0/39), after approved literal-link/provenance fix, failed generically after four specialist outputs, before public receipts. Prior exact internal exception unknown. Separately reproduced unbounded synthesis context exceeding the 18,000-character per-request guard before provider dispatch. Fixed optional-record packing without deleting full evidence, modifying criteria, or adding retries; 32 focused tests.
- Live public retest 7f053f18-8264-5c33-b06f-b117b3182e34 after existing same-port rollout: outbox a4876b64-28aa-4331-9b2e-025030b9dd06/Kafka p0/40, attempt 1 succeeded/reviewed, 13,298 actual Luna tokens across 4 operations. Two approved PostgreSQL HTML pages fetched (exact user-written current MVCC URL and same-host linked version); both excerpt hashes verified. UI showed 3/3 matched public quotations, zero unmatched. This verifies direct approved HTML and source/quotation fidelity, not Brave discovery-to-citation, formal literature, or PDF extraction.
- Remaining before broad acceptance: evidence-backed autonomous revision when naturally justified; active sandbox cancellation/recovery, resource-limit and cross-project cases on the regular UI; additional runtime/metric cases; full scholarly/PDF support and remaining UI/worker checklist. No external deployment, new dependencies or protected holdout access.
- Live signed-in responsive spot checks after public-source verification: Evidence at 390 px (page width 390), and scored Concrete Experiments at 320 px (page width 305). Each had one main landmark and selected expected tab; temporary viewport reset. This is not full mobile, 200% zoom or screen-reader acceptance.
- Follow-up live Brave discovery a223760d-54a4-5130-88f7-8fd0c3cb2101 passed retrieval and citation: 3 approved Redis HTML sources with discovery_provider=brave, each excerpt hash verified, 9 source-linked quotes matched, zero unmatched/read issues. UI download matched. Final synthesis remains partial due output_truncated; scoped 2,400-token synthesis allowance is source-tested only (32 focused tests), not deployed.
- NOAA 1b809889-c4d1-520f-a7d5-c27482e8136a with frozen 9bfbd37c… and prior-year seasonal lag: real Microsandbox, 12 chronological development cases, independent MAE 1.9183333333333412 ppm baseline vs 11.13875323029952 candidate. Baseline/candidate receipts 0f153838c3bf88e654436c661bdcb59f3f7001f251cb250a6dfa872d21e49569 / 05a97992881bbbe9e0a43ac0370241ce2abd75504e225f15bfe464d1c7c277ea. Exact revision job 83ece457… received feedback; Luna valid action=stop (2,116 tokens); baseline retained and no child/second execution. Feedback/stopping verified, actual revised sandbox run still open. No protected holdout touched.
- Built-in symbolic UI case 6379dc8e… returned Partial with no typed verifier receipt; it claimed verifier output unavailable rather than inventing a verdict. Independent symbolic identity/nonidentity/unsupported acceptance not yet met.
- Registered sandbox cancellation 0113 source/evaluator review and focused tests done; exact owner/current-run/CAS gates and reconciling until verified teardown, no artifact deletion or false final state. Current primary remains 0112; no rollout, no database/app restart. Owner approved only existing disposable acceptance DB backup + rollback-only synthetic rehearsal + stop afterward. Current isolated v2 fixture gap risks limiting rehearsal to migration smoke; do not count unrun probes.
- Isolated cancellation rehearsal approval was limited to existing stopped acceptance PostgreSQL, backup first, rollback-only, and stop afterward. Verified exact loopback disposable at :25432, schema 0087_pilot_signed_approval, and backup pg_restore inventory (850,657 bytes; SHA-256 32b93f0c855011d60b25bbebf781678b4f3f361b3b237313358bdb5a68e7fb06). One pre-existing unfinished job among 51 jobs/14 runs caused guard refusal before DDL. Confirmed disposable stopped; primary untouched (ready 200, no cancellation or cleanup capability exposed). No migration, real fixture race, guest cancellation or cleanup proven.
- 0113 source now includes deadline-independent exact cleanup-pending projection and UI that keeps polling and does not label final cancellation before verified teardown; focused backend/UI and OpenAPI parity tests passed. The staged rollback-only integration probe refuses to target primary and does not seed fake consent. Existing legacy acceptance fixture lacks a valid v2 scoped comparison. Owner decision pending for metadata-only inspection of the unfinished disposable job, not authorization to cancel/retire it.
- Symbolic follow-up source-only fix offers up to three bounded structured expression pairs to the existing deterministic no-code verifier in explicit opt-in self-contained research. Tests now distinguish verified equality, nonidentity and unsupported syntax without executing code; not yet tested live or deployed. Live app remains on previously loaded 0112; no service restart.
- Migration 0113 applied in a rollback-only synthetic database on the existing disposable PostgreSQL container. Reused the canonical legacy runtime-review RLS prerequisite before 0112. Invalid-scope probes returned forbidden / ineligible / no cleanup pending. Savepoint rollback restored 0112 and removed the 0113 function; full rollback removed the schema and transient NOLOGIN role. Verified the scratch database was removed and the disposable container stopped. The primary database and expired December 6 test job were untouched. An admitted comparison, active cancellation race and native guest teardown remain unverified.
- Primary startup tooling now recognizes 0112 without cancellation and verifies exact 0113 definer functions and ACLs. The staged 0112-to-0113 transaction retains job, pending auto-start, identity and six-fence checks; 25 focused tests passed. Read-only primary preflight: UI/API 200, four workers, zero active jobs or pending automatic starts, six historical fences. No primary backup, migration, restart or new QA run performed.
- Approved primary-local 0113 rollout: private backup 1,956,404 bytes (SHA-256 e6ce99b7e6330987863ecf0173412c0671a686ea495ca65cd75cabfc08960ff5), archive inventory and full decode verified. Existing stopped-app rehearsal rolled back to 0112; apply and same-port restart passed. API/UI 200, OpenAPI matched, all four workers and 59 pre-existing runs preserved, six historical fences intact. Fresh UI cancellation QA project e245b4de-d177-5ffd-b08d-bdfd688115ae plan a710222a-3ddd-547e-af81-6935a2ba8f0b saved after live Luna interpretation and clarification. Independent setup blocked on false synthetic/reference matching plus uncommissioned exact runtime scope; no run or guest started.
- Fresh cancellation QA source fixes: public source routing now distinguishes no synthetic data and no sandbox networking from a ban on approved host-side data retrieval; comparator parsing accepts training-set median with independent development MAE without confusing the candidate model for the baseline. 25 focused tests passed, no rollout of these follow-up fixes. The exact runtime-review policy supports one additional commissioned QA project; the fresh project remains blocked. Awaiting owner choice on an untouched fresh plan in the existing commissioned QA project.
- Approved existing-project cancellation QA: setup fixes reloaded in the same 0113 instance; API/UI 200 and all four workers healthy; no active jobs, no pending auto-start grants, six historical fences intact. Fresh same-project 70bc1acc-6cf1-5600-87b0-af80b470b9af had real interpretation and recognized approved runtime/median readiness, but missed the explicit natural-language frozen ID. Source parser expanded and tested (13 tests). Same-lineage pending revision 0310fc18-bc46-5916-a194-6f66aa9583a1 retained the exact ID via canonical wording; two paid previews returned OBJECTIVE_PREVIEW_INVALID strict constraint grounding, no automatic retry, execution approval, admission or native guest.
- Astra RCA and QA continuation: exact scope pin grammar fix 13 tests; strict grounding prompt/known span presentation fix 23 tests; actual Luna overflow at explicit_constraint_quotes (6 accepted vs 24 offered) fixed with a 24-quote bound and exact-quote validation intact, 24 tests plus OpenAPI parity. Live Luna retest accepted. Owner dataset action had divergent frontend gate; 85 tests, HMR verified, button attached same frozen version and produced 61b7de4b-fe6b-565d-89fe-b3752fc1a27e. Independent review wait traced to exact comparator wording scoring MAE on same 215 cases being misclassified; no baseline/resource binding. Current worker log does not contain the historical signature error. Narrow comparator case fixed, 14 tests; live recovery not yet verified.
- Live registered-cancellation QA, exact 83ddf242-f2e6-5110-b0d2-a09abb0140c8: unchanged revision rederived training-median attestation, independently approved the frozen 215-case package. Actual native candidate guest present for comparison 0ac27c1f-55da-522f-bb3e-997aedb1369a. Actual UI confirm returned 422 VALIDATION_FAILED before command (strict UUID input rejected the valid JSON string); no cancellation accepted. Normal completion independently scored 7.451888441080405 vs median 15.49706976744186 MPa MAE, threshold met, no revision. Field-local JSON UUID fix in source, 44 focused tests incl actual FastAPI POST plus invalid, stale and wrong-scope checks. No additional run, no active teardown pass, no rollout of this latest fix.
- Optional planning for the same live QA exceeded methodology/questions/success_criteria character bounds; strict rejection and approved builder fallback recovered. Exact score and stopping decision matched the durable records; both native guest names were absent after normal completion. Neither is proof of cancellation teardown. The checkout already emits schema-derived planner limits; no separate paid run for this optional fallback.
- Active sandbox cancellation live-verified on local 0113 with UUID wire fix: exact QA plan 395dbc7d-609c-5c7e-aaec-675e893263a9 / comparison 03d95b77-9ad4-5148-b9f0-b82c0a1aab45 entered Running isolated experiments / Candidate is running. Dedicated UI confirm accepted; final owner_cancelled, job fence 4, lease cleared, cleanup fence 3 recorded guest destruction at 07:29:12.643286 UTC. Exactly one phase; zero execution receipts and zero successor plans. Actual Experiments showed 0 of 1 verified scores. Prior 83dd score retained. Separate explicit-intent route fix has 31 tests, not deployed; this retest used same-lineage UI clarification instead.
- Independent native observer on exact cancelled 395dbc7d: queued fence 0 at 07:28:26.287Z, active fence 1 at 07:28:30.384Z, and both exact guest IDs absent after cleanup. No pre-cancel native presence sample for this retest; active phase was corroborated by UI and PostgreSQL.
- QA checkpoint: cancelled-run display confirmed live, without generic not-ready copy or Continue research; retained findings and zero scores remain visible. Worker recovery preflight: 8 recovery and 65 worker unittest cases passed offline. Current main checklist still distinguishes normal cancellation, historical lease recovery, and the 0113 scratch worker interruption to be run.
- Added offline native cleanup regression: a transient teardown failure retries under a fresh fence; a stale attempt cannot settle; verified exact two guest IDs and no dispatch or scoring. Focused worker suites 21/21. Production worker and storage-retention scheduling remain separate gates.
- Isolated 0113 real investigation-worker interruption PASS: ordinary offline approval seeded synthetic investigation a0b4088c-55ac-486f-bc88-a0ecb2dc7d31 with one untouched criteria sibling. After hard stop and real lease expiry, replacement completed same investigation on attempt 2 (fence 1 to 4); old completion refused and no duplicate/redispatch. Only the scratch database and test-only role were removed; absence verified and disposable container stopped. No primary state, provider, native guest, artifact, or holdout touched. Current live-app native crash recovery and full E2E-14 gate remain open.

- Dec 17 local QA follow-up: guarded same-port reload healthy on 0113 with four workers and six historical fences. Live literature and custom-reference retests exposed exact-source and structured-workspace failures. See [canonical evidence and remaining gates](docs/RECURSION_QA_ACCEPTANCE.md#live-post-reload-findings). No external rollout, protected holdout access, or reference publication.

- Concrete reference QA: generated source version a688c2e31695 now stages only in the approved project namespace through the real UI, with a ready immutable artifact receipt. No evaluation was implied by saving. The separate frozen-dataset comparison is in plan setup; see the [canonical tracker](docs/RECURSION_QA_ACCEPTANCE.md).

- Live custom-baseline acceptance passed through the real UI: plan b5842c1e, 215 frozen Concrete development cases, ridge 9.4151 vs staged OLS 13.7587 MPa MAE, two sandbox receipts, independently scored, threshold stop. Refresh and report download verified. Reserved data stayed sealed; autonomous revision remains separate. See docs/RECURSION_QA_ACCEPTANCE.md.

- Dec 17 six-track QA: fresh NOAA CO forecast scored 2.3125 vs 13.0533 ppb MAE on 12 frozen development months; threshold stop was valid (not a revision). Separate no-code graph investigation overlapped the native job but returned a partial proof. Literature/PDF, native crash recovery, true assistive-technology checks and concurrent failure-isolation remain open. Exact receipts and limits are in the canonical tracker.

- Evening QA follow-up: fixed confirmed graph synthesis truncation with a guarded concise retry; the fresh UI retest's first synthesis produced a valid proof without code or data. Merged duplicate PostgreSQL readiness connections; local three-sample medians 857.4 -> 791.4 ms (overlapping ranges). See canonical tracker; no new approval scope or infrastructure.

- Release-candidate follow-up: six lanes resumed; fixed revision request-drift diagnosis, stale progress guidance and malformed retained evidence. Added evaluator-build and stopped fixture cleanup checks. Focused tests passed; no live change, second scored round, restart verification or deployment. See docs/RECURSION_QA_ACCEPTANCE.md.

- Isolated browser rehearsal: temporary Docker container started, but its exact live loopback guard stopped the run before schema or browser work. Verified cleanup of containers, networks and listeners. Added offline mismatch diagnostics; no isolation change or repeat attempt.

- Intelligence follow-up: audited 16 capabilities, confirmed the pinned first-gap behavior offline, fixed conditional fallback intent and ambiguous evidence IDs, and tightened local task registration. Known hypothesis-ranking and live cross-objective evidence gaps are tracked separately. Scratch PostgreSQL relay verified SCRAM and migration; API DB readiness still blocks the browser.

- Dec 18: isolated browser rehearsal passed. The real viewer opened the synthetic pending draft; no edit or execution actions appeared. This verifies only the read-only UI gate, not two-round research recovery.

- Dec 18 live QA: approved app/worker reload passed. Real Estate planning completed, and the new revision dialog bound exact frozen inputs without paying for another interpretation. Fresh independent review pending on revision 3 with normal, bounded automatic start; no verified scores yet.

- Dec 18: Real Estate revision 3 automatically started and passed independent setup. Its UI report identified a planning question that exceeded the schema limit. Both planner calls were rejected; no sandbox or score. No new run submitted.

- Real Estate rev 5: concise planning and candidate generation passed live; comparison_rejected stopped iteration 1 before a verified score.

- Dec 18: sandbox diagnostics and resource-aware candidate guidance now pass 79 targeted tests. Live retest still pending; historic candidate failure cause remains unproven.

- Recursion parallel audit: removed 3 unreferenced decorative components, 1 unused CSS rule and 4 unused imports after reference checks. Read-only AST and graph scans are not a complete semantic review. Local reload healthy; fresh Real Estate revision 6 stopped before run approval on a confirmed preview project-lock timeout.
- Dec 18 evening QA continuation: 67 targeted tests passed (preview, scoped routes, history, sandbox runner, revision). Advisory preview no longer takes a project write lock; dispatch checks are unchanged. Scoped history preserves first scores when optional receipt details are not authorized. Opt-in guest timing retains completed phases on failure. These fixes are not live-verified. Historical revision-7 worker cause and second score remain open. App-only reload awaits an idle confirmation; no new dispatch, spend or restart.
- Revision diagnostic follow-up: three pre-provider cancellation branches now log their existing allowlisted reason after durable fenced settlement. 14 feedback and two-round boundary tests passed; no admission or spending behavior changed. This does not establish the historical revision failure or live second-round acceptance.
- Dec 18 21:15 Central: approved app-only reload passed (web/API 200, exact OpenAPI, four running workers, existing schema 0113). Reopened Real Estate revision 7 in the actual UI without redispatch, independently verified MAE 6.294789 vs 6.335578 on 82 development cases and original receipt digests 63a5fd3a / e5946f70. The UI reports revision did not complete with no revised score. History readback is live verified; two-round revision remains open. No new paid action or infrastructure changes.
