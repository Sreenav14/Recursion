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
