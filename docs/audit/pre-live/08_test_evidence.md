# Offline test evidence

## Final code gate

| Check | Result |
|---|---|
| `tests/run_offline.py` | 528 distinct cases passed. OpenAPI snapshot equality passed. |
| Frontend | The locked install, TypeScript, ordinary Vite production build and isolated Docker-mode Vite bundle passed. Vitest passed 20 tests. |
| Migration chain | `0053_import_claims` is the single head. Upgrade and downgrade SQL rendered offline. |
| Static checks | Compose source-build and cached-assets overlays, proxy JavaScript syntax and git whitespace checks passed. |

The new regression checks exercise scoped index results, tool grant revalidation, draft cancellation receipts, cumulative model limits, worker readiness states, import I/O outside PostgreSQL transactions, and exact-version staging cleanup admission. Storage, provider and SQL concurrency behavior in the exercised unit and contract seams uses doubles. Git and Alembic output establish the audited working-tree paths and migration chain. PostgreSQL grants and prepared statements, actual service recovery, rendered UI and assistive-technology behavior, and representative retrieval measures remain live acceptance. The historical audit sources missing from the checkout are listed in [compatibility and decisions](11_decisions_and_deferrals.md).

## December 3 follow-up

| Check | Result |
|---|---|
| `npm.cmd --prefix apps/web install --package-lock-only --ignore-scripts --no-audit --no-fund` | Passed with authorized npm registry access. Generated lockfile v3. |
| `npm.cmd --prefix apps/web ci --ignore-scripts --no-audit --no-fund` | Passed. Installed 228 locked packages. |
| Standard frontend typecheck, Vitest and Vite | All passed. Vitest ran 19 tests across four files. Vite built standard production and isolated `local-compose` bundles. |
| `tests/run_offline.py` | All 522 unique offline tests passed. OpenAPI snapshot equality passed. |
| Alembic `heads`, `upgrade head --sql`, `downgrade head:base --sql` | Passed with single head `0046_embedding_quota_windows`. SQL rendered offline. |
| Proxy syntax, Compose config and diff whitespace | Passed. Both the source-build and cached-assets Compose configurations parsed. |

Regression coverage adds authorization and byte checks for holdout download, current-fence checks around private scoring, scoped evidence tools, stored embedding cooldown and renewed attempt keys, and frozen report provenance. Transport and SQL behavior in these tests uses doubles. The stock Vite build and Vitest results replace the prior cached-compiler-only evidence. Real MinIO authorization, PostgreSQL transaction semantics, provider behavior and browser acceptance are pending.

## Second audit remediation

| Check | Result |
|---|---|
| `tests/run_offline.py` | 517 distinct tests passed, exit 0. OpenAPI snapshot equality passed. |
| Cached TypeScript 5.9 compiler | Strict application check passed for 52 files, including the changed report, knowledge and draft control screens. Vite config and Vitest sources were outside this fallback check. |
| `node --check apps/web/serve-local.cjs` | Passed. HTTP streaming behavior was not exercised. |
| Compose `config --quiet` | Source-build and cached-assets profiles parsed, with durable and optional overlays and placeholder settings. No images were built and no containers were started. |
| `alembic heads` | One head, `0043_draft_control_receipts`. |
| `alembic upgrade head --sql` and `alembic downgrade head:base --sql` | Both passed with the PostgreSQL offline dialect. SQL rendered to workspace-local files. This exercises migration ordering and rendering. Constraint, permission, transaction and locking behavior still require PostgreSQL acceptance. |
| Approved npm lock request | Default cache-only attempt returned `ENOTCACHED`. Retry with npm offline disabled returned `ECONNREFUSED` through the managed proxy at `127.0.0.1:9`. No lockfile was produced. Stock `npm ci`, frontend TypeScript, Vitest and Vite are blocked. |

The Python runner used cached CPython 3.11 and dependency search paths. A workspace-local temporary directory shim avoided the Windows sandbox ACL problem. Mocked SDK tests verify the forwarded output cap and unchanged operation replay. Mocked SQL tests verify stored 429 retry scheduling, separate attempt identity, charge accounting, and retry cap. Knowledge tests use the real API and index adapter with a mocked OpenSearch transport and no embedding transport. Development and confirmation tests cover disqualification despite gain, exact gain boundaries, report integrity, and preserved private evidence. Draft tests cover input pinning, stale version rejection, and scoped pause-response replay.

The suite verifies behavior at unit and contract seams. It has gaps in direct HTTP proxy streaming, PostgreSQL role and parallel locking behavior, cold restart through each process boundary, full protected release scope and automated visual/accessibility acceptance. Expected failure fixture logs and the cached Starlette TestClient deprecation warning appeared. The final suite reported no skips.

## Original audit baseline and follow-ups

| Check | Result |
|---|---|
| Baseline Python discovery | 467 cases passed, exit 0. |
| Final Python discovery and unique-ID assertion | 505 distinct cases passed, exit 0, via `tests/run_offline.py`. Discovery roots were `tests`, `tests/agent_evals` and `tests/integration`. |
| OpenAPI snapshot equality | Passed in the Python suite. The checked-in snapshot has 73 operations. |
| Alembic `heads` | Single head `0037_query_eligibility`, exit 0. |
| Alembic `upgrade head --sql` and `downgrade head:base --sql` | Both rendered successfully using the PostgreSQL offline dialect, exit 0. No SQL was executed. |
| Cached TypeScript compiler | Application source checked with strict types, `noUncheckedIndexedAccess` and bundler module resolution, exit 0. Vite configuration and Vitest test source excluded by this fallback. |
| Cached esbuild and Tailwind | Application JS and CSS built and parsed, exit 0. Bundling verified a single React runtime. This used the cached tools under `.local`. |
| `node --check apps/web/serve-local.cjs` | Passed, exit 0. |
| Compose `config --quiet` | Passed with the base, durable-ranking, local web, local retrieval and knowledge-search overlays, the durable profile and placeholder values, exit 0. |
| npm lock resolution | `npm.cmd install --package-lock-only --offline --ignore-scripts --no-audit --no-fund --prefix apps/web` failed with `ENOTCACHED` for registry metadata for `@tanstack/react-query`. The project cache also failed. Stock `npm ci`, `npm test` and the Vite build were not run. |
| Standard frontend typecheck | `npm.cmd --prefix apps/web run typecheck` failed because `tsc` was absent from the project's dependency directory. The cached application-source check above succeeded. |

The Python harness used cached CPython 3.11, the repository's cached package search paths, and workspace-local temporary directories created with `Path.mkdir` to avoid Windows sandbox temp ACL errors. The harness did not alter assertions or application behavior. It printed and compared the collected and unique test counts before running. No tests were skipped in the final unittest result.

Tests that call Docker or real storage are outside the discovery roots or are standalone files without a discovered test prefix. The CLI subprocess tests used synthetic benchmark scoring, fake transport or preflight failure paths. Expected failure-path log messages from poisoned jobs, an expired confirmation lease and intentionally invalid or unavailable model configuration appeared during the suite. FastAPI emitted a deprecation warning for the cached Starlette HTTPX test client.

New tests distinguish request identity, deployed mode admission, a protocol/backend mismatch before a protected read, stable seeded sampling, the development index family, filtered SQL query shape, an API cursor walk over a 250-row double, a review claim boundary, outbox transport and acknowledgement fencing, remote duplicate version handling, MRR tie-breaking, all-rejected selection, cache corruption and malformed JWT handling. The tests exercise contract behavior with doubles. PostgreSQL locking, statement semantics, OpenSearch version enforcement and browser behavior still need live validation.

Follow-up checks cover permanent and transient scoring failures, inconclusive publication eligibility, loss of a ranking lease before artifact upload, concurrent holdout reservation replay, durable provider admission before dispatch, rejection of the second quota dimension without updating either window, and exact-receipt settlement of provider overages.

The latest checks cover protected holdout release and direct vault-reference rejection, the generated ranking access policy, local model digest identity, document-level exact vector and hybrid transport, invalid dimensions, required query counts, measured p95 eligibility, and shared hosted-embedding admission and settlement with a fake transport. The clock in the timer contract is mocked. No latency benchmark or provider eligibility check was performed.

Query eligibility checks cover classifying a query outage, refusing to count a permission error as an outage, exact error-rate boundaries, and rejecting cost evidence from unrecognized operators. The local exporter was run against cached MiniLM checkpoint revision `c9745ed1d9f207416be6d2e6f8de32d1f16199bf`. The generated file at `.local/local-retrieval/minilm-c9745ed-token-vectors.rwv` has SHA-256 `9af68c8f8be26413a949cb758d55c2bdf991cb8604f647a1a0648a6eb801d974`. It has 384 dimensions and 23,498 learned token vectors. A direct local check loaded the digest-pinned file and verified distinct, normalized vectors for three example phrases. No OpenSearch requests were made.
