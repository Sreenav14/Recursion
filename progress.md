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
