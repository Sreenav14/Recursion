# Prototype and design verification

**Reviewed baseline** · `3423d2073846148daa7a82284982657610058354`  
**Attachment SHA-256** · `71ead5f2aa59b1461be9e10ae7ada8755443bcc9be7733a3e13445035d2810c2`

## Review walkthrough

Open [prototype.html](prototype.html) directly in a local browser. It is a self-contained file with simulated state, no external dependencies and no backend. Refresh starts a fresh preview session.

1. **Controlled computation.** On Home, choose the deduplication example and review its plan. Advanced settings contain the threshold. Approve the simulation, advance once, and see both work lanes active with evaluation waiting. Advance again to see a below-threshold issue and a follow-up specialist. Switch to Round 2 or the event log and inspect the new specialist under Agents.
2. **Compare and confirm.** Open Experiments and filter by confirmation before the pair is sealed. Advance through development and validation, then confirmation. Findings distinguishes the simulated outcome and offers a JSON export marked simulated. Pause or cancel an active example to see the safe-point transition.
3. **Retrieval.** Start the retrieval example. Approval requires the example frozen resources. Its threshold is a strict absolute percentage-point gain. Raise the threshold to 20 to exercise the keep-baseline branch without confirmation.
4. **Scope and unsupported input.** Switch to the second project and review history. Enter an unrelated objective to see the unsupported-method result. Use Settings to inspect the light theme.

## Visual reference mapping

| Reference in archive | Retained or refined in the prototype |
|---|---|
| 01 Home | Graphite/lime composer, plain-language objective, starter examples and explicit plan review. |
| 02 Plan | Clear research brief, specialist, constraints and explicit approval. Technical threshold under Advanced settings. |
| 03 Research | Scoped title and controls, committed activity count, distinct confirmed and observed metrics, parallel lanes, rounds and decisions. |
| 04 Inspector | Right-hand drawer with labeled safe metadata and focus return. |
| 05 Experiments | Stage-filtered and direction-sorted comparable table, with baseline identification and evidence links. |
| 06 Findings | Outcome, report gating and clearly marked simulated export. |
| 07 Retrieval plan | Frozen resources blocker and explicit strict absolute-gain semantics. |
| 08 Mobile | Wrapped navigation, stacked sections, container-scrolling table and full-width inspector below desktop sizes. |

## Evidence from this review

| Check | Result and boundary |
|---|---|
| Original archive browser evidence | Original verifier and 19 recorded passes inspected. Results apply to the archived prototype. |
| Refined prototype | Ten offline DOM scenarios passed using the existing frontend jsdom dependency. Covers navigation, blocked objective, native-dialog handler logic using a shim, concurrent lanes, pause/cancel, iterative follow-up, scope, stage comparison, and export trigger. Browser rendering and native behavior require browser verification. Local Chromium-family screenshot attempts produced no output, so no updated screenshots are claimed. |
| Original computation tests | All eight standard-library tests passed locally. They exercise reference correctness, workload bounds, reproducibility, admission, validation and confirmation logic. The tests deliberately avoid asserting timing superiority. |
| Two-domain executable design probe | The existing three-question lexical diagnostic scored baseline Recall@10 **0.6667** and candidate **1.0000**. This is development evidence only. The deduplication reference executed registered algorithms with seven timing repeats, selected the ordered dictionary on local synthetic validation, and confirmed that pair on distinct public fixture inputs. All three computation manifests differed. The two methods used the same small selection interface with different units, directions and thresholds. The probe verified both a strict retrieval rejection and a cross-manifest denial. Results establish contract fit on local evidence. |
| Integrated verification | Worker dispatch, DB grants and concurrency, live retrieval confirmation, MinIO integrity, model policy, browser viewport/zoom and accessibility, multi-user usability and production performance remain pending. |

Reproduction from the repository root, using the existing local environment and an extracted copy of the attachment:

```powershell
node docs/design/research-redesign/verify-prototype.cjs
$env:PYTHONPATH = 'src'
.venv/Scripts/python.exe -B docs/design/research-redesign/verify-domains.py .local/redesign-review/Recursion_Research_Redesign/reference
Push-Location .local/redesign-review/Recursion_Research_Redesign/reference
../../../../.venv/Scripts/python.exe -B -m unittest -v
Pop-Location
```

Local computation timings vary by machine and load. The diagnostic uses public seeds and same-process code. Independent production access, isolation, timing-slot enforcement, approved budgets, restart recovery, and equivalent end-to-end execution through both real adapters require Phase 3. The archive's report claims do not substitute for those checks.

## Repository-backed research

### Interactive visual references

Each link opens a clean example state in the standalone prototype. Use the graphite/lime reference layout at desktop and narrow widths. These are interactive references. A new screenshot or native browser playback is pending.

| View | Visual reference and review cue |
|---|---|
| Attach | [Objective with example repository](prototype.html#reference/attachment) · Attachment stays beside the objective. Choosing a real file shows its name and the availability boundary. |
| Scope | [Repository plan and included paths](prototype.html#reference/scope) · Inspect the export path, catalog substitute, scoped tests and excluded admin UI. |
| Blocked baseline | [Baseline mismatch](prototype.html#reference/blocked) · Scope stays visible while mismatch explains why candidate execution is disabled. |
| Concurrency | [Two lanes and adaptive response](prototype.html#reference/activity) · Examine internal discovery, supplied external reference, first experiment and a separately admitted specialist. |
| Evidence | [Internal, external and failed experiment records](prototype.html#reference/evidence) · Inspect source provenance and the rejected candidate. |
| Compare | [Candidate comparison](prototype.html#reference/experiments) · Faster but behavior-changing candidate stays in development history and is excluded from the validation cohort. |
| Diff | [Source map and unified diff](prototype.html#reference/diff) · Inspect exact source path and illustrative integration checks in the split view. |
| Recommend | [Final recommended patch](prototype.html#reference/patch) · Review confirmation separately from integration and follow the link to the diff. |
| Stale target | [Recommendation blocked by source drift](prototype.html#reference/stale) · Confirmed experiment remains visible; patch recommendation is withheld. |

### Acceptance and verification plan

| Requirements | Static or offline evidence before integration | Authorized later checks |
|---|---|---|
| **1–3 · Immutable intake, discovery, scope** | Preview demonstrates attachment and source/scope inspection. Real archive handling tests must verify normalization, unsafe names/types, archive bounds, hash reproducibility, symlink/case collisions and no scripts. Pin test manifests and reject missing dynamic dependencies, ambiguous call paths and stale scopes. | Verify scoped permissions on API, Postgres, MinIO and derived indexes; interrupt a staged upload and confirm exact snapshot survives restart; test representative project layouts and unresolved edges. |
| **4–5 · Minimal assembly and equivalence** | Preview shows the mismatch gate. Build an offline first-party fixture and compare original-path reference against minimal slice on ordinary, duplicate, missing, empty and error cases. Perturb the harness and require admission refusal. Record runtime identity, real versus substituted boundaries and performance coverage. | Validate the reference under approved execution policy and verify matched measurement environment. Confirm full environment is provisioned only when the scoped hypothesis requires it. |
| **6–7 · Research and dynamic specialists** | Preview depicts internal/approved external evidence and evidence-triggered specialist admission. Test safe citation fields, replay, tool/path denial, cumulative quotas and tasks that start before results arrive. | Verify approved external transfer policy and data minimization only after connector authorization. Test lost worker/lease and restart with committed work. |
| **8–11 · Candidates, independent results, memory and isolation** | Preview gates confirmation and retains failed candidates. Use first-party fixture negatives and fake clocks to test out-of-scope diffs, changed harness, comparable cohorts, correctness before speed, stale fences, run cancellation and retention. Test that an opaque private receipt never supplies planner inputs. | On authorized isolation test hosts prove default-deny egress, no credentials/control sockets, filesystem/process boundaries, CPU/time/memory/output enforcement, cleanup, cross-attempt isolation and no trust in candidate-supplied score. Require separate sign-off before executing uploads. |
| **12–13 · Mapping and integration** | Preview shows a diff, pending integration, validated recommendation and stale target. Test clean versus ambiguous source mapping, exact patch-byte digest, wrong base, harness-only change and failed integration. | Run scoped tests against the exact patch on a disposable copy for two distinct first-party projects. Check caller semantics and record original tree digest unchanged. Drive real recommendation and exact-byte download from persisted evidence. |
| **Usability and browser** | DOM scenarios cover both happy and blocked paths and nine visual reference entry points. | Check keyboard/dialog focus, screen reader labels, narrow viewport and diff scrolling, desktop and mobile screenshots, zoom, light/dark contrast and first-time task completion. |

This extension passed 15 offline DOM interaction scenarios. The browser is not a sandbox for arbitrary uploaded code. The preview reads only the selected archive's name, and its graph, timings, tests, external evidence and patch are illustrative. It has no repository or connector integration. Architecture tests and all authorized later checks in the table are pending implementation.
