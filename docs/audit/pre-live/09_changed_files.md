# Changed files and implications

| Area | Files | Change |
|---|---|---|
| Bootstrap and build | `.env.example`, `compose.yaml`, `compose.durable-ranking.yaml`, `apps/web/Dockerfile`, `.github/workflows/offline-verification.yaml` | Durable defaults, scoped service commands, pending locked source build and non-live CI definition. |
| Runtime and identity | `workers/api/main.py`, `src/research/api/runtime_mode.py`, `src/research/api/auth.py`, `apps/web/serve-local.cjs` | Explicit demo, durable dependency validation, fail-closed hosted embedding gate, free-only configured chat, malformed bearer checks and proxy origin rules. |
| Campaign contract | `src/research/api/app.py`, `src/research/api/durable_reports.py`, `src/research/api/durable_inspection.py`, `src/research/persistence/campaigns.py`, `docs/api/openapi.json` | Pinned draft behavior, effective minimum gain, readiness and SQL-level pagination. |
| Ranking and evaluation | `src/research/api/durable_content.py`, `src/research/experiments/candidate.py`, `src/research/experiments/opensearch.py`, `src/research/persistence/validation_ranking.py`, `src/research/evaluation/development_review.py`, `workers/campaigns/main.py`, `workers/evaluation/score_private.py`, `infrastructure/opensearch/bootstrap-benchmark.sh` | Registered backend gate, development index namespace and credentials, stable sample and separate review claim and object I/O. |
| Research receipts | `src/research/intelligence/gateway.py`, `src/research/persistence/research_calls.py`, `src/research/orchestration/durable_draft.py` | Current request digest, legacy comparison, settlement check and scheduled quota window. |
| Reports and projections | `src/research/persistence/validation_selection.py`, `src/research/persistence/report_publication.py`, `src/research/knowledge/durable_findings.py`, `src/research/knowledge/opensearch.py`, `src/research/knowledge/embedding_usage.py` | All-rejected handling, scoped leased outbox, strict projection version conflicts and bounded cache decoding. |
| Browser | `apps/web/src/api/client.ts`, `apps/web/src/components/DurableCampaignActivity.tsx`, `apps/web/src/components/DurableDraftReview.tsx`, `apps/web/src/lib/types.ts`, `apps/web/src/screens/CampaignScreen.tsx` | Abortable cursor pagination, wait display and selected-candidate language. |
| Regression coverage | `tests/run_offline.py`, `tests/unit/test_pre_live_remediation.py`, `tests/unit/test_validation_selection.py`, `tests/contract/test_opensearch.py` | Fifteen focused additions and one unique-case discovery entry point. |
| Audit and guidance | `README.md`, `planning.md`, `progress.md`, `docs/audit/pre-live/` | Current gate, evidence and reserved execution plan. |

Migrations follow the applied history without editing it. `0028_review_leases` adds nullable tokens and expiry with an attempts counter for development reviews. `0029_research_retry` adds receipt digest versions and a nullable retry timestamp. Existing receipts retain version 1. The downgrade is guarded when version 2 receipts exist. `0030_outbox_leases` grants only the additional outbox update columns and adds a partial expired-claim index. Real schema application, grants, locking and backfill execution are pending.

The follow-up changes `evaluation/registered_validation.py`, `evaluation/holdout_reservation.py`, `persistence/validation_selection.py`, `persistence/report_publication.py`, `persistence/validation_ranking.py`, `persistence/research_calls.py`, `intelligence/gateway.py`, the API catalog and inspection modules, the API and campaign worker launchers, and the SSE hook. Migration `0031_validation_claims` persists bounded scorer claims and sanitized failure reasons. `0032_draft_wait_reason` separates retryable waits from terminal stop reasons. `0033_research_receipts` links completed provider operations to saved result receipts and persists route suspensions. Downgrading scorer claims would lose retry and failure evidence. Real rollback with stored data requires an explicit operator plan.

The latest follow-up adds `0034_holdout_release`, `0035_retrieval_constraints` and `0036_embedding_shared_quota`. Related changes include `infrastructure/storage/ranking_policy.py`, `infrastructure/storage/init_buckets.py`, `compose.local-retrieval.yaml`, `evaluation/protocol_policy.py`, `experiments/local_word_vectors.py`, `experiments/opensearch.py`, `intelligence/provider_approval.py`, `knowledge/embedding_usage.py` and the API, worker and campaign/benchmark UI paths. It regenerates OpenAPI with both constraint fields and the protocol operator. The reader accepts existing score artifacts unchanged for protocols without the latency constraint. The release migration requires updated ranking and evaluator policies and preserves existing vault objects and reservations. Rolling back a release or accounting migration needs a plan for references and reserved counter balances.

Migration `0037_query_eligibility` adds the query error-rate and provider-fee constraints to the existing validation function. The ranker, private evaluators, experiment projection and benchmark form use the new fields. The local word-vector exporter and compact loader support a pinned MiniLM token-layer asset under ignored `.local/local-retrieval/`. Downgrading the eligibility function leaves stored policy JSON intact and makes protocols with these new fields unavailable until the updated function is restored.

## Second audit changes

Exact paths against baseline `7d799f0fdc7ca0f29532423894d34b3beffe7b2b`. See the [ticket matrix](04_remediation_matrix.tsv) for current evidence.

- `README.md`
- `apps/web/.dockerignore`
- `apps/web/Dockerfile`
- `apps/web/compose.cached-assets.yaml`
- `apps/web/compose.local.yaml`
- `apps/web/package-lock.json`
- `apps/web/serve-local.cjs`
- `apps/web/src/api/client.contract.test.ts`
- `apps/web/src/api/client.ts`
- `apps/web/src/components/DurableDraftReview.tsx`
- `apps/web/src/lib/types.ts`
- `apps/web/src/screens/CampaignScreen.tsx`
- `apps/web/src/screens/ProjectScreen.tsx`
- `apps/web/src/screens/project/DurableKnowledgeTab.tsx`
- `compose.durable-ranking.yaml`
- `compose.knowledge-search.yaml`
- `compose.local-retrieval.yaml`
- `compose.model-proposals.yaml`
- `docs/api/openapi.json`
- `docs/audit/pre-live/00_summary.md`
- `docs/audit/pre-live/01_file_inventory.tsv`
- `docs/audit/pre-live/02_line_symbol_coverage.tsv`
- `docs/audit/pre-live/03_integration_edges.tsv`
- `docs/audit/pre-live/04_remediation_matrix.tsv`
- `docs/audit/pre-live/05_api_ui_matrix.tsv`
- `docs/audit/pre-live/06_database_role_matrix.tsv`
- `docs/audit/pre-live/07_worker_operation_matrix.tsv`
- `docs/audit/pre-live/08_test_evidence.md`
- `docs/audit/pre-live/09_changed_files.md`
- `docs/audit/pre-live/10_live_pending.md`
- `docs/audit/pre-live/11_decisions_and_deferrals.md`
- `infrastructure/opensearch/bootstrap-benchmark.sh`
- `infrastructure/storage/ranking_policy.py`
- `migrations/versions/0038_research_digest.py`
- `migrations/versions/0039_holdout_release_claims.py`
- `migrations/versions/0040_lexical_knowledge.py`
- `migrations/versions/0041_confirmation_eligibility.py`
- `migrations/versions/0042_draft_round_input.py`
- `migrations/versions/0043_draft_control_receipts.py`
- `migrations/versions/0044_holdout_download.py`
- `migrations/versions/0045_embedding_retry.py`
- `migrations/versions/0046_embedding_quota_windows.py`
- `migrations/versions/0047_research_tool_audit.py`
- `migrations/versions/0048_report_runtime.py`
- `migrations/versions/0049_worker_health.py`
- `migrations/versions/0050_staged_assets.py`
- `migrations/versions/0051_research_cancel_fence.py`
- `migrations/versions/0052_staging_cleanup.py`
- `migrations/versions/0053_import_claims.py`
- `planning.md`
- `progress.md`
- `research.md`
- `src/research/agents/contracts.py`
- `src/research/api/app.py`
- `src/research/api/contracts.py`
- `src/research/api/durable_reports.py`
- `src/research/campaigns/reporting.py`
- `src/research/cli.py`
- `src/research/evaluation/confirmation_worker.py`
- `src/research/evaluation/development_review.py`
- `src/research/evaluation/holdout_reservation.py`
- `src/research/evaluation/private_confirmation.py`
- `src/research/evaluation/private_import.py`
- `src/research/evaluation/protocol_policy.py`
- `src/research/evaluation/registered_validation.py`
- `src/research/experiments/local_word_vectors.py`
- `src/research/experiments/opensearch.py`
- `src/research/intelligence/gateway.py`
- `src/research/intelligence/langchain.py`
- `src/research/intelligence/litellm_adapter.py`
- `src/research/intelligence/model_runtime.py`
- `src/research/intelligence/postgres_quota.py`
- `src/research/intelligence/prompts.py`
- `src/research/kernel/runtime_build.py`
- `src/research/knowledge/durable_worker.py`
- `src/research/knowledge/embedding_usage.py`
- `src/research/knowledge/embeddings.py`
- `src/research/knowledge/opensearch.py`
- `src/research/knowledge/project_evidence.py`
- `src/research/orchestration/durable_draft.py`
- `src/research/persistence/report_publication.py`
- `src/research/persistence/research_calls.py`
- `src/research/persistence/staged_assets.py`
- `src/research/persistence/tasks.py`
- `src/research/persistence/validation_ranking.py`
- `src/research/persistence/validation_selection.py`
- `src/research/persistence/worker_health.py`
- `tests/e2e/private_benchmark.py`
- `tests/unit/test_api.py`
- `tests/unit/test_approved_retrieval_profiles.py`
- `tests/unit/test_confirmation_worker.py`
- `tests/unit/test_durable_v1_workflows.py`
- `tests/unit/test_gateway.py`
- `tests/unit/test_litellm_adapter.py`
- `tests/unit/test_pre_live_recovery.py`
- `tests/unit/test_pre_live_remediation.py`
- `tests/unit/test_private_confirmation.py`
- `tests/unit/test_report_publication.py`
- `tests/unit/test_research_operation_accounting.py`
- `tests/unit/test_validation_selection.py`
- `workers/api/main.py`
- `workers/campaigns/main.py`
- `workers/campaigns/publish_report.py`
- `workers/evaluation/import_private.py`
- `workers/evaluation/score_private.py`
