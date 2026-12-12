## Step 1 objective intake

Use the existing interpreter and versioned intake API. Keep unresolved objectives pending until an exact-input interpretation is validated. Defer downstream research work.

## Fix 1 local startup

Keep `research dev up` as the supervised startup command. Use the selected primary and its existing scoped logins, with process configuration in the repository and credentials in current-user DPAPI storage.

## Fix 2 objective interpretation

Use the normal objective preview endpoint and the configured Luna gateway. Reuse the local one-use approval for the exact validated request. Keep interpretation separate from saving or starting research.

## Fix 2 UI consent

Offer interpretation-only consent in the shared objective preview on the new and pending-plan screens. Keep the owner spending permission and use the existing preview endpoint and model gateway.

## Fix 4 downstream planning context

Pass the validated saved objective review into the existing planner and specialists. Use saved success criteria for specialist assignments and hypothesis ranking. Verify the saved memory plan with stub responses and leave research execution gated by its existing approvals.

Use the existing research approval contract for ordinary model research. Keep promoted-profile limits for automatic restricted experiments and use the configured host allowlist for opted-in public reference reads.

Discover active projects for the promoted research worker through PostgreSQL. Use the same project discovery for job polling, heartbeats and Kafka routing. Review criteria from the saved objective interpretation and retain the legacy criteria fallback for older plans.

## Recursion acceptance checklist · 2026-12-11

| Requirement | Current implementation and evidence | Remaining defect or next verification | Result |
| --- | --- | --- | --- |
| 1. Shared recovery | The primary discovers active project IDs under the dedicated research login. Seven current project heartbeats, two original jobs at attempt one, Kafka offsets 20 and 21. | Startup can announce readiness before the research heartbeat. Test broker failure during a real claim separately. | Live recovery passed |
| 2. Simple intake | A saved plan can run without a dataset. The UI now distinguishes offline review and provider consent. | Technical settings and manual model opt-in remain. Recheck the revised UI in a browser. | Partial |
| 3. Requirements | One interpretation request now asks for resource needs, purpose and necessity. Preview and saved plan display the signed list. Controlled responses verified reuse by planner and specialist. | Check new Luna output in the next authorized preview. Acquisition is tracked separately in row 4. | Offline checks passed |
| 4. Acquisition | Reviewed needs drive project reuse and consented discovery. SJ_Test document storage and search are enabled. Registration, duplicate replay, indexing and version retrieval passed in a rollback probe. | Verify permanent retention across two authorized live runs. API interruption before queueing requires registration retry. Redis content, automatic freshness checks and continuation after missing inputs remain open. | Partial |
| 4a. Numeric datasets | SJ_Test import-only access is enabled. Both registered NOAA series passed download, preparation, scoped queue reuse, freeze and replay in rollback tests. The UI attaches the exact version and requests a new review. | Verify permanent publication on a relevant live plan. Additional sources, synthetic generation, independent holdout preparation and unattended revision after browser closure remain open. | Partial |
| 5. Evaluation design | Both revisions reviewed four original success criteria. | Listing criteria does not evaluate designs against them. | Partial |
| 6. Specialists | One live agent-memory specialist completed. Offline tests inspect both saved-review prompts. | Multiple specialist disagreements and mid-study recovery need live evidence. | Partial |
| 7. Investigation | Two explicitly unverified hypotheses were returned. | No quotes, comparative measurements or supported recommendation. | Partial |
| 8. Sandbox | Investigation-only mode avoided execution. | No available Python experiment for this project. Verify authorized isolation and cleanup on an eligible project. | Not exercised |
| 9. Independent evaluation | The criteria receipt explicitly reports no scoring. | No live independent evaluation of the proposed designs. | Open |
| 10. Revision | A work-limit change reused the saved understanding on revision 3. | No improvement loop authorized in this test. | Partial |
| 11. Outputs | The API returned hypotheses and resource gaps. Future reports omit unrelated benchmark warnings. | Historical receipts are unchanged. No verified final answer. | Partial |
| 12. UI | Offline outcomes are distinct from live study results in component tests. | Confirm live rendering and blocked states. The control flag alone does not show completion. | Partial |
| 13. Reproducibility | Restored the historical V1 references and generated OpenAPI. Local suites and migration checks are recorded in progress.md. | Remote Linux workflow has not rerun. Private owner credentials and local runtimes remain machine-specific. | Partial |

M1 and M2 live acceptance remain open. This M3 recovery covers ordinary investigation only. Scenario A was exercised with limited tokens. B–F have no new end-to-end acceptance in this audit.

### Reference and startup follow-up

Update to rows 1–7 and 11–13 above. Startup now checks the scoped login and waits for the first successful shared research health sweep. Direct public reading is enabled locally for three approved hosts and still requires consent on each run. Recheck the new investigation methodology and resource suggestions in a future authorized live run. The prior study remains unverified. No changes to dataset workspace permissions, Python enrollment or independent evaluator authority.
