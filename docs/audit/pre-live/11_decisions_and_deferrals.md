# Decisions and reconciled findings

## Final code pass

- Revisions `0047` through `0053` extend the current schema additively for tool audits, report provenance, worker health, staged artifacts, cancellation fences and import claims. Existing artifact and provider receipts retain their data. Rollback after new cancellation receipts or unresolved cleanup claims requires explicit reconciliation.
- The local V1 pilot uses a single worker scope per deployment and local HS256. The pinned static token-mean model supports the frozen semantic operator. Verify model coverage and retrieval quality on representative public or synthetic inputs during live acceptance.
- The original work order was used in earlier reconciliation. Its named local copy, the separate first audit and the V1.1 handbook remain unavailable in this checkout. The second audit, available specifications and existing first-pass evidence were used to reconcile the current coding work.

## December 3 follow-up compatibility

- `0044_holdout_download` keeps existing release objects and metadata. The evaluator regenerates short-lived capabilities from the registered exact versions. Activate the updated ranking identity policy before acceptance. A stored capability expires within two minutes and is sensitive until expiration.
- `0045_embedding_retry` preserves existing embedding reservations and cache rows. A known decline settles request consumption and zero output tokens before another attempt is admitted. Unknown attempts preserve their reservations. Settle or reconcile active attempts before downgrade because removing the columns discards cooldown and attempt linkage.
- `0046_embedding_quota_windows` preserves existing base window receipts and stores supplemental windows on new embedding attempts. Downgrade refuses to remove open supplemental receipts. Apply provider window configuration only with verified account limits.
- New report provenance is optional when parsing old manifests and excluded from old fingerprint calculation when absent. Existing report objects remain unchanged.
- A new planning prompt and tool contract changes model operation identity. Prior in-flight rounds that present changed inputs fail closed and require explicit reconciliation. Completed reports remain readable.

## Second audit materials and compatibility

The supplied `Recursion_V1_Second_Audit_Remediation.md` was read in full against commit `7d799f0fdc7ca0f29532423894d34b3beffe7b2b`. The second-audit ticket rows capture current findings and code state. The previous 23 findings below retain their historical reconciliation and link through the original tickets to second-audit evidence. The named original Markdown, separate first independent audit and V1.1 handbook were unavailable in this checkout. The repository feature audit, architecture specifications, database design and UI handoff provide accompanying context.

- Migration `0038_research_digest` preserves legacy receipt numbers. Compatible uncapped requests can reuse v1/v2 results. A stored output override from a time when overrides were unenforced is refused. Plan recovery before downgrading a database containing v3 receipts.
- Migration `0039_holdout_claims` leaves existing reservations and published releases intact. New release claims are scoped to their finalization and terminal attempts are capped. Dropping the claim table would lose recovery history. Project-prefix storage authorization is unresolved.
- Migration `0040_lexical_knowledge` preserves semantic metadata and admits lexical-only builds with paired null embedding fields. Reverting to mandatory metadata after lexical generations exist requires an explicit migration plan.
- Migration `0041_confirmation_eligibility` adds an aggregate control-role entry point and leaves original evaluator records and projections intact. The new publisher requires that function. The readiness probe checks its availability.
- Migration `0042_draft_round_input` pins new in-flight round inputs. Previous in-flight work first pins on replay, with saved task and request receipts continuing to guard changed inputs. Complete or reconcile outstanding rounds before removing the pin column.
- Migration `0043_draft_control_receipts` adds a control version and extends the existing command receipt vocabulary. The new browser and API use `If-Match` and `Idempotency-Key`. An older schema cannot represent the new receipt commands, so rollback is blocked by stored research receipts.
- The live sequence stays reserved. Keep the local single-project profile, the existing infrastructure stack and the agreed production OIDC deferral.

## Previous audit reconciliation

PostgreSQL remains the durable authority. OpenSearch indexes and MinIO objects retain their existing roles. Deployment uses scoped worker processes. Local HS256 is retained with tighter startup and proxy checks. The approved OIDC/BFF deferral covers PKCE, server-side session rotation and revocation, CSRF, shared identity and deployment TLS.

The durable draft contract pins its initial inputs at creation. Development can add candidates before Start. Changing initial inputs uses a new draft. Demo supports its existing PATCH and inline freeze calls. This keeps durable protocol IDs authoritative and leaves research-control revision handling as separate work.

Hosted embeddings are disabled while provider admission is incomplete. Vector and hybrid retrieval are required for full V1 and remain open. The comparative strategies, msearch optimization and representative performance measurements are conditional. No broader infrastructure or redesign was introduced.

The reading targets used for this pass include the complete supplied work order, the repository feature audit, architecture and database references, product goals, model runbook, AGENTS.md, UI handoff, planning and progress. The separate `Recursion_V1_Independent_Engineering_Audit.md` and the V1.1 handbook were unavailable under the named paths. The prior-audit IDs below use the work order's reconciliation. Source inventory is exhaustive for tracked input paths. Review of historical architecture material, the 42-point schema corrections and individual source lines is incomplete.

| Previous ID | Tickets | Original disposition | Second audit follow-up |
|---|---|---|---|
| P0-01 | C01, C20 | Durable defaults and configured scope added. Automated bootstrap and supervision remain. | N11 adds scoped commands, readiness probes and bounded restart. Worker health and bootstrap remain. |
| P0-02 | C16, C17 | Knowledge search and official experiment ranking remain separate. Vector/hybrid experiment path is open. | N04 and N05 establish BM25 knowledge and optional static token mean. Scoped advanced evidence tools and quality acceptance remain. |
| P0-03 | C05 | Protocol/backend enforced in development, validation and confirmation. Exact engine settings and build provenance remain. | N06 enforces development constraints. N09 still needs immutable engine and build provenance. |
| P0-04 | C06, C07, C15 | Existing independent aggregate metrics retained. Measurement eligibility remains open. | N06 and N08 retain measured eligibility and N09 publishes confirmation sample counts and aggregate eligibility. |
| P0-05 | C07, C08 | All-ineligible handled. Invalid baseline, stalled scoring and long lease risks remain. | N08 records both final scores even on ineligible confirmation. Full interrupted worker lifecycle remains. |
| P0-06 | C10, C11 | Effective operation digest and settlement result checks added. Atomic multi-dimension receipt remains open. | N02 forwards effective cap and persists v3 identity. N03 adds known-decline receipts. Quota periods remain. |
| P0-07 | C12, C13 | Hosted embeddings gated. Known quota wait and intentional pause handled. Shared policy/uncertainty incomplete. | N03 chat retries are bounded and N04 allows knowledge without hosted embeddings. Embedding retry parity remains. |
| P1-08 | C18 | Transient LangGraph checkpoints plus durable task receipts. Cumulative limits and replay evidence remain. | N10 pins active round inputs and fences controls. Cumulative limits and full crash coverage remain. |
| P1-09 | C19 | Baseline tool and citations exist. Scoped evidence tool registry remains. | N04 keeps the baseline grant. Typed, scoped advanced research tools remain. |
| P1-10 | C09 | Development review network I/O moved outside the transaction. Import transaction review remains. | N07 adds release claims and keeps storage operations outside the claim transaction. Import review remains. |
| P1-11 | C20 | One configured project profile added. Bounded multi-project execution and reconnect remain. | N11 adds scoped worker commands and bounded restarts. Durable worker heartbeat and lifecycle health remain. |
| P1-12 | C08, C21 | Existing queue fences retained. Temporary index and artifact orphan recovery remains. | N07 and N08 improve release and evaluation terminal states. Artifact and index lifecycle recovery remains. |
| P1-13 | C09, C21 | Findings delivery has short claims and strict remote version checks. Rebuild and cleanup remain. | N04 isolates findings from hosted embedding requirements. Rebuild and cleanup remain. |
| P1-14 | C03, C04, C23 | Explicit durable capability and minimum-gain validation. Research command receipts and complete UI parity remain. | N12 adds draft pause/resume compare-and-set and receipts. Remaining mutation and UI parity are open. |
| P1-15 | C24 | Local guard updates applied. Shared OIDC remains deferred. | N12 limits proxy body size and time. Production OIDC and live authorization acceptance remain separate. |
| P1-16 | C15 | No-selected-candidate outcome renders safely. Full provenance remains. | N09 shows report reason, stage and baseline recommendation. Full provenance remains. |
| P1-17 | C02 | Workflow and build definition added. npm lock and stock Vite/Vitest remain blocked by the cache. | N01 uses source build by default. Managed npm registry access still blocks the lock and standard verification. |
| P1-18 | C14, C24, C26 | Source isolation recognized. Real negative checks and pre-seal object boundary remain. | N07 fences database release publication. Same-project storage release access remains broader than exact-object scope. |
| P2-19 | C27 | Refactoring confined to the new runtime policy and digest seams. | Changes remain in existing services and persistence modules. Full source semantic review is incomplete. |
| P2-20 | C28 | Existing retrieval batching retained. Performance instrumentation and measurement deferred. | No representative latency measurements were run. N06 uses deterministic policy tests for latency eligibility. |
| P2-21 | C22, C23 | Filter before SQL limit and paginated activity. SSE and remaining catalog/UI list review open. | N12 adds proxy bounds and transport guards. Remaining catalog and live SSE/UI acceptance are open. |
| P2-22 | C04, C11 | Existing draft candidate cap hashing preserved. Minimum gain checked and versioned model digest added. | N02 binds effective transport identity. N12 adds research control receipts. Document immediate-start input policy. |
| P2-23 | C16 | Bounded cache decoding added. Versioned general profiles and immutable attempt lineage remain. | N05 marks the static-token profile explicitly. Additional frozen profiles and no-signal coverage remain. |
