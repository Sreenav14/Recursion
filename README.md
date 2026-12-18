# Recursion

The local V1 code gate and outstanding validation steps are recorded in the
[pre-live review](docs/audit/pre-live/00_summary.md). The API launcher defaults
to durable mode and requires a scoped PostgreSQL catalog login, MinIO
credentials and a local signing key of at least 32 bytes. Use
`RECURSION_API_MODE=demo` when launching the API directly for an isolated,
in-memory session. The response header `X-Recursion-Mode` identifies the mode.

The durable campaign path defaults to BM25 and can use a pinned local model
for vector and hybrid experiments. Hosted embeddings are opt-in and require
verified free-tier admission. Neither provider nor OpenSearch acceptance was
run during offline remediation.

Recursion is a local research laboratory for testing retrieval configurations and recording reproducible evidence. The current CLI compares two fixed configurations on a bundled synthetic benchmark.

## Run the benchmark

```powershell
uv run --locked research smoke
uv run --locked research smoke --output smoke-report.json
```

The first command prints the JSON report. The second writes it to a file in an existing directory. To use an existing Python 3.11+ environment with the project dependencies installed, set `$env:PYTHONPATH = 'src'` and run `python -m research.cli smoke`.

Run the benchmark in Docker with `docker compose run --rm --build cli smoke`. The CLI runs offline. Its report records document-level Recall@10 and MRR@10, the fixture hash, configuration fingerprints, and ranked document IDs.

## Run model-backed research

Set the exact LiteLLM model strings for the planner, research specialist and reasoning specialist in `.env`. Register the selected models in a private runtime config with their route approvals, pricing and quota. The standalone workflow uses the bundled public fixture. [Model runtime setup](docs/operations/model-runtime.md)

```powershell
uv run --locked --extra agents --extra models --env-file .env research model-check --config .local/model-runtime.json
uv run --locked --extra agents --extra models --env-file .env research research-live --config .local/model-runtime.json
```

## Container integration and deployment checks

For normal local work, use `research dev up` and open `http://127.0.0.1:5175`. The Compose commands in this section are for an explicitly selected integration or deployment environment. Running base Compose alongside the native workflow can create another set of data services.

Copy `.env.example` to `.env` and fill in the local credentials. Use distinct strong passwords for the OpenSearch administrator and benchmark runner. Set `RECURSION_MINIO_KMS_SECRET_KEY` to a key name followed by a colon and 32 random bytes encoded as Base64. Save the key securely with the backup plan for the MinIO volume. Docker Desktop runs the Linux containers. [MinIO key format and recovery](https://github.com/minio/minio/blob/RELEASE.2025-10-15T17-29-55Z/docs/kms/IAM.md)

If OpenSearch reports a memory-map limit error, check its Docker prerequisites. [OpenSearch Docker prerequisites](https://docs.opensearch.org/latest/install-and-configure/install-opensearch/docker/)

```powershell
docker compose config --quiet
docker compose up -d --build --wait postgres opensearch object-store
docker compose run --rm --build storage-init
docker compose ps
docker compose down
```

Compose builds MinIO from the pinned release and stores data in the dedicated `minio-data` volume. The internal S3 endpoint is `http://object-store:9000`. `storage-init` creates the five private buckets and verifies signed access and versioning. For data in a previous object store, follow the migration procedure before switching consumers. [Storage decision](docs/adr/0001-local-s3-storage.md)

### Legacy M1 and M2 Compose checks (not a release gate)

Do not run the legacy schema harness against a fresh or primary database as a release check. It invokes a direct Alembic upgrade to head, which does not apply the local primary runtime-owner prerequisites before 0112. The clean scratch rehearsal reproduced PostgreSQL SQLSTATE `42704` for that path. The [owner-correct disposable rehearsal](docs/RECURSION_QA_ACCEPTANCE.md) verified schema 0113 and SQL queue/ledger invariants, not a clean full Compose startup. Use the existing supervisor for normal local work; clean Compose acceptance requires separate verification in an isolated environment.

From the repository root with a working Docker engine, export `RECURSION_MIGRATION_PASSWORD` and `RECURSION_OPENSEARCH_BENCHMARK_PASSWORD` in the current shell. Use the same values in `.env` if they are defined there. The migration password enters the Postgres bootstrap process through the environment. The benchmark runner receives its scoped password through Compose.

```powershell
docker compose up -d --build --wait postgres opensearch object-store
py tests/e2e/docker_schema.py
docker compose run --rm --build storage-init
py tests/e2e/docker_benchmark.py
```

The schema harness runs role bootstrap twice, applies Alembic, and runs the M1 through M6 PostgreSQL checks inside rolled-back transactions. It repeats the M2 checks after restarting PostgreSQL. The benchmark harness provisions the local candidate-index role, checks the execution image for labels, scores two runs in the offline evaluator container, and compares the reports before and after an OpenSearch restart. See [progress.md](progress.md) for which checks have run. Use the standalone [S3 contract test](tests/integration/s3_contract.py) after provisioning isolated artifact and evaluator credentials and an authorized S3 endpoint.

## Development

### UV-first local development (Windows 11 / PowerShell / Docker Desktop)

Start the API, Vite, and the existing workers together. The API listens on `127.0.0.1:18000` and Vite on `127.0.0.1:5175`.

```powershell
uv run --locked --all-extras research dev up --local-sign-in --detach
uv run --locked --all-extras research dev status
```

On a checkout with `.local/recursion-primary.json`, the supervisor verifies the selected existing PostgreSQL container and uses the matching scoped login credentials from `.local/dev-rehearsal-071-087/primary-credentials.dpapi`. This file is Git-ignored and protected by Windows DPAPI for the current user. The root `.env` still supplies shared application settings, while its original Compose database credentials are used only for the original environment. If the selected primary credentials are missing or rejected, startup stops and reports the affected configuration or login. `research dev down` stops the supervised app and workers.

### Container deployment overlays

The campaign API can use the existing OpenSearch cluster for BM25 scoring. Start OpenSearch and stage its TLS CA using the benchmark setup, then provision the separate campaign identity. Pass a JSON document with `password` and `opendistro_security_roles: ["recursion_campaign"]` to `docker compose exec -T opensearch sh /run/recursion/bootstrap-benchmark.sh campaign` over stdin. Set the same password as `RECURSION_API_OPENSEARCH_PASSWORD` in the local environment. Launch the API with `docker compose -f compose.yaml -f compose.campaign-search.yaml up -d --build api`. The override supports stacking with the local web and model proposal overrides. Draft previews, candidate comparisons and evaluation share the selected ranker.

### Project knowledge search

The knowledge overlay supports BM25 indexing and search without provider credentials. The optional local retrieval overlay adds semantic and hybrid modes using the digest-pinned static token mean profile. The profile uses learned MiniLM token vectors with mean pooling and runs no transformer. A semantic query with no matching vocabulary returns a validation error. Keyword search remains available for these queries.

Use the same OpenSearch CA staged for the benchmark. Provision the knowledge credential by passing a JSON document with `password` and `opendistro_security_roles: ["recursion_knowledge"]` over stdin to `docker compose exec -T opensearch sh /run/recursion/bootstrap-benchmark.sh knowledge`. Put its password in `RECURSION_KNOWLEDGE_OPENSEARCH_PASSWORD`. Apply the current Alembic head and configure the report catalog login and MinIO API credentials before starting the API.

```powershell
docker compose -f compose.yaml -f compose.durable-reports.yaml -f compose.knowledge-search.yaml -f apps/web/compose.local.yaml up -d --build api web
```

The knowledge worker uses `RECURSION_KNOWLEDGE_DSN` with `ar_control` and version-read access to the project's `ar-sources` prefix via its dedicated S3 credentials. Set `RECURSION_WORKER_WORKSPACE_ID` and `RECURSION_WORKER_PROJECT_ID` to the created scope.

```powershell
docker compose -f compose.yaml -f compose.knowledge-search.yaml run --rm --build knowledge
```

In **Knowledge**, upload UTF-8 text or Markdown and freeze the exact source revisions. Select the corpus and queue its index. The screen shows persisted queue and readiness state after refresh. Keyword, semantic and hybrid searches use the selected ready generation. The worker also projects research findings and validation observations into a separate scoped index. Reapply the knowledge OpenSearch role bootstrap when upgrading so it can access the new findings index family.

To opt in to hosted embeddings, set `RECURSION_ENABLE_HOSTED_EMBEDDINGS=1` and configure the exact LiteLLM model, separately approved zero-cost route and quotas on both the API and worker. The provider receives frozen source text during indexing and query text during semantic searches. An interrupted embedding with an unknown outcome holds its reservation. Inspect pending rows in `ar.embedding_operations` with the scoped database role. After confirming the actual provider outcome, reconcile using the same worker service, `--reconcile-embedding <operation-key>`, the workspace and project, and `--confirmed-tokens` and `--confirmed-cost-micros`.

### Durable draft research

Start the private evaluator with `--worker` and give its separate source-reader identity version-read access to the selected project's `ar-sources` prefix via `RECURSION_EVALUATOR_SOURCE_ACCESS_KEY` and `RECURSION_EVALUATOR_SOURCE_SECRET_KEY`. The evaluator checks the draft on the development split and publishes the sampled measures and misses. Configure the model routes using the model-proposals override and give a dedicated research login both `ar_control` and `ar_research` memberships.

```powershell
docker compose -f compose.yaml -f compose.model-proposals.yaml run --rm --build research-draft --research-worker --workspace-id $workspaceId --project-id $projectId
```

Save a durable campaign draft, request a development review or up to three research rounds, and inspect the evidence before starting validation. A round can admit one supervisor-approved follow-up. The worker replays committed results and stops if it cannot determine whether a provider call completed. Inspect the uncertain `ar.budget_reservations` row, confirm the bill, then use `--reconcile-research <operation-key>` with the workspace, project, campaign, and `--confirmed-cost-micros`. Protected validation and holdout still run in their separate workers.

Provision the optional project knowledge reader using the OpenSearch bootstrap script's `research <workspace-id> <project-id>` mode with a dedicated password and the `recursion_research` role. In the research worker set `RECURSION_RESEARCH_OPENSEARCH_URL` to the internal TLS endpoint and `RECURSION_RESEARCH_OPENSEARCH_PASSWORD` to that password. The role reads only that project's knowledge indexes. When enabled, specialists use lexical search and exact source selection on authorized frozen generations. The worker also searches development findings from that project and records per-task audit receipts. The project screen shows observed worker state and pending work. New research requests require a current observation and the project admits up to twenty active or paused research runs.

The durable quota account accepts the existing `requests` and `tokens` windows and any verified supplemental `requests_minute`, `requests_day`, `tokens_minute`, `tokens_day` and `concurrency` windows registered for that account. Each configured dimension must have a unique active window. An unresolved reservation in a previous concurrency window blocks additional dispatches until reconciliation. Chat and approved hosted embeddings share these limits.

### Local vector and hybrid campaigns

Provide a versioned artifact from an approved offline word-vector model.
Recursion accepts its compact `RWV1` format or JSON with an integer
`dimension` between 2 and 4096 and a `tokens` object mapping case-folded
words to finite vectors. The offline exporter reads the learned token
embedding tensor and vocabulary from a pinned Safetensors checkpoint.
Set `RECURSION_LOCAL_RETRIEVAL_MODEL` to the file path and
`RECURSION_LOCAL_RETRIEVAL_SHA256` to its verified digest. Add
`-f compose.local-retrieval.yaml` to the durable Compose configuration. The
API, ranker and development evaluator use the same read-only file. Recursion
does not download a model automatically. If the cached MiniLM profile was
prepared on this machine, include `--env-file .env --env-file .local/local-retrieval/profile.env`
when running Compose with the local retrieval overlay. This profile uses
quantized learned whole-word embeddings with normalized mean pooling.

Save a protocol using **Local vector and hybrid**. The durable campaign form
compares a BM25 baseline and BM25, vector and hybrid candidates. The exact
cosine operator scores chunks, collapses them to source documents and fuses
document ranks for hybrid. The current exact-search capacity is 10,000
chunks and 1,000 queries. Inputs with no usable model vocabulary fail explicitly.
Development, validation and confirmation require the same frozen model
fingerprint. Protected campaign queries are embedded locally.

Frozen protocols can cap the query error rate and query provider fees.
An operational query failure contributes an empty ranking and a recorded
failure. Invalid access, schema errors and index build errors fail the attempt.
Provider fees have a verified zero basis for the registered local operators.
Infrastructure, indexing and draft-research spend are outside that ceiling.

### Retrieval study

Run `python -m research.cli retrieval-study --repeats 3` on the bundled public fixture or pass `--fixture` with a public documents/questions/relevance JSON file. The report includes quality, document coverage, no-answer hits, build and retrieval timings, and embedding spend. Add `--semantic --workspace-id ... --project-id ...` with the approved embedding settings and scoped database login to include vector and hybrid runs. Use separate public evaluation material when measuring a tuned configuration.

The Benchmarks tab imports UTF-8 JSONL for public or synthetic datasets. Save a corpus in Knowledge first. Each JSONL line declares `id`, `split`, `query`, and `relevant_document_ids`. Use document IDs shown for the selected corpus. Include distinct development, validation and holdout questions. You can create an evaluation protocol from any imported version and select it in campaign setup. The local catalogs are in-memory and are intended for development data.

The Vite development proxy defaults to API port 8000. Set `RECURSION_API_PORT` in the shell before running the frontend if the API uses a different local port.

For the Compose API, set `RECURSION_API_S3_ACCESS_KEY` and `RECURSION_API_S3_SECRET_KEY` in `.env` alongside the MinIO root credentials and KMS key. Use a dedicated API identity. When you start the API, `storage-init` creates the versioned buckets and provisions that identity for source, artifact and report objects. The API writes files to MinIO and reads their exact versions. Development project and campaign metadata still live in the API process.

The local Docker web launcher at `127.0.0.1:5174` opens the workspace as `dev-user` automatically and uses the API signing settings. The normal Compose service builds the frontend from source using `npm ci` and `apps/web/package-lock.json`. An existing development bundle in `.local/web-local-build/` can be mounted explicitly by adding `-f apps/web/compose.cached-assets.yaml` after the normal web overlay. Keep the launcher bound to loopback. The regular Vite entry supports manual development sign-in.

### Private benchmark import

Run the importer on the trusted evaluator host after migrating PostgreSQL, freezing a corpus in that database, and enabling versioning on the private `ar-benchmarks` bucket. Use a dedicated login granted `ar_benchmark_importer` and set its connection string as `RECURSION_PRIVATE_IMPORT_DSN`. Set `RECURSION_PRIVATE_S3_ENDPOINT`, `RECURSION_PRIVATE_S3_ACCESS_KEY`, and `RECURSION_PRIVATE_S3_SECRET_KEY` using the importer identity. Use a verified TLS endpoint for a remote store and a verified PostgreSQL connection for remote database access.

Grant the importer `s3:GetBucketVersioning` on `ar-benchmarks`, and `s3:PutObject`, `s3:GetObject`, and `s3:GetObjectVersion` only on `ar-benchmarks/private/<workspace-id>/<project-id>/*`. Grant the evaluator its own version-read identity for that prefix. Keep API, research, execution and browser identities outside the benchmark bucket and route clients through the S3 interface only.

```powershell
uv run --locked --extra data --extra storage python workers/evaluation/import_private.py --workspace-id $workspaceId --project-id $projectId --corpus-id $corpusId --dataset-id $datasetId --version-id $versionId --name "Private retrieval benchmark" $inputPath
```

For local Compose, use the `private-import` tool with the same scoped credentials and `postgres` as the database host in its DSN. It connects to MinIO through the private storage network. Set the variables in your shell and mount the input file read-only.

```powershell
docker compose run --rm --build --volume "${inputPath}:/input.jsonl:ro" private-import --workspace-id $workspaceId --project-id $projectId --corpus-id $corpusId --dataset-id $datasetId --version-id $versionId --name "Private retrieval benchmark" /input.jsonl
```

Choose a new dataset ID for a new catalog entry, and a new version ID for each new import. Keep the version ID when retrying a failed or interrupted import. The importer publishes a frozen version only after verifying all six exact S3 objects and their SSE-S3 encryption. Output contains IDs, counts and digests.

For public or synthetic files submitted from the **Benchmarks** tab of a PostgreSQL-backed project, apply migration `0019_benchmark_imports` and run the same scoped importer in queue mode. It takes the same credentials and needs no file mount. Run one queue worker per project prefix you want to serve.

```powershell
docker compose run --rm --build private-import --serve --workspace-id $workspaceId --project-id $projectId
```

Upload a JSONL file against a frozen corpus. The page shows the recent queue status after refresh. Once the import is ready, select the frozen version in the protocol form. Restart the worker with the same project arguments if it stops during an import. PostgreSQL rolls back the interrupted claim and the importer reuses verified object versions on retry. Use the trusted-host command for private input files.

### Private validation scoring

The `private-evaluator` tools service scores rankings for a frozen PostgreSQL protocol. Set `RECURSION_PRIVATE_EVALUATOR_DSN` to a dedicated login with membership in `ar_evaluator`. Give the separate MinIO identity configured through `RECURSION_EVALUATOR_S3_ACCESS_KEY` and `RECURSION_EVALUATOR_S3_SECRET_KEY` permission to read exact object versions under the selected private validation prefix.

Prepare a JSON file mapping validation question IDs to ordered corpus document IDs. Run the worker with a read-only mount and the saved IDs.

```powershell
docker compose run --rm --build --volume "${rankingsPath}:/rankings.json:ro" private-evaluator --workspace-id $workspaceId --project-id $projectId --protocol-id $protocolId /rankings.json
```

The worker emits aggregate validation Recall@10, MRR@10 and question count.

For a campaign already in PostgreSQL finalization, run the same worker with `--campaign-id` in place of `--protocol-id` and omit the rankings file. It reads the sealed pair's registered confirmation ranking artifacts. Apply migrations through `0014_holdout_dispatch`. This mode needs exact-version reads for the selected holdout and ranking objects and write and read-back access to the evaluator's private `ar-final-evidence` prefix. The worker returns the finalization ID. Scores remain in the evaluator vault for the trusted report publisher.

To poll for registered confirmation jobs in one project, apply migration `0011_confirmation_jobs` and run the same service with `--worker --workspace-id $workspaceId --project-id $projectId`. The control process queues the sealed ranking pair. The evaluator uses its existing credentials and claims only confirmation jobs.

Apply migration `0012_report_projection` for report publication. Configure `RECURSION_REPORT_PUBLISHER_DSN` for a dedicated control login and give the MinIO identity configured by `RECURSION_REPORT_S3_ACCESS_KEY` and `RECURSION_REPORT_S3_SECRET_KEY` permission to write and verify exact versions in the report prefix. After the evaluator commits both scores, the publisher can complete the campaign and publish its report.

```powershell
docker compose run --rm --build report-publisher --workspace-id $workspaceId --project-id $projectId --campaign-id $campaignId
```

Use `--worker` in place of `--campaign-id` to publish ready confirmations in the selected project automatically. Set `RECURSION_API_REPORT_CATALOG_DSN` to a dedicated login that can switch to `ar_identity` and `ar_control`. The base API uses this catalog. A verified user's issuer and subject must match an enabled PostgreSQL account with workspace membership. Open `/w/<workspace-id>/p/<project-id>/c/<campaign-id>` to view and download the completed report.

The `durable` profile in `compose.durable-ranking.yaml` configures the four
BM25 workers for one project via `RECURSION_WORKER_WORKSPACE_ID` and
`RECURSION_WORKER_PROJECT_ID`. Bootstrap scoped storage and database accounts
and apply the current migrations before starting the workers. For development
review, configure separate scoped source and OpenSearch credentials using the
`development-review` OpenSearch bootstrap identity and trusted CA.

The same override enables campaign creation in registered PostgreSQL projects. Open `/w/<workspace-id>/p/<project-id>` as an owner or developer, select a saved frozen protocol, enter the baseline and candidate BM25 weights, and queue the campaign. The campaign, input configurations and worker job commit together.

After migration `0015_workspace_discovery`, the same API override lists persisted workspaces on Home. Use the usual **Create workspace** and **Create project** forms to create PostgreSQL records. Workspace creation links the verified account as owner. The project page lists supported saved protocols once they are registered for that project.

Use `-f compose.durable-ranking.yaml` with the durable profile. Set `RECURSION_RANKING_DSN` to a dedicated login able to switch to `ar_control` and `ar_execution`. Generate the dedicated MinIO ranking policy with `python infrastructure/storage/ranking_policy.py <workspace-id> <project-id>`. Attach it to the dedicated ranking principal and remove old broad policies before enabling ranking. The policy permits exact validation query versions and denies direct reads of the holdout release bucket, original holdout queries, relevance judgments and private final evidence.

The evaluator needs versioned write and read-back access to its project prefix in `ar-holdout-queries`. It reserves the input digest, publishes the query map, and mints a two-minute signed download for that exact object version. Migration `0044_holdout_download` exposes the capability to the leased ranking job for the sealed pair. Use the same MinIO origin for both workers and start the evaluator before restarting ranking so it can refresh capabilities for existing releases. The publisher issues a keep-baseline report when validation finds no gain or publishes the outcome after private confirmation.

### Retention and interrupted staging

Run `research staging-inventory --workspace-id <id> --project-id <id>` from an environment with the PostgreSQL runtime dependencies and a dedicated `RECURSION_STAGING_DSN`. The command defaults to read-only inventory. Use `--role evaluator` or `--role importer` with the corresponding scoped credential to inspect protected staging. An unknown object version requires reconciliation before it can be removed. During later authorized validation, use the disposable environment to verify exact-version cleanup with narrowly scoped cleanup credentials before considering `--apply`. The command checks recorded references again when claiming an item. It preserves referenced objects and active staging.

### Test suites

```powershell
uv sync --locked --all-extras --group dev
uv run --locked python -m unittest discover -s tests -v
uv run --locked python -m unittest discover -s tests/agent_evals -v
uv run --locked python -m unittest discover -s tests/integration -v
```

See [planning.md](planning.md) for milestones, [research.md](research.md) for research findings, and [progress.md](progress.md) for measured results and open verification gates.

Implemented code lives in `src/research/` with Docker entry points under `workers/`. Public fixtures live under `benchmarks/`, schema revisions under `migrations/`, and the React application under `apps/web/`. The Alembic head is `0065_research_work_limits`. M7 release engineering is deferred. See [progress.md](progress.md) for current verification and open gates.

### Reviewing research permissions and results

On the selected primary, run `research dev setup --rehearse-migration` and then `research dev setup --migrate` for pending revisions after taking a verified backup. Use the existing owner startup command above. Startup checks the research login and waits for its first successful project health sweep. Check `research dev logs worker:research` if this step fails.

Start with the objective. Method and experiment controls are optional. An offline review consults past results and lists criteria. Model research requires explicit provider consent and may incur charges. The local route enforces a call count when supplied and uses estimated tokens for admission. It does not enforce a dollar ceiling.

For web evidence, set `RECURSION_OBJECTIVE_PUBLIC_HOSTS` in the ignored root `.env` to the exact comma-separated hostnames approved by the operator. The default is empty. Restart through the owner CLI. Enter up to three references on separate lines, then opt in to public reading for that run. Prefer direct HTTPS document links without credentials, queries or fragments. Without supplied URLs the reader starts at approved homepages and may follow relevant same-host links. Its three-page limit includes failed requests. Each page has a 128 KiB read limit and produces at most a 2,200-character excerpt. Missing passages appear as gaps. The dataset importer has separate workspace and host permissions.

The research plan can propose methods and resources. These proposals grant no permissions. Match claims against the source passages and check independent results before treating proposals as verified. Previous research receipts remain unchanged.
