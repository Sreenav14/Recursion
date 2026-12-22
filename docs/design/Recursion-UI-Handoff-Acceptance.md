# Recursion UI handoff acceptance

Baseline on recursion-integration-stabilization: Vitest 3.2.7, 33 test files / 341 tests passed (92.61s) before the integrated redesign. This is jsdom evidence, not browser or campaign acceptance. Run again on the integrated revision. The frontend defines test, typecheck and build scripts, but no lint script.

| ID | Existing evidence to reuse | Remaining acceptance |
| --- | --- | --- |
| 01 | ResearchScreen and appKeyboard.contract | In a browser, keyboard-submit a blank question and verify accessible validation and no start request. |
| 02 | ResearchDocument, RepositoryAttachment and ResearchWorkspace | In a disposable draft, attach/remove/refresh; compare UI state with the saved revision and verify failed-save recovery. |
| 03 | ResearchWorkspace, ObjectiveResourceReadiness and client.contract | Change approach and edit inputs in a draft; verify invalid bindings are explained and an older revision cannot start. |
| 04 | CampaignCommands, ResearchScreen and client.contract | Browser double activation and lost-response case: record one approved request identity, then reconcile without silently dispatching a new operation. |
| 05 | CampaignCommands and DurableCampaignActivity | Exercise only supported controls in QA. Reload and reconcile against server-confirmed state; otherwise record which pause/resume capability is unavailable. |
| 06 | events, scoped-reads and DurableCampaignActivity | Feed stable IDs to two fixture runs, replay duplicate and late events, then separately verify two real concurrent campaigns if supported. |
| 07 | ExperimentHistory, ResearchExperimentStudio and RunJourney | Verify two separately scored rounds in fixture presentation; live gate requires distinct receipt/score IDs that survive an authorized restart and agree across browser, API and report. |
| 08 | ExperimentHistory, ResearchHistory and RunJourney | Show a second-round interruption fixture; ensure round one remains visible and acknowledgement cannot modify the verdict. Live interruption evidence is separate. |
| 09 | ExperimentHistory and ResearchExperimentStudio | Verify tie, regression, zero denominator and changed split explicitly. Incomparable scope must not display a numeric improvement. |
| 10 | ProjectEvidencePresentation, ResearchWorkPanels and ResearchHistory | Compare a common stored result across chart/table/source/report and actual export; inspect units, direction, precision and provenance, including print preview. |
| 11 | ObjectiveRunViews, RunJourney and ProjectEvidencePresentation | Open existing proof and literature outputs; verify honest evidence/limitations, with no artificial baseline, dataset or scores. |
| 12 | ProjectEvidencePresentation, SetupReadiness and client.contract | Use missing source, expired artifact and denied role fixtures; separately check browser recovery actions and actual scoped denial. |
| 13 | WorkspaceResearchSearch, ResearchHistory and appRouting.contract | Browser search/filter, Back, direct URL and nonexistent run; verify selected scope, focus restoration and safe recovery. |
| 14 | appKeyboard.contract, Dialog and Tabs | Native browser 200% zoom, keyboard traversal, both themes and reduced motion. Record browser/device settings; viewport emulation and jsdom do not qualify. Forced colors and screen-reader speech remain separate native checks. |
| 15 | ResearchWorkspace and DurableCampaignActivity | Render long identifiers/titles and long event lists; at narrow widths verify document scroll width, readable content and accessible controls. |
| 16 | smoke and appRouting.contract | Verify actual production build with isolated empty workspace; no fixture identity, canned counts/scores or timer-driven progress. |

The files above are starting points, not claims that each compound scenario already passes. Mark acceptance only once the individual pass conditions have evidence. Use deterministic fixtures separately from live campaign records; do not use drivers that load historical protected holdout bundles.

## Browser evidence

Capture Home, Review plan, Dashboard, Live, interrupted study and Findings at 1440×900 and 390×844. Spot-check 320, 600, 768, 1024 and 1280 px widths, plus a short laptop viewport. Record route, viewport, theme, browser zoom, observed result and screenshot reference. A 390 px viewport is not evidence of actual 200% zoom. Keep screenshots and exports scoped to QA or explicitly authorized records.

Prototype source was available, but interactive comparison is open because the browser blocks opening its local file URL. No screenshots, browser approval, real restart or live dataset use are claimed by this baseline.

## Evidence log template

- Journey / revision / fixture or live:
- Steps and expected result:
- Observed result and screenshot, API status, score, receipt or export reference:
- Remaining qualification:

## Integrated signed-in browser evidence

The integration lead verified the following read-only scenarios in the running application. These are partial journey checks, not full acceptance.

| Journeys | Observed | Still open |
| --- | --- | --- |
| 01, 14, 15 | Home at 1280 px and 390 px has one h1, one main and no page-wide horizontal overflow. Plain Enter inserts a newline without sending a request; start remains disabled without context. | Empty keyboard submit and accessible validation, full keyboard traversal, native zoom and motion coverage, long/large content stress. |
| 13, 14 | Search opens and closes, returning focus to its trigger. | Filter selection, Back, missing-run recovery and complete search journey. |
| 07–10, 13–15 | Direct Real Estate revision 7 URL with `?view=experiments` reopened after a verified restart of the application and all four workers: API/web returned 200, all four replacement worker PIDs were healthy, and schema was unchanged. The first independently scored round and its receipts persisted. In the table, baseline MAE 6.294789 vs candidate 6.335578 across 82 cases; exact delta +0.04078886 (worse). The revision is unscored. Receipts beginning `63a5fd3a` and `e5946f70` are both visible. Light/dark switching retains the score; 390 px has no page-wide horizontal overflow. | Scored successor, controlled interruption, two independently scored rounds surviving restart, comparison fixture edge cases, chart/evidence/export equivalence and full accessibility checks. |

The exact ZIP was extracted and its members matched the standalone attachments; the complete Markdown and HTML source were reviewed. The browser rejected the prototype’s local file URL, so interactive reference fidelity was not signed off. The existing no-spend sorting draft, revision 2, was opened by its saved link. It preserved the objective, displayed Objective interpretation pending, and stayed unstarted with no execution dispatch. No active campaign was mutated for these checks.

- Follow-up at 390 px: mobile navigation opened, closed by keyboard, and returned focus to Open navigation with no horizontal page overflow. The mobile menu was initially 44 x 36 CSS pixels because of the shared compact Button style. The scoped header rule now measures all three controls at 44 x 44: Open navigation, Search research plans, and the theme switch. This is not native zoom, forced-colors, or screen-reader evidence.
- Integrated frontend follow-up: TypeScript passed, all 346 tests in 35 files passed, and the local production build succeeded. No deployment. This is regression evidence, not full live acceptance.

- Live follow-up: opened Real Estate revision 7 from the scoped History list and used browser Back. Both workspace and project selections and the saved-plan list returned. Downloaded the scoped JSON from Outputs and matched displayed MAE (6.294789 / 6.335578), 82 development cases, delta +0.04078886, both full receipt hashes, and the unscored revision outcome to the exported experiment history. This proves JSON parity for one real run, not chart parity or a scored successor.
- Streaming regression: a newer authoritative status no longer borrows the timestamp of an older event with a different status. Five focused tests passed; live disconnect and recovery remain open. Home now warns that refresh clears an unsaved objective; four smoke tests passed. Unsaved attachment persistence is not supported by the current draft contract, and saved attachment removal/reopen remains unverified.
## Live UI audit, December 18

- Signed-in read checks: Home, Projects, QA workspace and project, scoped History (prior pass), Journal (empty), Inbox (no pending decision), Settings and explicitly labeled Sample. All five project sections and all seven Real Estate revision 7 research tabs opened; no panel alerts after the run loaded. This is not action coverage.
- Knowledge: existing 249-byte Markdown source opened at revision 1; search for concrete returned exactly one indexed excerpt with source-version attribution. Benchmarks listed five ready imports including NOAA CO/CO2, Real Estate and Concrete Strength. No new ingestion/import was started.
- **Failed: project artifact downloads.** Both existing generated-reference entries (a688c2e31695281b and dd80a805d0c8559a) returned HTTP 503 OBJECT_STORAGE_UNAVAILABLE, with request IDs req-7b7a1ab051994e389e516dfe85115391 and req-d92d182d2a37432aac5d37d28beada6a. MinIO container was healthy; this does not establish that versioned object reads or permissions work. Storage adapter hides transport and S3 errors behind one message. Root cause unknown; do not relax version or checksum checks. The separate run JSON report passed in the previous live check.
- **Loading-state finding:** on a cold run visit, tabs briefly said no assignments or workspace version before the existing records loaded. Settled views displayed the records. Native accessibility, saved attachment edits, live approval/cancellation/recovery, and a second independently scored iteration across restart remain unverified. No campaign or record changed.
- Follow-up: cold-reloaded Real Estate revision 7 separately on Agents and Outputs. Each selected panel showed Loading research run status instead of an empty result, then rendered the existing Python modeling specialist or retained workspace versions. No service restart or new campaign was needed.
- Artifact RCA: the running local API policy rejects regular-project generated-reference reads before contacting MinIO; the generic exception previously surfaced as 503. Source now distinguishes typed policy denial (403 on the artifact route) from ordinary storage errors (503); focused API regression passed. No permission changed and no API reload. Actual downloads await explicit exact-project read-only authorization and live verification.
- Integrated follow-up: TypeScript, all 350 frontend tests, and production build passed. The approved download reader is wired through the existing owner launch path, off by default and gated on the same exact staging project. Four focused storage tests passed. Live activation/retest still requires an idle-only reload.
- Approved live retest: the local API, frontend and all four workers restarted on the same ports; API/web returned 200, OpenAPI matched, database schema remained 0113, and infrastructure was not restarted. The scoped reader was activated for the one approved QA project through the launch environment only (default remains off). Both formerly failing artifact links downloaded through Reports. Files matched metadata exactly: 5,402 bytes / SHA-256 8b7eacab7fa481d140037b50568daf0cf598b9a52b49ff0d1f178b57682a892a and 7,006 bytes / SHA-256 ea832c568e256ba8ba25389046528201fc74281c88a5a952448bab122259295a. No new campaign or deployment.