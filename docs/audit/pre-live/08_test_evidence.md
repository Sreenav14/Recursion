# Offline test evidence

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
