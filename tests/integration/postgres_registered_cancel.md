# Registered Python cancellation rehearsal

Opt-in only. Use the **existing disposable** `recursion_acceptance_072` database,
already at 0113, with no application, research, execution or evaluator workers
pointing to it. Never target the primary database. No guest is started.
Use a fresh synthetic workspace/project/owner and generated IDs; never copy
projects, approvals, datasets, manifests, credentials or holdout rows.

## Prepare the inert claim

Use the role-separated adapters below. Keep synthetic Postgres bootstrap, claim
and assertions in one transaction when driving them through an existing
transaction-scoped test connector. Do not assume the normal production
connection factories have this property: if they commit, the rollback probe
does not clean their setup, and the isolated database needs its own approved
fixture cleanup lifecycle. Use test-only, project-scoped versioned object stores
for generated feature/case/manifest objects; a Postgres rollback does not undo
object writes. Never replace object-store assertions with fabricated pins.

1. After the explicit disposable guard, use the same synthetic account/workspace/
   project bootstrap pattern as `tests/e2e/restricted_acceptance_seed.py`, but
   **do not** use that harness's integer binding/cohort inserts. Use standard
   intake and Python plan-review methods for a fresh CPU-scalar synthetic project.
2. Normalize synthetic numeric rows through
   `evaluation.development_inputs.prepare_development_inputs`, then use
   `ScopedDevelopmentPublisher` and `register_development_dataset` from
   `evaluation.numeric_dataset_registration`. These create exact feature/case
   versions and independent development metadata, with no holdout required.
   Bind the resulting version to the synthetic plan through the normal intake
   revision method; use `PythonPlanReviews.request` for exact review.
3. Use the existing test-compatible approved runtime catalog registration/review
   path and `prepare_owner_python_reference`,
   `publish_python_baseline`, and `settle_python_baseline_package` for the
   deterministic training-only scalar comparator. Exercise the normal package
   review; runtime cache presence alone grants nothing.
4. Supply a harmless synthetic test-workspace result through the existing
   fake-model seam (`build_local_objective_runtime(completion_fn=...)`, pattern
   from `tests/e2e/python_campaign_acceptance.py`). Do not dispatch to a provider.
   Preserve normal workspace completeness and exact plan policy checks.
   Run evaluator/control callbacks in test process only:
   `build_candidate_manifest_publisher` → `request_candidate_registration` →
   `register_next_published_candidate` → `review_generated_profile` →
   `ObjectResultTransport.bind_reviewed_comparison`.
5. Publish test role-scoped readiness using
   `ObjectResultTransport.record_object_readiness`; use
   `ObjectResearchExecutions.admit_next_approved` and the execution transport's
   public claim path (`claim_execution` inherited from `RestrictedTransport`)
   for one exact comparison. **Never invoke the runner on the claim.**

## Assert before any guest operation

Use existing test operator credentials (do not grant additional roles). Execute
the guarded `postgres_registered_cancel.sql` with psql variables
`-v workspace_id=… -v project_id=… -v plan_id=… -v owner_id=…` while the claim is
fresh. The SQL rolls back the cancellation and cleanup assertions. The SQL file
expects to control its own transaction when invoked by psql; if integrating it
into a transaction-scoped Python fixture, invoke its guarded assertions on that
transaction rather than nesting the provided BEGIN/ROLLBACK.

Stop if the exact v2 comparison cannot be admitted through the existing
rehearsal adapters. No direct inserts into the protected approval, profile or
execution-phase tables and no disabling triggers or RLS. The legacy integer
rehearsal and mock worker regression do not independently close this gate.
