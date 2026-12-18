# Recursion implementation and live verification

Act as the integration lead. Create exactly six subagents and run them in parallel. Implement fixes, integrate them and run the app. Do not stop at an audit or a plan. If concurrency is limited, queue the six assignments and report actual concurrency. Keep working on independent tasks while waiting on a dependency.

Work in C:\Users\sreen\OneDrive\Desktop\ReSearch\Recursion on recursion-integration-stabilization. Read AGENTS.md, the latest progress.md entries and docs/architecture/Autonomous_Experiment_Preparation.md first. Preserve all existing work, including untracked code. Inspect the working tree before distributing tasks. Do not reset, stash, switch branches or start from a clean checkout missing local changes. If using isolated worktrees, give every agent the same source snapshot including relevant uncommitted code, excluding secrets and local data. No deployment or push.

## Goal

Make the original saved concrete compressive-strength objective work through the normal UI, API, durable workers, isolated CPU execution, independent scoring, evidence-driven improvement and final report. Demonstrate transfer on an unrelated public regression dataset. Use the saved objective and constraints verbatim. Locate the correct workspace, project and current revision through authorized interfaces. Several projects share the same name. Never hardcode project IDs, objective keywords, dataset IDs, target columns, model names, approval outcomes or scores. Use typed capabilities, evidence, schema and project policy. Keep the model gateway interchangeable.

Treat prior results as leads. Concrete and real estate were prepared in memory. That proves neither registration nor independent evaluation. NOAA previously reached scoring but the candidate lost to its baseline. Do not claim automatic improvement from that run.

## Lead responsibilities

1. Own service startup, shared integration files, dependency locks, migrations, runtime configuration, live writes, approvals and progress.md. Only the lead restarts services or submits live jobs. Check Docker Desktop, supervisor logs, actual configured PostgreSQL, migration head, MinIO, OpenSearch, Kafka/outbox, API, web and four workers. Check host visibility before concluding a service is down. Avoid duplicate supervisors and preserve existing data. Back up before migrations.
2. Inspect effective configuration without printing any secrets. The user reports adding Brave. The previous local settings check did not see the expected key. Check the real configuration path, environment precedence, RECURSION_WEB_SEARCH_PROVIDER=brave and RECURSION_BRAVE_SEARCH_API_KEY reaching the research worker. Never copy credentials into source, logs, prompts or commits. UCI work must continue if Brave is unavailable.
3. Assign exclusive file ownership before editing. Lead owns src/research/api/app.py, shared contracts, composition roots and cross-cutting wiring. Have agents propose any shared edits to the lead. Agree on interfaces for source provenance, split receipts, review status, candidate metrics and stopping reasons. Integrate early and rerun the failing live step after each fix.
4. Respect per-run public retrieval, project storage, runtime and metering permissions. Use the existing approvals where valid. Never transfer approval across revisions, bypass independent review, expand host permissions silently or issue unbounded paid retries. Ask only for a genuinely missing decision, with the exact scope and cost. Follow AGENTS.md for new technologies or changes of role. UCI, legacy Excel and optional Brave are already approved.

## Six parallel assignments

### Agent 1 — Web and scholarly evidence

Own knowledge retrieval modules and their tests. Trace configured_search, brave_search and requirement_evidence. Verify reviewed public terms, redaction, per-run consent, deadlines, rate limits, deduplication, approved destinations and citation provenance. Distinguish unavailable credentials, no matches, unreadable sources and policy denials. Combine authorized scholarly and web evidence within budget. Search results are leads. Read and verify sources before citing them. Give the lead a small live probe and expected receipts.

### Agent 2 — Dataset discovery and registration

Own evaluation catalog, discovery, parsing and import modules and api/durable_content.py. Trace the actual UCI catalog response and source files. Rank candidates by objective, required variables, target, task and constraints. Validate source identity, license, types, units, missing values, duplicates and content hashes. Reuse compatible versions. Register through the existing scoped importer and verify persisted bytes and version receipts. Handle ambiguity explicitly. Never substitute synthetic data for requested empirical evidence. Coordinate split creation with Agent 3.

### Agent 3 — Splits, metrics and independent baselines

Own split and metric logic, reference proposals, python_baseline_setup, python_evaluation_packages and python_plan_review. Freeze a reproducible split before modeling. For unseen mixtures, group equivalent compositions across ages after unit normalization, retaining age as a predictor. Verify zero group overlap and fit preprocessing on training data only. Keep the final holdout inaccessible to development. Derive metric, units and direction from reviewed requirements and validated data. Expose assumptions for confirmation when ambiguous. Reuse or generate a compatible reference, validate it independently and bind approval to exact dataset, split, features, metric, code and runtime versions. Candidate agents cannot approve baselines.

### Agent 4 — Durable workflow and recovery

Own orchestration/dataset_setup.py, persistence/research_intake.py, persistence/research_runs.py and related recovery tests. Trace preparation through the new revision, feature receipt, review, authorization and queue. Replace reliance on browser polling or a short-lived background task with idempotent reconciliation using existing infrastructure. Handle duplicate delivery, expired consent, stale revisions, restart after import and failure between attachment and review. Surface precise blockers and a safe resume action. Prove one logical import, revision, review and job per authorized operation.

### Agent 5 — CPU execution and improvement

Own candidate development, execution workers, revision policy and report generation outside files assigned above. Validate the real guest input format, runtime packages, resource ceilings and matching baseline conditions. Compare simple and regularized references with a supported nonlinear candidate. Predeclare selection criteria, CPU cost measures, revision budget and stop conditions. Use development error analysis to generate and execute a substantive revision when justified. Reject cosmetic changes, regressions and leakage. Preserve the best admissible candidate. Score the frozen selection on the protected holdout only after selection. Produce reproducible artifacts, measured costs, citations, limitations and negative results. Never fabricate improvement.

### Agent 6 — Frontend and user journey

Own apps/web only. Verify objective preview, configurable output limit, draft preservation, structured error recovery and attachment of supported documents, datasets and repository snapshots through save and revision. Show what was actually used. Make discovery, registration, review, required consent, active jobs and recovery understandable. Show one actionable next step per blocker. Distinguish proposed approaches, executed experiments and independently scored results. Make refreshed pages resume from durable state. Preserve the existing visual direction. Exercise the browser journey with the lead and run frontend checks and production build.

## Live acceptance and evidence

- First reproduce the current failure and record the exact failing boundary. Use normal application paths. No manual database edits, fabricated receipts, mocked providers or standalone model scripts as acceptance evidence.
- Run an authorized Brave query through the research worker and verify a relevant approved page and a scholarly source reach the report. If blocked, identify the exact configuration or permission missing. Continue all unrelated work.
- Prepare the real concrete data, verify durable registration and reuse, demonstrate leakage checks, independent approval, sandbox receipts, baseline and candidate scores and actual revision decisions. Measure error in the documented units, CPU time and complexity. Show failed attempts too. Verify report numbers against stored evaluator receipts. A negative result is valid. A proposed experiment is not an execution.
- Repeat the complete path on an unrelated public numeric regression objective with a different schema and no task-specific code changes. Exercise fresh-project setup in an authorized isolated scope. Test restart and duplicate delivery in isolation without disrupting unrelated jobs. Verify that retries do not duplicate paid calls.
- Run targeted regression checks during development, then the backend suite, migration checks, frontend tests and production build. Verify real extraction where applicable. Record skipped checks separately. Keep progress.md short with changes, reasons, run IDs, measurements and remaining blockers.
- Return a compact scorecard with each gate marked live verified, offline only, blocked or failed. Include actual commands, artifact locations, plan revisions, dataset and split hashes, independent review and run IDs, scores, source links, costs where available and exactly what remains. Do not declare production readiness from passing tests alone. Do not wait for all six agents to finish before integrating working pieces.
