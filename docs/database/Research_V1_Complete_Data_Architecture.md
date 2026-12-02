# Research V1 — Data architecture and physical schema design

**Revision:** 1.0 | **Design date:** 2026-11-29 | **Status:** reviewed engineering proposal; not deployed or migration-tested.

## 1. Executive decision

Use PostgreSQL as the authoritative relational database, OpenSearch as a derived search projection and candidate retrieval engine, MinIO as immutable versioned object storage, and a separate PostgreSQL database for the LangGraph checkpointer. All self-hosted services run locally in Docker Compose. Keycloak is the proposed local OIDC provider, Cognito is deferred; Redis, Kafka, AWS, Kubernetes, Firecracker and arbitrary code execution are explicitly out of V1. Do not introduce them merely to store data. Use one PostgreSQL instance initially with separate databases/roles for app, identity provider and LangGraph (not a shared application schema for framework internals). Use scoped object credentials and separate benchmark data; no external API is called by this schema package.

This is a physical design for the **RAG retrieval optimization** release, with reusable research-domain entities. Future ML/DB/software operators may use the same campaign, experiment, attempt, evaluation, artifact and budget tables; their config schema and evaluator adapter will be versioned separately. Do not design hypothetical ML training tables, agent graph databases or vector fields in PostgreSQL today. The proposed count of 40 tables includes three protected vault tables (`split_objects`, `holdout_consumptions`, `final_scores`), ordinary application tables, and association tables; it excludes Keycloak and LangGraph internals. Build them incrementally. This is not a claim that a specific table count or index strategy is empirically optimal.

### Documents inspected

- `Research_V1_Implementation_Plan.md`, §§1, 2, 4–12 (lines 37–134, 210–555): V0/V1 scope, local services, source of truth, agents, frozen benchmark, RAG operator, data lifecycle, budget/recovery, local auth and UI. This is the primary product boundary.
- `Research_Architecture_and_Preproduction_Specification.md`, §§6–17 (lines 225–1009): broad target identity, agent contracts, graph state, RAG, optimization, sandbox, scoring, lineage, queue and budget architecture.
- the original technical guide, §§6–7, 12–18, 26 (lines 219–332, 493–771, 1054–1096): original concept; earlier pgvector and single agent choices superseded by OpenSearch and dynamic specialists. No existing implementation inspected, no repo changes performed.

### Deliverables

| File | Purpose |
|---|---|
| `README.md` | Storage architecture, decisions, invariants, flows and acceptance gates |
| `postgresql-schema.sql` | Reference physical DDL, roles, RLS, scoped keys, indexes and immutability triggers |
| `data-dictionary.md` | Every column, type, constraint and table owner/milestone; generated with DDL |
| `schema-catalog.json` | Machine-readable schema catalog |
| `opensearch-*-mapping.example.json` | Strict example mappings for agent knowledge, memory and candidate search |
| `transaction-patterns.sql` | Parameterized implementation recipes; not a standalone migration |
| `validation-plan.md` | Static check outcome and integration/adversarial tests to run |

**Do not paste all the SQL into production or create 40 empty ORM modules.** Use it as source for small reviewed Alembic revisions, with role-specific tests. The reference DDL uses PostgreSQL 17-compatible syntax as a conservative proposed target, not a selected tested Docker image. Pin versions at M1.

## 2. Research findings and design decisions

| Question | Alternatives evaluated | Recommended decision and rationale |
|---|---|---|
| One wide research table? | JSON document for campaign vs relational tables | Relational for independent lifecycles, transactional admission, queries and lineage. JSONB for bounded versioned AgentSpec/config/measurement policy, not money, keys or scores. |
| Vector database? | pgvector, dedicated vector DB, OpenSearch | OpenSearch is user-selected and supports keyword plus ANN retrieval in one engine. Do not duplicate embeddings in PostgreSQL. For small corpus, benchmark exact vector search vs HNSW; ANN is not inherently better. |
| Source files and results? | BYTEA, DB text, filesystem, object store | MinIO for large objects and frozen manifests; PostgreSQL stores identity and checksums; avoid DB backup inflation and ad hoc filesystem coupling. Small searchable finding summaries are canonical relational text. |
| Candidate index reuse? | one mutable index vs per-trial vs immutable compatible build | Separate build identity from experiment identity; reuse compatible immutable builds for development, with measurement/cache policy. Don't create a shard per agent or every query-only trial. |
| Benchmark queries/labels? | relational rows vs versioned files | Immutable query and qrels files in evaluator-only object bucket; public split metadata in DB. Small V1 sets don't require query-by-query SQL analytics. Publish sanitized aggregate metrics only; protected holdout per-query rows never enter search or agent context. |
| Task messages? | chat logs, Kafka, relational tasks | Tasks + dependency edges and typed result references, graph state with ID reducers. Optional redacted trace refs; no generic conversation dump. |
| Queue? | Celery/Redis, Kafka, PostgreSQL | PostgreSQL leased jobs with idempotency and fencing, indexed due work; low scale and one durability boundary. Revisit broker after measured queue contention. |
| Auth? | homegrown passwords, external identity | Local Keycloak (proposed) + BFF sessions. Store issuer/subject, not passwords; session token hash and encrypted provider tokens if required. Keycloak owns credentials. |
| Tenant isolation? | schema per tenant, DB per tenant, shared tables | Shared tables with workspace-scoped composite keys + RLS + application authorization; simple local deployment. Stronger tenant isolation later if threat model requires. |
| Audits? | event sourcing everything vs ordinary state + audit | Relational current state, immutable result/usage/audit records and outbox. Do not implement event sourcing or CQRS framework without a real need. |
| Score storage? | JSON blob, one column per metric, normalized scalar | Normalized named metrics for validation/confirmation, explicit units, finite checks, sample count and optional intervals. Private final scores use bounded validated JSON because access/publish policy is different. |
| Money? | float USD, cents, microdollars | Exact integer microdollars, atomic reservation/settlement/release ledger. Store model rate-card snapshot/version with usage estimate, account for unknown provider charges. |
| Graph persistence? | duplicate entire business DB in graph state vs references | Framework-owned checkpointer tables with lightweight IDs and versions. Business tables remain truth; checkpoint replay is not exactly-once external execution. |

Evidence: PostgreSQL relational constraints, RLS, JSONB, row locking and partial indexes [1–6]; OpenSearch mapping, retrieval and alias APIs [7–11]; LangGraph persistence [12–13]; outbox [14]; S3 object version identity and bearer URL semantics [15–16]; IR measure definitions [17]. No benchmark has been executed. Recommendations about granularity, schema counts, retention, and access patterns are engineering judgments rather than vendor requirements.

## 3. Data ownership diagram

```mermaid
flowchart LR
    B[Browser] --> API[FastAPI BFF / control]
    IDP[Keycloak proposed] <--> API
    API <--> PG[(PostgreSQL ar)]
    R[Research worker / LangGraph] <--> PG
    R <--> CK[(Separate checkpoint DB)]
    R --> KS[Scoped knowledge API]
    KS --> OS[(Knowledge / memory indexes)]
    PG --> I[Indexing worker: outbox]
    I --> OS
    I --> OBJ[(MinIO sources / artifacts)]
    EX[Trusted execution worker] --> CAND[(Candidate search builds)]
    EX --> OBJ
    EV[Independent evaluator] --> EX
    EV --> V[(PostgreSQL vault)]
    EV --> PRIV[(MinIO private benchmark and final evidence)]
    EV --> PG
    F[Trusted finalizer] --> V
    F --> REP[(MinIO reports)]
    F --> PG
    API --> REP
    R --> TR[Optional sanitized LangSmith trace]
```

Arrows are logical access, not network trust. `vault` is a different schema in the app DB, with no ordinary research role privileges; its protected bucket is separately credentialed. In a later threat model move the vault into a separate database/service if needed. PostgreSQL/MinIO cannot form a single ACID transaction; use staging and reconciliation, never claim both are committed atomically. OpenSearch can be rebuilt from canonical records, not vice versa.

## 4. Entity model and invariants

```mermaid
erDiagram
    USER ||--o{ SESSION : authenticates
    USER ||--o{ MEMBERSHIP : joins
    WORKSPACE ||--o{ MEMBERSHIP : grants
    WORKSPACE ||--o{ PROJECT : contains
    PROJECT ||--o{ SOURCE : owns
    SOURCE ||--o{ SOURCE_VERSION : revises
    CORPUS_VERSION ||--o{ CORPUS_DOCUMENT : freezes
    SOURCE_VERSION ||--o{ CORPUS_DOCUMENT : selected
    PROJECT ||--o{ DATASET : owns
    DATASET ||--o{ DATASET_VERSION : revises
    CORPUS_VERSION ||--o{ DATASET_VERSION : evaluates
    DATASET_VERSION ||--o{ BENCHMARK_SPLIT : divides
    BENCHMARK_SPLIT ||--o{ SPLIT_OBJECT : private_files
    DATASET_VERSION ||--o{ EVALUATION_PROTOCOL : pins
    EVALUATION_PROTOCOL ||--o{ CAMPAIGN : governs
    CAMPAIGN ||--o{ AGENT : creates
    CAMPAIGN ||--o{ TASK : schedules
    AGENT o|--o{ TASK : assigned
    TASK ||--o{ TASK_DEPENDENCY : depends
    CAMPAIGN ||--o{ HYPOTHESIS : tests
    HYPOTHESIS o|--o{ EXPERIMENT : motivates
    CAMPAIGN ||--o{ EXPERIMENT : contains
    EXPERIMENT ||--o{ EXPERIMENT_ATTEMPT : retries
    EXPERIMENT_ATTEMPT ||--o{ EVALUATION : scored
    EVALUATION ||--o{ METRIC : records
    EXPERIMENT_ATTEMPT ||--o{ ATTEMPT_SEARCH_BUILD : uses
    SEARCH_BUILD ||--o{ ATTEMPT_SEARCH_BUILD : reused
    EXPERIMENT_ATTEMPT ||--o{ ATTEMPT_ARTIFACT : produces
    ARTIFACT ||--o{ ATTEMPT_ARTIFACT : linked
    CAMPAIGN ||--o{ RESEARCH_FINDING : learns
    RESEARCH_FINDING ||--o{ FINDING_SOURCE : cites
    SOURCE_VERSION ||--o{ FINDING_SOURCE : supports
    CAMPAIGN ||--o| FINALIZATION : seals
    FINALIZATION ||--o| HOLDOUT_CONSUMPTION : reserves
    FINALIZATION ||--o{ FINAL_SCORE : privately_scores
    CAMPAIGN ||--o{ BUDGET_RESERVATION : reserves
    BUDGET_RESERVATION ||--o{ USAGE_LEDGER : accounts
    CAMPAIGN ||--o{ REPORT : publishes
    CAMPAIGN ||--o{ CAMPAIGN_EVENT : streams
    PROJECT ||--o{ JOB : schedules
    PROJECT ||--o{ OUTBOX_EVENT : publishes
```

### Key design

- Scope key `(workspace_id, project_id, campaign_id, id)` on campaign-scoped records; shorter prefix on project-scoped records. Foreign keys include scope and, for attempts, the experiment ID when evaluation identity needs to be verified. Example: evaluation cannot refer to another experiment's attempt even in the same campaign. No user can query a global opaque ID without an authorized scope.
- UUIDv4 server-generated using built-in `gen_random_uuid()`; not secrets. `timestamptz` UTC instant; separate monotonic event sequence and `row_version` for concurrency; avoid timestamp as unique ordering key.
- Money in USD micros (1 USD = 1,000,000 micros); integer ledger deltas signed, budget balances nonnegative. May exceed limit after actual external settlement—record the truth, freeze new spend, surface overage. Do not reject settlement to make dashboard look under budget.
- Explicit finite floating-point measurements; exact amounts integer. CHECK constraints enforce local facts; business state transitions, DAG cycles, corpus freezing, eligibility, finalization and cost accounting are trusted transactional operations, not solved by CHECK constraints alone. PostgreSQL CHECK is not a cross-table assertion [1].
- No CASCADE DELETE for evidence chain. Deletion is controlled orchestration in dependency order. Prefer archival/tombstones for active audit retention; execute full tenant deletion when authorized and lawful. Append-only triggers require a separate audited maintenance mechanism for expiry/purge; not blanket disabling under normal roles.
- JSONB for bounded payloads with Pydantic schemas and explicit version in record or payload. Do not treat arbitrary agent JSON as trusted. No general GIN index until actual filter queries show need [3].

### What is stored — inventory and milestones

See the data dictionary for full column definitions. M1 initializes storage; M2 benchmark/runner; M3 agents/workflow; M4 knowledge; M5 finalization/recovery; M6 web/auth. Dependencies can pull a small table forward (e.g. `users` for campaign FK, `hypotheses` and `agents` for experiment FK, artifacts before corpus). The reference SQL is ordered by dependency, not migration milestones. Avoid creating unneeded services. M1 may use one CLI-owned workspace row; BFF session tables populated only at M6.

| Table | Milestone | Stored data |
|---|---|---|
| `ar.users` | M6 | OIDC identity, not password storage. CLI fixture user uses a distinct local issuer. |
| `ar.sessions` | M6 | BFF session hashes, encrypted provider token envelope, expiry and revocation. |
| `ar.workspaces` | M1 | Tenant root, lifecycle and deletion boundary. |
| `ar.memberships` | M6 | User membership and workspace role. |
| `ar.projects` | M1 | Research project; all V1 members share project access unless later ACL feature. |
| `ar.artifacts` | M1 | Registry of non-secret immutable objects; never holds benchmark labels or final raw results. |
| `ar.sources` | M1 | Stable logical document/source ID; revisions live in source_versions. |
| `ar.source_versions` | M1 | Immutable source revision and parser output references. |
| `ar.corpus_versions` | M2 | Immutable set of exact source revisions; freeze before benchmark use. |
| `ar.corpus_documents` | M2 | Corpus membership; one revision per logical document. |
| `ar.datasets` | M2 | Logical labeled benchmark (metadata only). |
| `ar.dataset_versions` | M2 | Frozen benchmark manifest tied to exact corpus; no labels in public rows. |
| `ar.benchmark_splits` | M2 | Public split metadata, counts and digest; object locations are in vault. |
| `vault.split_objects` | M2 | Evaluator-only immutable query and relevance artifacts, physically separate bucket credentials. |
| `ar.evaluation_protocols` | M2 | Frozen experiment contract: exact dataset, metric, objective, constraints, versions. |
| `ar.campaigns` | M2 | Research objective, lifecycle, graph thread and bounded spend/experiments. |
| `ar.agents` | M3 | Immutable validated AgentSpec snapshot and lifecycle, not credentials or entire chat. |
| `ar.tasks` | M3 | Logical agent task, structured input/output summary and status. |
| `ar.task_dependencies` | M3 | Normalized task DAG edges; cycle check in transaction. |
| `ar.hypotheses` | M3 | Testable proposal and uncertainty; no agent claim treated as official metric. |
| `ar.experiments` | M2 | Logical baseline or candidate; exact parent, typed normalized config and reproducibility identity. |
| `ar.experiment_attempts` | M2 | One physical run/retry/repeat; external operation identity, seed, environment and artifact refs. |
| `ar.evaluations` | M2 | Official non-holdout score record; evaluator-only writer. |
| `ar.metrics` | M2 | One scalar metric per official evaluation; values finite and units explicit. |
| `ar.finalizations` | M5 | Sealed final selection; one finalization per campaign; no scores in this table. |
| `vault.holdout_consumptions` | M5 | Holdout exposure registry; record before first protected query, one content digest per workspace. |
| `vault.final_scores` | M5 | Restricted final pair scores and private evidence location. Publish only after terminal decision. |
| `ar.research_findings` | M4 | Searchable factual or speculative observation, with lifecycle and provenance. |
| `ar.finding_sources` | M4 | Precise source-version citations for findings. |
| `ar.search_builds` | M4 | Derived knowledge or candidate index generation, fingerprint, manifest and readiness. |
| `ar.attempt_search_builds` | M4 | Exact candidate index generation used by an attempt; build identity is not the trial identity. |
| `ar.attempt_artifacts` | M2 | Typed links for logs, predictions, resource reports and reproducibility artifacts (non-holdout only). |
| `ar.jobs` | M2 | Durable queue including ingest/index jobs before a campaign exists. |
| `ar.outbox_events` | M4 | Durable versioned events, not authoritative business state. |
| `ar.budget_reservations` | M3 | Outstanding estimate per external operation; unknown charges remain reserved. |
| `ar.usage_ledger` | M3 | Append-only reserve/settle/release/adjust entries with idempotency; exact USD micros. |
| `ar.campaign_events` | M6 | Sanitized UI stream; transactional monotonically increasing cursor per campaign. |
| `ar.approvals` | M6 | Human approval for exact action digest; single use, expiry and decision. |
| `ar.reports` | M5 | Immutable released report revision, final outcome and evidence manifest. |
| `ar.audit_events` | M6 | Append-only security/action audit, bounded sanitized metadata, no sensitive payload. |

## 5. End-to-end data flows

### A. User uploads a corpus and benchmark

1. Authorized API verifies workspace and project, MIME, size and approved upload type. Server creates random object key; staged upload is not yet a ready artifact.
2. After size/hash verification, object version and metadata are recorded in `artifacts`. A transaction creates source and source version plus ingestion job; original file remains immutable. Parser produces normalized text as a new artifact. `source_versions.ready` only after parsed content checks.
3. Trusted importer freezes a `corpus_version`, with `corpus_documents` tying each stable document ID to a source revision. Manifest hash over canonical sorted members, source hashes and parser version. No mutation after freeze; lock parent row while editing members/finalizing. New documents mean a new corpus version.
4. Importer validates questions and relevance IDs against the corpus, groups near-duplicate queries, splits with a reproducible seed and checks no leakage. Store immutable query/qrels files separately. `dataset_versions` references corpus; `benchmark_splits` metadata only, `vault.split_objects` private pointers. Compute split digest from canonical sorted qrels/query contents, not upload filename. Freeze only when all three split manifests validate. Never index these files into agent knowledge.
5. Ingestion worker consumes versioned job/outbox and creates an agent-knowledge build. After bulk verification, mark ready. If indexing fails, source remains authoritative; UI reports stale/unready.

### B. Campaign starts

Control creates immutable evaluation protocol (metric, cutoff, direction, dataset version, constraints, measurement policy, min gain, evaluator/runner versions). Validate frozen corpus/dataset, expected model and config schema. Persist campaign, stable graph thread, budget cap, baseline experiment, and job admission/reservation in transaction(s) with explicit start state. A campaign cannot change protocol after start. A revised objective or evaluation protocol means a new campaign. Store budget amendment audit separately from immutable experiment inputs. The baseline consumes resources but not the candidate count (define this explicitly in UI). Set baseline pointer after insert; FK prevents wrong campaign pointer, service checks `kind='baseline'`.

### C. Dynamic agents coordinate

Principal emits requested AgentSpec; factory validates model ID, prompt version, tool grant list and limits, persists accepted immutable spec in `agents` and assigns `tasks`. `agent_id` null until assigned. `task_dependencies` edges belong to same campaign, reject DAG cycles under campaign lock. Delegation depth and total/active counts enforced with row lock and limits. Job operation key is deterministic from task/graph step; retries reuse logical task. Result summary stores findings IDs and typed references. Full documents and LLM response bodies do not enter state by default. Research worker records structured proposal, provenance, uncertainty; actual grant enforcement occurs in trusted tools per invocation. Do not store secrets or raw reasoning. LangSmith optional trace IDs in sanctioned result metadata; only sanitized data leaves host with consent.

### D. Run a candidate

Agent proposes normalized `RetrievalConfig` (`chunk_size`, overlap, mode, fixed reporting cutoff, RRF constant; top-k=10 V1). Validate and remove inactive parameters before hashing. Fingerprint canonical JSON over parent-independent normalized candidate semantics + protocol digest + operator version + image/lock digest + embedding model/version + corpus/benchmark hashes + measurement-policy identity. Parent linkage still recorded. Exact repeated configuration under one campaign is same logical experiment; independent repeats use attempts with new attempt numbers and seed/purpose. Hash is not a signature; recompute server-side. Don't assume every same config is deterministic or cache results across hardware/versions. For a new candidate, transaction locks campaign, verifies no paused/cancelled state, reserves funds and candidate slot, creates attempt and job. Use unique operation keys and fingerprint. Concurrent duplicate proposals return existing ID, not an extra budget charge.

Execution prepares or reuses immutable `search_builds` candidate index. Record exact build in `attempt_search_builds`; distinct index-affecting config from query-only settings. One runtime with query-only changes can share a verified build, while chunk size or embedding changes generally require new build. Write output artifacts with hash and provenance; `attempt_artifacts` links immutable versions. Final-purpose attempts publish only sanitized status/timestamps, never raw query/label outputs or final metrics into `ar`.

### E. Evaluation and promotion

Evaluator obtains candidate through a constrained retrieval interface, runs exact protocol against allowed split and independently computes rank metrics. For each query, collapse chunks to distinct stable document IDs; retain first occurrence after ranking, apply reporting cutoff 10; recall = relevant retrieved / number labeled relevant. MRR = reciprocal of first relevant rank, zero when none; freeze cutoff and handling of failed/empty/unjudged cases. V1 exclude empty relevance cases at benchmark preparation rather than quietly dropping failed queries. Use query macro-average and record sample count. Latency p50/p95, error rate, build time and cost use declared units and measurement policy; consistent hardware, warm-up and cache state, one active experiment while benchmarking. Freeze ties/min gain in protocol. Confirm uncertain candidates with independent repeats. Sources [17].

Evaluator writes `evaluations` and all `metrics` atomically. Unique evaluation key binds attempt, stage and protocol; validate attempt purpose, input hash, evaluator build, sample count, exact dataset and output integrity. Research agent never writes official scores. Control compares eligible validation candidate under campaign lock, verifies baseline and protocol and updates best pointer + event/outbox transactionally; do not let agent self-promote. A rejected or failed attempt stays recorded. A hypothesis may link several candidates; multiple attempts and evaluations are not multiple experiments.

### F. Seal final choice / publish report

Only when search stops, control seals a baseline and selected candidate in `finalizations`; no finalization if there is no eligible candidate. Trusted finalizer validates both belong to campaign, candidate eligible, baseline kind, exact protocol's holdout split and separate remaining budget. `vault.holdout_consumptions` reserves canonical holdout digest **before** first query; unique `(workspace_id, holdout_sha256)` blocks obvious reuse across campaigns, even under another dataset ID. Hash alone cannot identify paraphrases or partial overlap: dataset governance and overlap detection are still needed. Holdout labels and per-query outputs are private. Baseline and selected candidate evaluate on same holdout as a pair. Retry only same sealed pair under explicit predeclared recovery policy; never switch candidate after exposure. On uncertain exposure or failed run, mark inconclusive unless safe replay criteria are met. Terminal aggregate may be published to the user's authorized report, never automatically indexed into optimizer memory. Research tools must exclude final scores and report objects; an outcome status is not a new optimization signal. Users can manually misuse holdout feedback; document this limit. `vault.final_scores` records one result per side; finalizer independently checks exact attempt/side/selection and output integrity, then creates sanitized report and terminal state in trusted control transaction. If final verification fails, no verified improvement or inconclusive. Preserve baseline and final chosen version. Do not rerun adaptive search against the same protected test.

## 6. OpenSearch physical design

### Index families

| Family | Source of truth | Fields and identity | Access |
|---|---|---|---|
| Agent knowledge `ar-kb-<project>-<generation>` | Source versions, normalized text in MinIO | stable source/version IDs, chunk offsets, text, content hash, embedding model/version, vector, scope | research read; ingestion write |
| Research memory `ar-mem-<project>-<generation>` | `research_findings` + approved validation evaluation summaries | finding ID/revision, type, campaign/evaluation ID, text, vector, status | research read; indexing service write |
| Candidate `ar-cand-<project>-<build-hash>` | frozen corpus and build manifest | logical document ID, source version, chunk ID, offset, text, vector, build ID | execution/evaluator via restricted interface; no agent write |

Names use server-generated IDs only; normalize to lowercase, no user-supplied wildcards. Project-scoped families for local V1 simplify permission and cleanup, but can create excessive shards at high tenant counts; consider shared scoped indexes and explicit document-level controls later. Never grant wildcard search/index access to LLM-generated requests. Actual OpenSearch security plugin roles and TLS setup must be integration tested. Scope filter in every query **before** rank candidate selection where supported; do not rely on post-filter for tenant isolation; use index-level access separation as defense. HNSW Lucene with cosine example, 384 dimensions is illustrative only; selected model determines dimension. HNSW m=16 / ef_construction=100 are initial examples not measured settings. Single shard/no replica is local only; replica count zero is not HA. The strict JSON mapping files are examples, not deployed. Confirm exact version, engine, distance space, RRF, query filtering, memory and dimension on actual pinned OpenSearch [7–11].

### Identity, retrieval and reindex

- `chunk_id = SHA256(canonical source_version_id + splitter version/config + offset convention + normalized text hash)`. Define offsets as Unicode codepoint positions in canonical normalized text, or byte offsets; choose one and pin. Deterministic `_id` additionally includes scope/build. Memory `_id` stable finding ID and revision if immutable generation, or stable ID with monotonic revision conditional update. Never allow delayed outbox event to overwrite a newer projection.
- Candidate index build key covers corpus manifest, parser/normalizer, chunker/tokenizer/version, embedding model/preprocessing/dimension, mapping, analyzer, HNSW/index settings and image/runtime. Query-only RRF constant/retrieval mode should not change build hash when it does not change index contents. Experiment fingerprint still includes these values. Record exact index generation in attempt manifest. Never mutate a ready build during measurement; avoid alias races by resolving concrete index at run start.
- Agent retrieval: validate authorization, BM25 + vector query, fuse ranks via RRF (application implementation fallback, no native feature dependency), optionally rerank with approved model, enforce token budget and citations. Deterministic ties (document/chunk ID). Candidate retrieval is separately measured: choose registered strategy, retrieve chunks, collapse to document IDs, fixed cutoff. RRF on chunks vs document-level fusion must be pinned per operator version. Do not compare raw BM25 scores to cosine scores directly. [8–10]
- Mapping explicit/strict to prevent uncontrolled field creation; new incompatible mapping/embedding model requires new generation. Rebuild from canonical source snapshots, verify counts and hashes, atomically switch knowledge alias; use durable build status and reconcile if alias switch succeeds but SQL status commit fails. [11]
- Persist only derived search text/vectors. No complete raw model transcripts, session tokens, private qrels, holdout results, user API keys, evaluator secrets, provider credentials or budget truth. Store canonical numeric metrics in PostgreSQL. Verify query hit content scope and source version before providing it to model.
- Backpressure: bounded bulk batch sizes, check partial bulk errors, retry failed items with same ID, cap worker concurrency and ephemeral build count, measure JVM heap/native vector memory/disk and query p95. TTL cleanup requires no live attempt, no retained best/final dependency and verified rebuild manifest; do not delete referenced evidence just because candidate lost. Search builds can be marked deleted while metadata persists for reproducibility.

## 7. MinIO object data layout

| Private bucket | Object layout (server-generated scoped identifiers) | Who reads/writes |
|---|---|---|
| `ar-sources` | `w/<w>/p/<p>/sources/<s>/<version>/raw`, `.../parsed.txt`, corpus manifests | importer/ingestion and scoped approved readers |
| `ar-artifacts` | `w/<w>/p/<p>/campaign/<c>/attempt/<a>/<kind>/<sha256>` | execution write, evaluator/authorized research or API read nonprotected artifacts |
| `ar-benchmarks` | `w/<w>/p/<p>/datasets/<v>/<split>/queries.jsonl`, `qrels.jsonl` | importer writes, evaluator reads only; research and execution credentials excluded |
| `ar-final-evidence` | `w/<w>/p/<p>/final/<f>/<side>/<sha256>` | evaluator writes, trusted finalizer reads; not user download or LLM context |
| `ar-reports` | `w/<w>/p/<p>/campaign/<c>/reports/<revision>/<sha256>.md`, manifest JSON | finalizer writes; authorized control reads/downloads, research worker excluded |

One local MinIO deployment with buckets and role-specific policies; verify selected distribution/license and S3 compatibility. Bucket versioning enabled for immutable objects; store version ID and SHA-256, size, MIME in authoritative metadata; ETag is not general SHA-256. S3 docs describe version IDs and presigned URL behavior [15–16]; validate MinIO equivalent. No public bucket or long-lived URLs. Authorized API uses short-lived signed URLs for exact version, only after membership/project check, or streams data. Use random staging keys, content checks, immutable final keys; do not allow arbitrary upload to finalized key. Signed upload URLs can be reused until expiry in common S3 implementations, so finalize only validated version and enforce lifecycle. Never put URL itself in DB/checkpoint/traces. Object key prefix is naming, not authorization. Use least-privilege policies plus server-side checks. Validate size, checksum, parser time, accepted formats; treat all uploaded content as untrusted data.

### File contracts (examples, not real data)

- `queries.jsonl`: `{"query_id":"q-001","text":"Which document explains index maintenance?","group_id":"g-01"}`. Query IDs stable within frozen version; group ID prevents splitting paraphrases across sets.
- `qrels.jsonl`: `{"query_id":"q-001","document_id":"<stable source UUID>","relevance":1}`. Validate exact corpus members, uniqueness and at least one relevant document per scored query. Split hash canonicalizes both files and schema version.
- `predictions.jsonl` (non-holdout evaluator artifact): query_id, distinct ranked document IDs, elapsed ms, failure code, build ID. If query output could reveal sensitive content, restrict access; don't include raw query text by default. Final predictions only in private bucket.
- `reproducibility.json`: campaign/experiment/attempt IDs, protocol/corpus/benchmark hashes, split, config normalized, candidate index/build hash and concrete name, evaluator/runner version and image digest, lockfile digest, embedding provider/model/preprocessing/dimension, seed, host/CPU/RAM limits, cache/warmup/load policy, timestamps and artifact checksums. No credentials or hidden labels. Final user version sanitized.
- `report.md` + `report.json`: verified aggregate metrics and units, exact protocol and config diff, comparison, rejected reasons, final gate decision, limitations and usage. Render from official DB records; optional LLM narrative must be checked against those facts. Immutable revisions.

## 8. LangGraph, model context and checkpoints

Framework tables are **not** in application DDL. Create separate database `ar_checkpoints` owned by checkpointer migration role; use pinned `langgraph-checkpoint-postgres` integration and its setup routine once. Keycloak also owns its own database (proposed). Keep app DB role unable to read checkpoint blobs, and checkpointer role unable to modify business data. Validate setup permissions and serialization with installed versions; do not invent framework table layouts [12–13].

Proposed graph state contract:

```python
from typing import TypedDict

class ResearchState(TypedDict):
    schema_version: int
    workspace_id: str
    project_id: str
    campaign_id: str
    protocol_id: str
    graph_version: str
    iteration: int
    baseline_experiment_id: str | None
    best_experiment_id: str | None
    pending_task_ids: list[str]
    completed_task_ids: list[str]
    finding_ids: list[str]
    pending_operation_keys: list[str]
    last_event_sequence: int
    stop_reason: str | None
```

Use deterministic set/keyed reducer for parallel completion IDs, not blindly appending duplicates. Fixed campaign thread ID; one active parent graph runner via lease/single writer; specialists may fan out inside graph with scoped namespaces and controlled merges. Version state schema and graph code; no replay with incompatible code unless migration verified. Checkpoint may lag DB commit; when resumed read actual campaign/attempt/job status by operation key, do not resubmit blindly. No passwords, API keys, raw corpus dumps, private qrels, full token streams, private chain-of-thought, final holdout scores or signed URLs. A minimal task result summary is durable in SQL. Agent messages can be transient runtime data; checkpoint only necessary structured messages, redact inputs, enforce payload limit. Optional object reference for approved debug trace. Validate framework serialization and restrict checkpoint read access, because serialized state can contain sensitive data.

## 9. Query patterns, indexes and scale

| Access pattern | Index rationale |
|---|---|
| Workspace projects | PK prefix workspace_id |
| Project campaigns newest by state | `campaigns_by_status` (workspace, project, status, created_at) |
| Experiment timeline, candidate status | `experiments_by_status`; same campaign PK; unique fingerprint |
| Best candidate results | evaluation campaign/experiment/stage/time index + metric PK; compare in trusted transaction |
| Agent pending work | task state index + DAG PK |
| Claim next ready job | partial `ready_jobs` index on workspace/type/priority/run_after; compare alternative ordering with EXPLAIN for real workload |
| Detect abandoned job | partial expired lease index |
| UI SSE reconnect | campaign_events composite PK with increasing sequence |
| Outstanding cost | active reservation partial index; reservation and entry-key uniqueness |
| Source version lookup | unique source+revision, corpus membership primary key |
| Audit history | workspace/time index |

The base DDL intentionally includes a limited index set. Foreign-key referencing columns are not automatically indexed by PostgreSQL [1]; add specific reverse indexes when actual parent deletion/join/query plans justify them. On large data, consider covering indexes for common list screens, BRIN/time partitions for large append-only audit/events, but not until measured. PostgreSQL partial index predicate must match the query shape [6]. Use `EXPLAIN (ANALYZE, BUFFERS)` with representative seeded data, fixed pagination and load; record query p95 and storage growth, don't invent a throughput number. Prefer cursor pagination on timestamp + scoped ID; SSE event seq allocated by locking campaign row. No polling every token. Avoid N+1 ORM queries. Use bounded connection pools per worker and DB connection budget; avoid keeping DB connections open during LLM calls. Set local statement/lock timeouts and bounded retries for deadlocks/transient failures. Use keyset pagination for experiments and reports, not unbounded JSON arrays on campaign row.

## 10. Transaction and recovery rules

`transaction-patterns.sql` documents parameterized patterns. Do not hold DB locks over LLM, embedding, MinIO or OpenSearch operations. Admission, promotion, budget settlement and event append are short transactions. Keep consistent lock ordering: campaign → reservation → experiment/attempt/job → event/outbox. Claim transaction uses only job row, commits before control checks; do not invert lock ordering in finalization. Idempotency keyed by logical operation; retries use attempt/fencing generation and unique result identity. Do not silently retry a provider side effect whose completion/billing status is unknown. Reconcile provider run/object/index before replay. A stale worker can still perform external effects; fencing prevents stale DB writes, not external duplicate calls without provider support. [4–5,12–14]

- **Admission:** lock campaign, reject paused/stopped, verify fingerprint/operation key, constraints and remaining balance including protected verification reserve. Reserve amount, increment candidate count exactly once, insert attempt/job/ledger and event atomically. Check active count (running and reserved/queued depending policy) while holding campaign lock. Baseline and repeats have separate purpose/accounting. If provider cannot estimate upper bound, apply tokens/time cap or stop/seek approval.
- **Claim:** workspace-scoped `FOR UPDATE SKIP LOCKED`; lease generation increments, owner and expiry persisted. Worker receives operation ID and allowed scope from trusted control path. Heartbeat only if owner/generation match and lease not expired. Expired jobs move to reconciling; no blind retry. Use max attempts/backoff. At M2 can keep control/research/execution in same image with separate processes; queue mediator credentials must be protected. No SQL or arbitrary worker identifiers exposed to agents.
- **Finalize attempt:** verify current lease in DB, validate returned data/checksums, insert official scoring via evaluator role in its own transaction; mark status and publish event through control only after committed evidence exists. If evaluator result commits before graph checkpoint, graph resumes by reading it. Use job operation and evaluation key as dedupe. For atomic result+event with separate role, evaluator grants may include controlled outbox insert or control reconciliation job; do not use broad combined role. V1 reference grants deliberately keep evaluator limited; polling/reconciliation finds durable results. SQL routines for protected state transitions still need implementation.
- **Budget settle:** lock campaign and reservation, add ledger entry once, decrease outstanding and increase actual spend, update reservation, event. Unknown cost stays reserved/uncertain; reconcile invoice ID, no fake zero. Allow actual overage and stop new work. No new budget without approval digest. Ledger reconciles materialized counters; detect drift periodically. Never store money as floating point.
- **Outbox:** state + outbox insert same transaction, dispatcher claims with own lease/fencing, deterministic event ID and aggregate revision. On duplicate delivery consumer checks canonical revision and performs idempotent upsert; retry no stale overwrite. PostgreSQL is authoritative; OpenSearch eventual. UI event log is durable sanitized projection with monotonic sequence; browser SSE resumes after cursor. Retain enough events, if cursor expired send snapshot + latest cursor, not partial inconsistent history. Kafka later uses same versioned envelope and outbox.
- **Objects:** DB cannot atomically commit MinIO write. Upload temporary object, hash verify, record ready version in short DB transaction. If DB fails, staging garbage collector deletes orphan after grace period and ownership/live-job checks. Missing object marks artifact unavailable, reconciles from source/retry; never invent success. Alias updates similar; reconcile DB build state with actual OpenSearch index. Restore backups and replay indexes.

## 11. Security and retention

### Trust boundary and access matrix

| Identity | Permitted | Forbidden |
|---|---|---|
| Identity/BFF | users and sessions, authorized membership bootstrap | private benchmarks and official scoring |
| Control | scoped business state, job admission/leases, budget and promotion | vault raw labels, provider secrets not needed |
| Research | scoped agent/task/proposal and approved knowledge read | final results, session store, official metrics write, arbitrary SQL/tool permissions |
| Execution | exact registered candidate build, approved corpus, nonprotected artifacts | qrels, final score write, other project resources, host Docker socket |
| Evaluator | frozen split query/qrels, private scores, official metrics | model policy/budget mutation |
| Importer | validated benchmark ingestion | final metrics and report publication |
| Finalizer | sealed choice and private aggregate, sanitized report | optimizer feedback or new final choice after exposure |
| Indexer | scoped canonical records, derived index writes | vault and private report bucket |
| Migration/maintenance | DDL, audited retention and restore | normal runtime use |

Reference SQL creates NOLOGIN privilege groups; deployment creates separate LOGIN users, random secrets and memberships, default privilege checks, no superuser/table-owner/BYPASSRLS runtime. RLS enabled and forced on tenant rows. `SET LOCAL app.workspace_id` after trusted authorization is defense against missing WHERE, **not** a defense against a compromised DB role that can set its own context. Do not expose arbitrary SQL, table credentials, or unchecked `SET` to agents. Use connection transaction scope, reset context, test pooled connection cross-tenant reuse. `users` and `sessions` are identity-only unscoped tables. Membership bootstrap uses server-validated user ID, then select authorized workspace. Application RBAC is still required for write/action permission and project access; V1 assumes all workspace members can access workspace projects per role, no fine-grained project ACL. If later project ACL needed, add resource membership and extend RLS/filters/object policies. Composite FK guards cross-scope references; integrity checks can bypass RLS [2], so avoid leaking SQL errors/existence and test cross-tenant ID guesses. Service identities are trusted app processes, not agents; dynamic AgentSpec can never grant itself DB access. Role grants are starting boundaries, not complete authorization implementation. Particularly enforce verified finding classification, frozen corpus edits, task DAG, final attempt artifact exclusion, report access, outbox and promotion through trusted services. Do not grant write permissions on official metrics to research.

Session hash SHA-256 of high-entropy random opaque token; encrypted provider token envelope only if refresh/logout needs it, key outside DB; rotate on login and privilege change, revoke and enforce expiry; cookie HttpOnly/Secure/SameSite, CSRF and OIDC state/nonce/PKCE. Local dev secure-cookie setup depends on origin/TLS; do not silently disable auth in web mode. CLI only explicit local operator mode; no production bypass.

### Suggested retention (not approved legal policy)

| Data | Initial operational proposal |
|---|---|
| Sources, versions, frozen datasets, verified evidence, reports | Keep while project exists and user needs reproducibility; deletion request via orchestrated workflow |
| Failed candidate metadata and concise findings | Keep while campaign retained; useful negative memory |
| Large nonwinning build/index data | Remove when no active use and rebuild manifest retained; suggested 7-day review |
| Verbose sanitized logs | 14–30 days, configurable |
| SSE progress events | 30 days, then snapshot recovery |
| Expired sessions | Purge after short operational grace (e.g. 7 days) |
| Checkpoint state | Keep active and recoverable; archive terminal after 30 days once durable evidence/retention checks pass |
| Audit/ledger | Proposed 90 days audit minimum; ledger through project retention/necessary billing policy; confirm legal/privacy requirements before release |
| Object version/staging uploads | Orphan staging cleanup after 24 hours if no active lease; expire deleted object versions after approved grace |
| LangSmith traces | Opt-in redacted; verify provider retention/deletion policy and configure accordingly |

No retention rule may destroy referenced frozen evidence during active campaign. Deletion: authorize → mark deleting → stop/settle jobs → revoke access → delete derived indexes and object versions → checkpoint cleanup → dependency-ordered relational purge via audited maintenance → backup expiry and external provider deletion per policy. Prevent use of deleting project immediately; fail closed. Object delete markers are not physical purge; confirm version cleanup. Backup strategy: encrypted PG dump/restore, MinIO versioned copy + manifest, checkpoint backup if recovery desired; OpenSearch rebuild from canonical records. Restore consistent snapshot or reconcile mismatch. Run restore drill before V1. Do not store API keys, raw passwords, SSH/private keys, hidden evaluation data or private reasoning traces in agent memory, object logs, SSE, Kafka or telemetry. Redact source and model content before hosted API use where necessary and obtain authorization for sensitive content.

## 12. Future storage without premature deployment

- Kafka: outbox envelope `{event_id, schema_version, workspace_id, project_id, campaign_id, aggregate_type, aggregate_id, aggregate_version, event_type, occurred_at, payload_ref}`. Partition by campaign ID (project ID for pre-campaign work), order only per partition, idempotent consumers with inbox table introduced when needed; no raw labels/secrets. Kafka is a transport, not authoritative DB. No Kafka topic creation now.
- Redis: cache keys include workspace/project, authorization epoch, corpus/index generation, model version and query hash; TTL per cache, invalidate on ACL/data revision, don't cache official stochastic evaluation as fresh measurement. Redis never owns authoritative jobs/budget. No Redis deployed now.
- AWS migration: object store SDK switch MinIO to S3 (test version/policy semantics), PostgreSQL → RDS, OpenSearch → managed domain (check supported version/features/security), local Keycloak → Cognito (issuer/subject may change; explicit account linking, no email-only merge), checkpoint DB remains separate logical database. No AWS setup in V1. Later untrusted sandbox needs hardened isolation, not access to database roles.
- General domains: versioned candidate config/operator/evaluator in existing tables, future repository/source kind and git commit tables only when private-code pilot is approved; future integrations store installation IDs and secret references, not credentials. Avoid using arbitrary JSON to conceal relational relationships once recurring access patterns become clear.

## 13. Implementation gates

1. M1: choose pinned PG/OpenSearch/MinIO images, create role bootstrap and Alembic migration dependencies, fixture tenant/project, health checks and persisted volumes. Apply DDL to disposable DB, run role/RLS tests. No public port exposure.
2. M2: corpus and benchmark import; baseline, attempt, deterministic evaluator; exact metrics and versioned artifacts. Test cross-corpus labels and frozen manifests; no LLM required to validate baseline.
3. M3: AgentSpec and task graph; budget ledger and durable jobs; PostgreSQL checkpointer integration. Validate invalid grant requests, duplicate task dispatch, cycles and replay.
4. M4: knowledge/memory/candidate mapping and indexed projections; OpenSearch scope filter tests, build reuse, outbox replay and partial bulk failure. Measure memory and search latency.
5. M5: seal final choice, holdout protections, report generation, cancel/reconcile, deletion/restore. Test no adaptive holdout access and no-improvement output.
6. M6: local BFF/OIDC, workspace roles, live events, audit and approval; e2e tests and adversarial permission checks. No AWS dependency.

Read `validation-plan.md` before coding. Initial target is correctness and reproducibility, not table count. Any change to primary keys, tenant semantics, protocol identity or budget accounting requires ADR review; routine column/index changes should follow Alembic review. Keep migration owner separate; do not use ORM `create_all()` at runtime.

## 14. Open decisions and limitations

- This is a reference schema, not tested running PostgreSQL migrations. PostgreSQL server and Docker are unavailable in the authoring runtime; parser package installation was unavailable. Static catalog checks only; SQL may contain runtime/privilege/semantic defects. Validate with pinned Docker Compose before adoption.
- Actual embedding model/dimension, OpenSearch version and heap, corpus size and number of tenants, local Keycloak config, benchmark validity, latency constraints, provider prices, retention and MinIO distribution/license are not finalized. Mappings use illustrative 384-dimensional vectors.
- No production roles/passwords provisioned, no repository changes, no SQLAlchemy models/migrations generated, no dataset or actual experiment results fabricated. Transaction recipes include application guard steps; DDL alone cannot guarantee full security, exactly-once execution, true holdout independence or perfect external cost cap.
- Index selection is based on projected access patterns. Measure query plans and capacity before calling design optimal; reconsider per-project shards, row width and retention with real workloads.

## 15. Research references (official documentation unless noted)

1. PostgreSQL 17, constraints: https://www.postgresql.org/docs/17/ddl-constraints.html
2. PostgreSQL 17, row security policies: https://www.postgresql.org/docs/17/ddl-rowsecurity.html
3. PostgreSQL 17, JSON/JSONB: https://www.postgresql.org/docs/17/datatype-json.html
4. PostgreSQL 17, explicit locking: https://www.postgresql.org/docs/17/explicit-locking.html
5. PostgreSQL SELECT / SKIP LOCKED: https://www.postgresql.org/docs/17/sql-select.html (search result also inspected for v18)
6. PostgreSQL partial indexes: https://www.postgresql.org/docs/18/indexes-partial.html
7. OpenSearch vector field mapping: https://docs.opensearch.org/latest/mappings/supported-field-types/knn-vector/
8. OpenSearch vector filtering: https://docs.opensearch.org/latest/vector-search/filter-search-knn/index/
9. OpenSearch hybrid retrieval: https://docs.opensearch.org/latest/vector-search/ai-search/hybrid-search/index/
10. OpenSearch rank fusion: https://docs.opensearch.org/latest/vector-search/ai-search/hybrid-search/rrf/
11. OpenSearch strict mappings / alias changes: https://docs.opensearch.org/latest/mappings/mapping-parameters/dynamic/ ; https://docs.opensearch.org/latest/api-reference/alias/aliases-api/
12. LangGraph persistence and checkpointers: https://docs.langchain.com/oss/python/langgraph/persistence ; https://docs.langchain.com/oss/python/langgraph/checkpointers
13. LangGraph fault tolerance: https://docs.langchain.com/oss/python/langgraph/fault-tolerance
14. AWS Prescriptive Guidance, transactional outbox (pattern applicable locally): https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html
15. AWS S3 version IDs: https://docs.aws.amazon.com/AmazonS3/latest/userguide/versioning-workflows.html
16. AWS presigned URLs: https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-presigned-url.html
17. ir-measures documentation, ranking metrics: https://ir-measur.es/en/latest/measures.html

References consulted 2026-11-29. `latest` pages describe current docs, not guaranteed compatibility with any yet-unpinned package. Source documents are the user/project plans, not evidence of completed implementation.


---

# Appendix A — Complete physical data dictionary

# V1 physical data dictionary

Generated from the same definitions as `postgresql-schema.sql`. Types and constraints are reference DDL, not applied migrations. Scope columns are repeated deliberately for tenant-safe foreign keys. `id` is generated where the table has a surrogate key. All timestamps are UTC instants (`timestamptz`); display timezone is a UI concern.

## `ar.users` — M6

OIDC identity, not password storage. CLI fixture user uses a distinct local issuer.

| Column | SQL definition |
|---|---|
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `issuer` | `text NOT NULL` |
| `subject` | `text NOT NULL` |
| `display_name` | `text` |
| `email` | `text` |
| `disabled_at` | `timestamptz` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `updated_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (id)`
- `UNIQUE (issuer, subject)`

## `ar.sessions` — M6

BFF session hashes, encrypted provider token envelope, expiry and revocation.

| Column | SQL definition |
|---|---|
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `user_id` | `uuid NOT NULL` |
| `token_hash` | `ar.sha256 NOT NULL` |
| `encrypted_tokens` | `bytea` |
| `key_id` | `text` |
| `csrf_token_hash` | `ar.sha256` |
| `expires_at` | `timestamptz NOT NULL` |
| `idle_expires_at` | `timestamptz NOT NULL` |
| `revoked_at` | `timestamptz` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (id)`
- `FOREIGN KEY (user_id) REFERENCES ar.users (id)`
- `UNIQUE (token_hash)`
- `CHECK (idle_expires_at <= expires_at)`
- `CHECK ((encrypted_tokens IS NULL) = (key_id IS NULL))`

## `ar.workspaces` — M1

Tenant root, lifecycle and deletion boundary.

| Column | SQL definition |
|---|---|
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `name` | `text NOT NULL` |
| `status` | `text NOT NULL CHECK (status IN ('active','deleting','deleted'))` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `updated_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (id)`

## `ar.memberships` — M6

User membership and workspace role.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `user_id` | `uuid NOT NULL` |
| `role` | `text NOT NULL CHECK (role IN ('owner','developer','viewer'))` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, user_id)`
- `FOREIGN KEY (workspace_id) REFERENCES ar.workspaces (id)`
- `FOREIGN KEY (user_id) REFERENCES ar.users (id)`

## `ar.projects` — M1

Research project; all V1 members share project access unless later ACL feature.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `name` | `text NOT NULL` |
| `domain` | `text NOT NULL DEFAULT 'rag_retrieval' CHECK (domain = 'rag_retrieval')` |
| `status` | `text NOT NULL CHECK (status IN ('active','archived','deleting','deleted'))` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `updated_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, id)`
- `FOREIGN KEY (workspace_id) REFERENCES ar.workspaces (id)`

## `ar.artifacts` — M1

Registry of non-secret immutable objects; never holds benchmark labels or final raw results.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `kind` | `text NOT NULL` |
| `bucket` | `text NOT NULL` |
| `object_key` | `text NOT NULL` |
| `object_version` | `text NOT NULL` |
| `sha256` | `ar.sha256 NOT NULL` |
| `size_bytes` | `bigint NOT NULL CHECK (size_bytes >= 0)` |
| `media_type` | `text NOT NULL` |
| `status` | `text NOT NULL CHECK (status IN ('pending','ready','missing','deleting','deleted'))` |
| `metadata` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(metadata) = 'object')` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `retention_until` | `timestamptz` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)`
- `UNIQUE (bucket, object_key, object_version)`
- `CHECK (bucket IN ('ar-sources','ar-artifacts','ar-reports'))`

## `ar.sources` — M1

Stable logical document/source ID; revisions live in source_versions.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `name` | `text NOT NULL` |
| `kind` | `text NOT NULL CHECK (kind IN ('document','literature','technical_note'))` |
| `status` | `text NOT NULL CHECK (status IN ('active','archived','deleting','deleted'))` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `updated_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)`

## `ar.source_versions` — M1

Immutable source revision and parser output references.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `source_id` | `uuid NOT NULL` |
| `revision` | `integer NOT NULL CHECK (revision > 0)` |
| `raw_artifact_id` | `uuid NOT NULL` |
| `parsed_artifact_id` | `uuid` |
| `content_sha256` | `ar.sha256 NOT NULL` |
| `parser_version` | `text NOT NULL` |
| `status` | `text NOT NULL CHECK (status IN ('pending','processing','ready','failed'))` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `ready_at` | `timestamptz` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)`
- `FOREIGN KEY (workspace_id, project_id, source_id) REFERENCES ar.sources (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, raw_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, parsed_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id)`
- `UNIQUE (workspace_id, project_id, source_id, revision)`
- `UNIQUE (workspace_id, project_id, source_id, id)`

## `ar.corpus_versions` — M2

Immutable set of exact source revisions; freeze before benchmark use.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `name` | `text NOT NULL` |
| `manifest_sha256` | `ar.sha256 NOT NULL` |
| `manifest_artifact_id` | `uuid NOT NULL` |
| `status` | `text NOT NULL CHECK (status IN ('draft','frozen','retired'))` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `frozen_at` | `timestamptz` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)`
- `FOREIGN KEY (workspace_id, project_id, manifest_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id)`
- `UNIQUE (workspace_id, project_id, manifest_sha256)`

## `ar.corpus_documents` — M2

Corpus membership; one revision per logical document.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `corpus_version_id` | `uuid NOT NULL` |
| `source_id` | `uuid NOT NULL` |
| `source_version_id` | `uuid NOT NULL` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, corpus_version_id, source_id)`
- `FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)`
- `FOREIGN KEY (workspace_id, project_id, corpus_version_id) REFERENCES ar.corpus_versions (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, source_id, source_version_id) REFERENCES ar.source_versions (workspace_id, project_id, source_id, id)`

## `ar.datasets` — M2

Logical labeled benchmark (metadata only).

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `name` | `text NOT NULL` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)`

## `ar.dataset_versions` — M2

Frozen benchmark manifest tied to exact corpus; no labels in public rows.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `dataset_id` | `uuid NOT NULL` |
| `corpus_version_id` | `uuid NOT NULL` |
| `revision` | `integer NOT NULL CHECK (revision > 0)` |
| `manifest_sha256` | `ar.sha256 NOT NULL` |
| `status` | `text NOT NULL CHECK (status IN ('draft','frozen','retired'))` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `frozen_at` | `timestamptz` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)`
- `FOREIGN KEY (workspace_id, project_id, dataset_id) REFERENCES ar.datasets (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, corpus_version_id) REFERENCES ar.corpus_versions (workspace_id, project_id, id)`
- `UNIQUE (workspace_id, project_id, dataset_id, revision)`

## `ar.benchmark_splits` — M2

Public split metadata, counts and digest; object locations are in vault.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `dataset_version_id` | `uuid NOT NULL` |
| `split` | `text NOT NULL CHECK (split IN ('development','validation','holdout'))` |
| `split_sha256` | `ar.sha256 NOT NULL` |
| `query_count` | `integer NOT NULL CHECK (query_count > 0)` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)`
- `FOREIGN KEY (workspace_id, project_id, dataset_version_id) REFERENCES ar.dataset_versions (workspace_id, project_id, id)`
- `UNIQUE (workspace_id, project_id, dataset_version_id, split)`

## `vault.split_objects` — M2

Evaluator-only immutable query and relevance artifacts, physically separate bucket credentials.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `split_id` | `uuid NOT NULL` |
| `kind` | `text NOT NULL CHECK (kind IN ('queries','qrels'))` |
| `bucket` | `text NOT NULL CHECK (bucket = 'ar-benchmarks')` |
| `object_key` | `text NOT NULL` |
| `object_version` | `text NOT NULL` |
| `sha256` | `ar.sha256 NOT NULL` |
| `size_bytes` | `bigint NOT NULL CHECK (size_bytes >= 0)` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)`
- `FOREIGN KEY (workspace_id, project_id, split_id) REFERENCES ar.benchmark_splits (workspace_id, project_id, id)`
- `UNIQUE (workspace_id, project_id, split_id, kind)`
- `UNIQUE (bucket, object_key, object_version)`

## `ar.evaluation_protocols` — M2

Frozen experiment contract: exact dataset, metric, objective, constraints, versions.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `dataset_version_id` | `uuid NOT NULL` |
| `name` | `text NOT NULL` |
| `operator_version` | `text NOT NULL` |
| `evaluator_version` | `text NOT NULL` |
| `primary_metric` | `text NOT NULL` |
| `direction` | `text NOT NULL CHECK (direction IN ('minimize','maximize'))` |
| `reporting_cutoff` | `integer NOT NULL CHECK (reporting_cutoff = 10)` |
| `minimum_gain` | `ar.finite_number NOT NULL CHECK (minimum_gain >= 0)` |
| `constraints` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(constraints) = 'object')` |
| `measurement_policy` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(measurement_policy) = 'object')` |
| `protocol_sha256` | `ar.sha256 NOT NULL` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)`
- `FOREIGN KEY (workspace_id, project_id, dataset_version_id) REFERENCES ar.dataset_versions (workspace_id, project_id, id)`
- `UNIQUE (workspace_id, project_id, protocol_sha256)`

## `ar.campaigns` — M2

Research objective, lifecycle, graph thread and bounded spend/experiments.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `protocol_id` | `uuid NOT NULL` |
| `created_by` | `uuid` |
| `objective` | `text NOT NULL` |
| `status` | `text NOT NULL CHECK (status IN ('draft','queued','running','pausing','paused','awaiting_approval','finalizing','cancelling','cancelled','failed','completed'))` |
| `outcome` | `text CHECK (outcome IN ('verified_improvement','no_verified_improvement','inconclusive'))` |
| `graph_thread_id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `graph_version` | `text NOT NULL` |
| `policy` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(policy) = 'object')` |
| `max_experiments` | `integer NOT NULL CHECK (max_experiments > 0)` |
| `max_parallel_experiments` | `integer NOT NULL CHECK (max_parallel_experiments > 0)` |
| `experiments_admitted` | `integer NOT NULL CHECK (experiments_admitted >= 0)` |
| `budget_limit_micros` | `ar.usd_micros NOT NULL DEFAULT 0` |
| `reserved_micros` | `ar.usd_micros NOT NULL DEFAULT 0` |
| `spent_micros` | `ar.usd_micros NOT NULL DEFAULT 0` |
| `row_version` | `bigint NOT NULL DEFAULT 0 CHECK (row_version >= 0)` |
| `event_sequence` | `bigint NOT NULL DEFAULT 0 CHECK (event_sequence >= 0)` |
| `baseline_experiment_id` | `uuid` |
| `best_experiment_id` | `uuid` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `updated_at` | `timestamptz NOT NULL DEFAULT now()` |
| `finished_at` | `timestamptz` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)`
- `FOREIGN KEY (workspace_id, project_id, protocol_id) REFERENCES ar.evaluation_protocols (workspace_id, project_id, id)`
- `FOREIGN KEY (created_by) REFERENCES ar.users (id)`
- `UNIQUE (graph_thread_id)`
- `CHECK (experiments_admitted <= max_experiments)`
- `CHECK (max_parallel_experiments <= max_experiments)`
- `CHECK ((status = 'completed') = (outcome IS NOT NULL))`

## `ar.agents` — M3

Immutable validated AgentSpec snapshot and lifecycle, not credentials or entire chat.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `parent_agent_id` | `uuid` |
| `role` | `text NOT NULL` |
| `objective` | `text NOT NULL` |
| `model_provider` | `text NOT NULL` |
| `model_id` | `text NOT NULL` |
| `model_profile` | `text NOT NULL` |
| `prompt_version` | `text NOT NULL` |
| `policy_version` | `text NOT NULL` |
| `validated_spec` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(validated_spec) = 'object')` |
| `approved_grants` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(approved_grants) = 'object')` |
| `spec_sha256` | `ar.sha256 NOT NULL` |
| `delegation_depth` | `integer NOT NULL CHECK (delegation_depth >= 0)` |
| `status` | `text NOT NULL CHECK (status IN ('created','active','retired','failed'))` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `retired_at` | `timestamptz` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, parent_agent_id) REFERENCES ar.agents (workspace_id, project_id, campaign_id, id)`
- `CHECK (parent_agent_id IS NULL OR parent_agent_id <> id)`

## `ar.tasks` — M3

Logical agent task, structured input/output summary and status.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `agent_id` | `uuid` |
| `parent_task_id` | `uuid` |
| `task_type` | `text NOT NULL` |
| `objective` | `text NOT NULL` |
| `input_payload` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(input_payload) = 'object')` |
| `result_summary` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(result_summary) = 'object')` |
| `result_artifact_id` | `uuid` |
| `operation_key` | `text NOT NULL` |
| `status` | `text NOT NULL CHECK (status IN ('pending','queued','running','succeeded','failed','cancelled'))` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `updated_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, agent_id) REFERENCES ar.agents (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, parent_task_id) REFERENCES ar.tasks (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, result_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id)`
- `UNIQUE (workspace_id, project_id, campaign_id, operation_key)`
- `CHECK (parent_task_id IS NULL OR parent_task_id <> id)`

## `ar.task_dependencies` — M3

Normalized task DAG edges; cycle check in transaction.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `task_id` | `uuid NOT NULL` |
| `depends_on_task_id` | `uuid NOT NULL` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, task_id, depends_on_task_id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, task_id) REFERENCES ar.tasks (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, depends_on_task_id) REFERENCES ar.tasks (workspace_id, project_id, campaign_id, id)`
- `CHECK (task_id <> depends_on_task_id)`

## `ar.hypotheses` — M3

Testable proposal and uncertainty; no agent claim treated as official metric.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `agent_id` | `uuid` |
| `task_id` | `uuid` |
| `claim` | `text NOT NULL` |
| `rationale` | `text NOT NULL` |
| `uncertainty` | `text` |
| `proposal` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(proposal) = 'object')` |
| `status` | `text NOT NULL CHECK (status IN ('proposed','accepted','rejected','tested'))` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, agent_id) REFERENCES ar.agents (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, task_id) REFERENCES ar.tasks (workspace_id, project_id, campaign_id, id)`

## `ar.experiments` — M2

Logical baseline or candidate; exact parent, typed normalized config and reproducibility identity.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `hypothesis_id` | `uuid` |
| `parent_experiment_id` | `uuid` |
| `kind` | `text NOT NULL CHECK (kind IN ('baseline','candidate'))` |
| `configuration` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(configuration) = 'object')` |
| `config_schema_version` | `integer NOT NULL CHECK (config_schema_version > 0)` |
| `fingerprint` | `ar.sha256 NOT NULL` |
| `status` | `text NOT NULL CHECK (status IN ('proposed','validated','queued','executing','evaluating','eligible','rejected','confirmed','failed','cancelled'))` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `updated_at` | `timestamptz NOT NULL DEFAULT now()` |
| `failure_code` | `text` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, hypothesis_id) REFERENCES ar.hypotheses (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, parent_experiment_id) REFERENCES ar.experiments (workspace_id, project_id, campaign_id, id)`
- `UNIQUE (workspace_id, project_id, campaign_id, fingerprint)`
- `CHECK ((kind = 'baseline' AND parent_experiment_id IS NULL AND hypothesis_id IS NULL) OR (kind = 'candidate' AND parent_experiment_id IS NOT NULL AND hypothesis_id IS NOT NULL))`
- `CHECK (parent_experiment_id IS NULL OR parent_experiment_id <> id)`

## `ar.experiment_attempts` — M2

One physical run/retry/repeat; external operation identity, seed, environment and artifact refs.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `experiment_id` | `uuid NOT NULL` |
| `attempt_no` | `integer NOT NULL CHECK (attempt_no > 0)` |
| `purpose` | `text NOT NULL CHECK (purpose IN ('validation','confirmation','final'))` |
| `operation_id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `seed` | `bigint` |
| `provider` | `text NOT NULL` |
| `provider_run_id` | `text` |
| `environment` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(environment) = 'object')` |
| `resource_usage` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(resource_usage) = 'object')` |
| `manifest_artifact_id` | `uuid` |
| `status` | `text NOT NULL CHECK (status IN ('queued','running','succeeded','failed','timed_out','cancelling','cancelled','uncertain'))` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `started_at` | `timestamptz` |
| `finished_at` | `timestamptz` |
| `failure_code` | `text` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, experiment_id) REFERENCES ar.experiments (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, manifest_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id)`
- `UNIQUE (workspace_id, project_id, campaign_id, experiment_id, attempt_no)`
- `UNIQUE (workspace_id, project_id, campaign_id, experiment_id, id)`
- `UNIQUE (operation_id)`

## `ar.evaluations` — M2

Official non-holdout score record; evaluator-only writer.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `experiment_id` | `uuid NOT NULL` |
| `attempt_id` | `uuid NOT NULL` |
| `stage` | `text NOT NULL CHECK (stage IN ('development','validation','confirmation'))` |
| `evaluation_key` | `text NOT NULL` |
| `evaluator_build` | `text NOT NULL` |
| `input_sha256` | `ar.sha256 NOT NULL` |
| `passed` | `boolean NOT NULL` |
| `constraint_results` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(constraint_results) = 'object')` |
| `details_artifact_id` | `uuid` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, experiment_id, attempt_id) REFERENCES ar.experiment_attempts (workspace_id, project_id, campaign_id, experiment_id, id)`
- `FOREIGN KEY (workspace_id, project_id, details_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id)`
- `UNIQUE (workspace_id, project_id, campaign_id, evaluation_key)`

## `ar.metrics` — M2

One scalar metric per official evaluation; values finite and units explicit.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `evaluation_id` | `uuid NOT NULL` |
| `metric_name` | `text NOT NULL` |
| `value` | `ar.finite_number NOT NULL` |
| `unit` | `text NOT NULL` |
| `sample_count` | `integer CHECK (sample_count > 0)` |
| `lower_ci` | `ar.finite_number` |
| `upper_ci` | `ar.finite_number` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, evaluation_id, metric_name)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, evaluation_id) REFERENCES ar.evaluations (workspace_id, project_id, campaign_id, id)`
- `CHECK ((lower_ci IS NULL AND upper_ci IS NULL) OR (lower_ci IS NOT NULL AND upper_ci IS NOT NULL AND lower_ci <= upper_ci))`

## `ar.finalizations` — M5

Sealed final selection; one finalization per campaign; no scores in this table.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `baseline_experiment_id` | `uuid NOT NULL` |
| `candidate_experiment_id` | `uuid NOT NULL` |
| `holdout_split_id` | `uuid NOT NULL` |
| `selected_at` | `timestamptz NOT NULL DEFAULT now()` |
| `status` | `text NOT NULL CHECK (status IN ('sealed','running','completed','inconclusive'))` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, baseline_experiment_id) REFERENCES ar.experiments (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, candidate_experiment_id) REFERENCES ar.experiments (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, holdout_split_id) REFERENCES ar.benchmark_splits (workspace_id, project_id, id)`
- `UNIQUE (workspace_id, project_id, campaign_id)`
- `CHECK (baseline_experiment_id <> candidate_experiment_id)`

## `vault.holdout_consumptions` — M5

Holdout exposure registry; record before first protected query, one content digest per workspace.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `finalization_id` | `uuid NOT NULL` |
| `holdout_sha256` | `ar.sha256 NOT NULL` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, finalization_id) REFERENCES ar.finalizations (workspace_id, project_id, campaign_id, id)`
- `UNIQUE (workspace_id, holdout_sha256)`
- `UNIQUE (workspace_id, project_id, campaign_id, finalization_id)`

## `vault.final_scores` — M5

Restricted final pair scores and private evidence location. Publish only after terminal decision.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `finalization_id` | `uuid NOT NULL` |
| `experiment_id` | `uuid NOT NULL` |
| `attempt_id` | `uuid NOT NULL` |
| `side` | `text NOT NULL CHECK (side IN ('baseline','candidate'))` |
| `metrics` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(metrics) = 'object')` |
| `constraints` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(constraints) = 'object')` |
| `passed` | `boolean NOT NULL` |
| `evidence_sha256` | `ar.sha256 NOT NULL` |
| `private_object_key` | `text NOT NULL` |
| `private_object_version` | `text NOT NULL` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, finalization_id) REFERENCES ar.finalizations (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, experiment_id, attempt_id) REFERENCES ar.experiment_attempts (workspace_id, project_id, campaign_id, experiment_id, id)`
- `UNIQUE (workspace_id, project_id, campaign_id, finalization_id, side)`

## `ar.research_findings` — M4

Searchable factual or speculative observation, with lifecycle and provenance.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `agent_id` | `uuid` |
| `hypothesis_id` | `uuid` |
| `evaluation_id` | `uuid` |
| `kind` | `text NOT NULL CHECK (kind IN ('observation','hypothesis','verified_result','negative_result'))` |
| `title` | `text NOT NULL` |
| `body` | `text NOT NULL` |
| `revision` | `integer NOT NULL DEFAULT 1 CHECK (revision > 0)` |
| `status` | `text NOT NULL CHECK (status IN ('active','superseded','retracted'))` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `updated_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, agent_id) REFERENCES ar.agents (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, hypothesis_id) REFERENCES ar.hypotheses (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, evaluation_id) REFERENCES ar.evaluations (workspace_id, project_id, campaign_id, id)`
- `CHECK (kind NOT IN ('verified_result','negative_result') OR evaluation_id IS NOT NULL)`

## `ar.finding_sources` — M4

Precise source-version citations for findings.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `finding_id` | `uuid NOT NULL` |
| `source_version_id` | `uuid NOT NULL` |
| `locator` | `text NOT NULL` |
| `excerpt_sha256` | `ar.sha256 NOT NULL` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, finding_id) REFERENCES ar.research_findings (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, source_version_id) REFERENCES ar.source_versions (workspace_id, project_id, id)`
- `UNIQUE (workspace_id, project_id, campaign_id, finding_id, source_version_id, locator)`

## `ar.search_builds` — M4

Derived knowledge or candidate index generation, fingerprint, manifest and readiness.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `purpose` | `text NOT NULL CHECK (purpose IN ('knowledge','memory','candidate'))` |
| `corpus_version_id` | `uuid` |
| `build_sha256` | `ar.sha256 NOT NULL` |
| `index_name` | `text NOT NULL` |
| `mapping_version` | `text NOT NULL` |
| `embedding_model` | `text NOT NULL` |
| `embedding_dimension` | `integer NOT NULL CHECK (embedding_dimension > 0)` |
| `settings` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(settings) = 'object')` |
| `status` | `text NOT NULL CHECK (status IN ('pending','building','ready','failed','deleting','deleted'))` |
| `document_count` | `integer NOT NULL CHECK (document_count >= 0)` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `ready_at` | `timestamptz` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)`
- `FOREIGN KEY (workspace_id, project_id, corpus_version_id) REFERENCES ar.corpus_versions (workspace_id, project_id, id)`
- `UNIQUE (index_name)`
- `UNIQUE (workspace_id, project_id, purpose, build_sha256)`
- `CHECK (purpose <> 'candidate' OR corpus_version_id IS NOT NULL)`

## `ar.attempt_search_builds` — M4

Exact candidate index generation used by an attempt; build identity is not the trial identity.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `attempt_id` | `uuid NOT NULL` |
| `search_build_id` | `uuid NOT NULL` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, attempt_id, search_build_id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, attempt_id) REFERENCES ar.experiment_attempts (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, search_build_id) REFERENCES ar.search_builds (workspace_id, project_id, id)`

## `ar.attempt_artifacts` — M2

Typed links for logs, predictions, resource reports and reproducibility artifacts (non-holdout only).

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `attempt_id` | `uuid NOT NULL` |
| `artifact_id` | `uuid NOT NULL` |
| `kind` | `text NOT NULL` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, attempt_id, artifact_id, kind)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, attempt_id) REFERENCES ar.experiment_attempts (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id)`

## `ar.jobs` — M2

Durable queue including ingest/index jobs before a campaign exists.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `campaign_id` | `uuid` |
| `task_id` | `uuid` |
| `attempt_id` | `uuid` |
| `job_type` | `text NOT NULL` |
| `operation_key` | `text NOT NULL` |
| `payload` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(payload) = 'object')` |
| `status` | `text NOT NULL CHECK (status IN ('queued','running','succeeded','failed','cancelled','reconciling'))` |
| `priority` | `integer NOT NULL DEFAULT 0` |
| `run_after` | `timestamptz NOT NULL DEFAULT now()` |
| `lease_owner` | `text` |
| `lease_until` | `timestamptz` |
| `fencing_token` | `bigint NOT NULL DEFAULT 0 CHECK (fencing_token >= 0)` |
| `attempt_count` | `integer NOT NULL CHECK (attempt_count >= 0)` |
| `max_attempts` | `integer NOT NULL CHECK (max_attempts > 0)` |
| `last_error_code` | `text` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `updated_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, task_id) REFERENCES ar.tasks (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, attempt_id) REFERENCES ar.experiment_attempts (workspace_id, project_id, campaign_id, id)`
- `UNIQUE (workspace_id, project_id, operation_key)`
- `CHECK (campaign_id IS NOT NULL OR (task_id IS NULL AND attempt_id IS NULL))`
- `CHECK (status <> 'running' OR (lease_owner IS NOT NULL AND lease_until IS NOT NULL))`

## `ar.outbox_events` — M4

Durable versioned events, not authoritative business state.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `campaign_id` | `uuid` |
| `event_type` | `text NOT NULL` |
| `aggregate_id` | `uuid NOT NULL` |
| `aggregate_version` | `bigint NOT NULL CHECK (aggregate_version >= 0)` |
| `schema_version` | `integer NOT NULL CHECK (schema_version > 0)` |
| `payload` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(payload) = 'object')` |
| `status` | `text NOT NULL CHECK (status IN ('pending','publishing','published','failed'))` |
| `run_after` | `timestamptz NOT NULL DEFAULT now()` |
| `lease_owner` | `text` |
| `lease_until` | `timestamptz` |
| `fencing_token` | `bigint NOT NULL DEFAULT 0 CHECK (fencing_token >= 0)` |
| `attempt_count` | `integer NOT NULL CHECK (attempt_count >= 0)` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `published_at` | `timestamptz` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `UNIQUE (workspace_id, project_id, event_type, aggregate_id, aggregate_version)`

## `ar.budget_reservations` — M3

Outstanding estimate per external operation; unknown charges remain reserved.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `operation_key` | `text NOT NULL` |
| `category` | `text NOT NULL` |
| `reserved_amount_micros` | `ar.usd_micros NOT NULL DEFAULT 0` |
| `settled_amount_micros` | `ar.usd_micros NOT NULL DEFAULT 0` |
| `status` | `text NOT NULL CHECK (status IN ('reserved','settled','released','uncertain'))` |
| `rate_card_version` | `text NOT NULL` |
| `usage_estimate` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(usage_estimate) = 'object')` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `closed_at` | `timestamptz` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `UNIQUE (workspace_id, project_id, campaign_id, operation_key)`
- `CHECK (reserved_amount_micros > 0)`

## `ar.usage_ledger` — M3

Append-only reserve/settle/release/adjust entries with idempotency; exact USD micros.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `reservation_id` | `uuid NOT NULL` |
| `entry_key` | `text NOT NULL` |
| `entry_type` | `text NOT NULL CHECK (entry_type IN ('reserve','settle','release','adjust'))` |
| `reserved_delta_micros` | `bigint NOT NULL` |
| `spent_delta_micros` | `bigint NOT NULL` |
| `provider_usage_id` | `text` |
| `usage` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(usage) = 'object')` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, reservation_id) REFERENCES ar.budget_reservations (workspace_id, project_id, campaign_id, id)`
- `UNIQUE (workspace_id, project_id, campaign_id, entry_key)`
- `CHECK ((entry_type = 'reserve' AND reserved_delta_micros > 0 AND spent_delta_micros = 0) OR (entry_type = 'settle' AND reserved_delta_micros <= 0 AND spent_delta_micros >= 0) OR (entry_type = 'release' AND reserved_delta_micros < 0 AND spent_delta_micros = 0) OR (entry_type = 'adjust' AND reserved_delta_micros = 0 AND spent_delta_micros <> 0))`

## `ar.campaign_events` — M6

Sanitized UI stream; transactional monotonically increasing cursor per campaign.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `sequence` | `bigint NOT NULL CHECK (sequence > 0)` |
| `event_type` | `text NOT NULL` |
| `schema_version` | `integer NOT NULL CHECK (schema_version > 0)` |
| `payload` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(payload) = 'object')` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, sequence)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`

## `ar.approvals` — M6

Human approval for exact action digest; single use, expiry and decision.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `requested_by` | `uuid NOT NULL` |
| `decided_by` | `uuid` |
| `action_type` | `text NOT NULL` |
| `action_sha256` | `ar.sha256 NOT NULL` |
| `action_payload` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(action_payload) = 'object')` |
| `status` | `text NOT NULL CHECK (status IN ('pending','approved','denied','expired','consumed'))` |
| `expires_at` | `timestamptz NOT NULL` |
| `decided_at` | `timestamptz` |
| `consumed_at` | `timestamptz` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (requested_by) REFERENCES ar.users (id)`
- `FOREIGN KEY (decided_by) REFERENCES ar.users (id)`

## `ar.reports` — M5

Immutable released report revision, final outcome and evidence manifest.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `project_id` | `uuid NOT NULL` |
| `campaign_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `report_artifact_id` | `uuid NOT NULL` |
| `manifest_artifact_id` | `uuid NOT NULL` |
| `finalization_id` | `uuid` |
| `revision` | `integer NOT NULL CHECK (revision > 0)` |
| `outcome` | `text NOT NULL CHECK (outcome IN ('verified_improvement','no_verified_improvement','inconclusive','cancelled','failed'))` |
| `published_summary` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(published_summary) = 'object')` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, project_id, campaign_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, report_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, manifest_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id)`
- `FOREIGN KEY (workspace_id, project_id, campaign_id, finalization_id) REFERENCES ar.finalizations (workspace_id, project_id, campaign_id, id)`
- `UNIQUE (workspace_id, project_id, campaign_id, revision)`
- `CHECK (outcome <> 'verified_improvement' OR finalization_id IS NOT NULL)`

## `ar.audit_events` — M6

Append-only security/action audit, bounded sanitized metadata, no sensitive payload.

| Column | SQL definition |
|---|---|
| `workspace_id` | `uuid NOT NULL` |
| `id` | `uuid NOT NULL DEFAULT gen_random_uuid()` |
| `project_id` | `uuid` |
| `actor_user_id` | `uuid` |
| `actor_kind` | `text NOT NULL` |
| `actor_ref` | `text NOT NULL` |
| `action` | `text NOT NULL` |
| `target_type` | `text NOT NULL` |
| `target_id` | `text NOT NULL` |
| `outcome` | `text NOT NULL` |
| `request_id` | `text` |
| `details` | `jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(details) = 'object')` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

**Keys and constraints**

- `PRIMARY KEY (workspace_id, id)`
- `FOREIGN KEY (workspace_id) REFERENCES ar.workspaces (id)`
- `FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)`
- `FOREIGN KEY (actor_user_id) REFERENCES ar.users (id)`


---

# Appendix B — PostgreSQL reference DDL

```sql
-- Research V1 reference physical schema, PostgreSQL 17-compatible target.
-- Run once on a NEW disposable database as a dedicated migration owner.
-- NOT a production migration; role login provisioning and integration tests required.
BEGIN;
CREATE SCHEMA ar;
CREATE SCHEMA vault;
REVOKE ALL ON SCHEMA ar, vault FROM PUBLIC;
CREATE DOMAIN ar.sha256 AS text CHECK (VALUE ~ '^[0-9a-f]{64}$');
CREATE DOMAIN ar.usd_micros AS bigint CHECK (VALUE >= 0);
CREATE DOMAIN ar.finite_number AS double precision CHECK (VALUE > '-Infinity'::float8 AND VALUE < 'Infinity'::float8);
CREATE FUNCTION ar.workspace_context() RETURNS uuid LANGUAGE sql STABLE AS $$
  SELECT nullif(current_setting('app.workspace_id', true), '')::uuid
$$;
-- SET LOCAL app.workspace_id = '<authorized UUID>' inside each trusted transaction.
-- Context is not a credential; never expose SQL or arbitrary SET to agents/users.

-- M6: OIDC identity, not password storage. CLI fixture user uses a distinct local issuer.
CREATE TABLE ar.users (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    issuer text NOT NULL,
    subject text NOT NULL,
    display_name text,
    email text,
    disabled_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (id),
    UNIQUE (issuer, subject)
);

-- M6: BFF session hashes, encrypted provider token envelope, expiry and revocation.
CREATE TABLE ar.sessions (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL,
    token_hash ar.sha256 NOT NULL,
    encrypted_tokens bytea,
    key_id text,
    csrf_token_hash ar.sha256,
    expires_at timestamptz NOT NULL,
    idle_expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (id),
    FOREIGN KEY (user_id) REFERENCES ar.users (id),
    UNIQUE (token_hash),
    CHECK (idle_expires_at <= expires_at),
    CHECK ((encrypted_tokens IS NULL) = (key_id IS NULL))
);

-- M1: Tenant root, lifecycle and deletion boundary.
CREATE TABLE ar.workspaces (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    name text NOT NULL,
    status text NOT NULL CHECK (status IN ('active','deleting','deleted')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (id)
);

-- M6: User membership and workspace role.
CREATE TABLE ar.memberships (
    workspace_id uuid NOT NULL,
    user_id uuid NOT NULL,
    role text NOT NULL CHECK (role IN ('owner','developer','viewer')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, user_id),
    FOREIGN KEY (workspace_id) REFERENCES ar.workspaces (id),
    FOREIGN KEY (user_id) REFERENCES ar.users (id)
);

-- M1: Research project; all V1 members share project access unless later ACL feature.
CREATE TABLE ar.projects (
    workspace_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    name text NOT NULL,
    domain text NOT NULL DEFAULT 'rag_retrieval' CHECK (domain = 'rag_retrieval'),
    status text NOT NULL CHECK (status IN ('active','archived','deleting','deleted')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, id),
    FOREIGN KEY (workspace_id) REFERENCES ar.workspaces (id)
);

-- M1: Registry of non-secret immutable objects; never holds benchmark labels or final raw results.
CREATE TABLE ar.artifacts (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    kind text NOT NULL,
    bucket text NOT NULL,
    object_key text NOT NULL,
    object_version text NOT NULL,
    sha256 ar.sha256 NOT NULL,
    size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
    media_type text NOT NULL,
    status text NOT NULL CHECK (status IN ('pending','ready','missing','deleting','deleted')),
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(metadata) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    retention_until timestamptz,
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
    UNIQUE (bucket, object_key, object_version),
    CHECK (bucket IN ('ar-sources','ar-artifacts','ar-reports'))
);

-- M1: Stable logical document/source ID; revisions live in source_versions.
CREATE TABLE ar.sources (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    name text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('document','literature','technical_note')),
    status text NOT NULL CHECK (status IN ('active','archived','deleting','deleted')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)
);

-- M1: Immutable source revision and parser output references.
CREATE TABLE ar.source_versions (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    source_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    raw_artifact_id uuid NOT NULL,
    parsed_artifact_id uuid,
    content_sha256 ar.sha256 NOT NULL,
    parser_version text NOT NULL,
    status text NOT NULL CHECK (status IN ('pending','processing','ready','failed')),
    created_at timestamptz NOT NULL DEFAULT now(),
    ready_at timestamptz,
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
    FOREIGN KEY (workspace_id, project_id, source_id) REFERENCES ar.sources (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, raw_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, parsed_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, source_id, revision),
    UNIQUE (workspace_id, project_id, source_id, id)
);

-- M2: Immutable set of exact source revisions; freeze before benchmark use.
CREATE TABLE ar.corpus_versions (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    name text NOT NULL,
    manifest_sha256 ar.sha256 NOT NULL,
    manifest_artifact_id uuid NOT NULL,
    status text NOT NULL CHECK (status IN ('draft','frozen','retired')),
    created_at timestamptz NOT NULL DEFAULT now(),
    frozen_at timestamptz,
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
    FOREIGN KEY (workspace_id, project_id, manifest_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, manifest_sha256)
);

-- M2: Corpus membership; one revision per logical document.
CREATE TABLE ar.corpus_documents (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    corpus_version_id uuid NOT NULL,
    source_id uuid NOT NULL,
    source_version_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, corpus_version_id, source_id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
    FOREIGN KEY (workspace_id, project_id, corpus_version_id) REFERENCES ar.corpus_versions (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, source_id, source_version_id) REFERENCES ar.source_versions (workspace_id, project_id, source_id, id)
);

-- M2: Logical labeled benchmark (metadata only).
CREATE TABLE ar.datasets (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    name text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id)
);

-- M2: Frozen benchmark manifest tied to exact corpus; no labels in public rows.
CREATE TABLE ar.dataset_versions (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    dataset_id uuid NOT NULL,
    corpus_version_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    manifest_sha256 ar.sha256 NOT NULL,
    status text NOT NULL CHECK (status IN ('draft','frozen','retired')),
    created_at timestamptz NOT NULL DEFAULT now(),
    frozen_at timestamptz,
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
    FOREIGN KEY (workspace_id, project_id, dataset_id) REFERENCES ar.datasets (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, corpus_version_id) REFERENCES ar.corpus_versions (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, dataset_id, revision)
);

-- M2: Public split metadata, counts and digest; object locations are in vault.
CREATE TABLE ar.benchmark_splits (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    dataset_version_id uuid NOT NULL,
    split text NOT NULL CHECK (split IN ('development','validation','holdout')),
    split_sha256 ar.sha256 NOT NULL,
    query_count integer NOT NULL CHECK (query_count > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
    FOREIGN KEY (workspace_id, project_id, dataset_version_id) REFERENCES ar.dataset_versions (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, dataset_version_id, split)
);

-- M2: Evaluator-only immutable query and relevance artifacts, physically separate bucket credentials.
CREATE TABLE vault.split_objects (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    split_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('queries','qrels')),
    bucket text NOT NULL CHECK (bucket = 'ar-benchmarks'),
    object_key text NOT NULL,
    object_version text NOT NULL,
    sha256 ar.sha256 NOT NULL,
    size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
    FOREIGN KEY (workspace_id, project_id, split_id) REFERENCES ar.benchmark_splits (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, split_id, kind),
    UNIQUE (bucket, object_key, object_version)
);

-- M2: Frozen experiment contract: exact dataset, metric, objective, constraints, versions.
CREATE TABLE ar.evaluation_protocols (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    dataset_version_id uuid NOT NULL,
    name text NOT NULL,
    operator_version text NOT NULL,
    evaluator_version text NOT NULL,
    primary_metric text NOT NULL,
    direction text NOT NULL CHECK (direction IN ('minimize','maximize')),
    reporting_cutoff integer NOT NULL CHECK (reporting_cutoff = 10),
    minimum_gain ar.finite_number NOT NULL CHECK (minimum_gain >= 0),
    constraints jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(constraints) = 'object'),
    measurement_policy jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(measurement_policy) = 'object'),
    protocol_sha256 ar.sha256 NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
    FOREIGN KEY (workspace_id, project_id, dataset_version_id) REFERENCES ar.dataset_versions (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, protocol_sha256)
);

-- M2: Research objective, lifecycle, graph thread and bounded spend/experiments.
CREATE TABLE ar.campaigns (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    protocol_id uuid NOT NULL,
    created_by uuid,
    objective text NOT NULL,
    status text NOT NULL CHECK (status IN ('draft','queued','running','pausing','paused','awaiting_approval','finalizing','cancelling','cancelled','failed','completed')),
    outcome text CHECK (outcome IN ('verified_improvement','no_verified_improvement','inconclusive')),
    graph_thread_id uuid NOT NULL DEFAULT gen_random_uuid(),
    graph_version text NOT NULL,
    policy jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(policy) = 'object'),
    max_experiments integer NOT NULL CHECK (max_experiments > 0),
    max_parallel_experiments integer NOT NULL CHECK (max_parallel_experiments > 0),
    experiments_admitted integer NOT NULL CHECK (experiments_admitted >= 0),
    budget_limit_micros ar.usd_micros NOT NULL DEFAULT 0,
    reserved_micros ar.usd_micros NOT NULL DEFAULT 0,
    spent_micros ar.usd_micros NOT NULL DEFAULT 0,
    row_version bigint NOT NULL DEFAULT 0 CHECK (row_version >= 0),
    event_sequence bigint NOT NULL DEFAULT 0 CHECK (event_sequence >= 0),
    baseline_experiment_id uuid,
    best_experiment_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
    FOREIGN KEY (workspace_id, project_id, protocol_id) REFERENCES ar.evaluation_protocols (workspace_id, project_id, id),
    FOREIGN KEY (created_by) REFERENCES ar.users (id),
    UNIQUE (graph_thread_id),
    CHECK (experiments_admitted <= max_experiments),
    CHECK (max_parallel_experiments <= max_experiments),
    CHECK ((status = 'completed') = (outcome IS NOT NULL))
);

-- M3: Immutable validated AgentSpec snapshot and lifecycle, not credentials or entire chat.
CREATE TABLE ar.agents (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    parent_agent_id uuid,
    role text NOT NULL,
    objective text NOT NULL,
    model_provider text NOT NULL,
    model_id text NOT NULL,
    model_profile text NOT NULL,
    prompt_version text NOT NULL,
    policy_version text NOT NULL,
    validated_spec jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(validated_spec) = 'object'),
    approved_grants jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(approved_grants) = 'object'),
    spec_sha256 ar.sha256 NOT NULL,
    delegation_depth integer NOT NULL CHECK (delegation_depth >= 0),
    status text NOT NULL CHECK (status IN ('created','active','retired','failed')),
    created_at timestamptz NOT NULL DEFAULT now(),
    retired_at timestamptz,
    PRIMARY KEY (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, parent_agent_id) REFERENCES ar.agents (workspace_id, project_id, campaign_id, id),
    CHECK (parent_agent_id IS NULL OR parent_agent_id <> id)
);

-- M3: Logical agent task, structured input/output summary and status.
CREATE TABLE ar.tasks (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    agent_id uuid,
    parent_task_id uuid,
    task_type text NOT NULL,
    objective text NOT NULL,
    input_payload jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(input_payload) = 'object'),
    result_summary jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(result_summary) = 'object'),
    result_artifact_id uuid,
    operation_key text NOT NULL,
    status text NOT NULL CHECK (status IN ('pending','queued','running','succeeded','failed','cancelled')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, agent_id) REFERENCES ar.agents (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, parent_task_id) REFERENCES ar.tasks (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, result_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, campaign_id, operation_key),
    CHECK (parent_task_id IS NULL OR parent_task_id <> id)
);

-- M3: Normalized task DAG edges; cycle check in transaction.
CREATE TABLE ar.task_dependencies (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    task_id uuid NOT NULL,
    depends_on_task_id uuid NOT NULL,
    PRIMARY KEY (workspace_id, project_id, campaign_id, task_id, depends_on_task_id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, task_id) REFERENCES ar.tasks (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, depends_on_task_id) REFERENCES ar.tasks (workspace_id, project_id, campaign_id, id),
    CHECK (task_id <> depends_on_task_id)
);

-- M3: Testable proposal and uncertainty; no agent claim treated as official metric.
CREATE TABLE ar.hypotheses (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    agent_id uuid,
    task_id uuid,
    claim text NOT NULL,
    rationale text NOT NULL,
    uncertainty text,
    proposal jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(proposal) = 'object'),
    status text NOT NULL CHECK (status IN ('proposed','accepted','rejected','tested')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, agent_id) REFERENCES ar.agents (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, task_id) REFERENCES ar.tasks (workspace_id, project_id, campaign_id, id)
);

-- M2: Logical baseline or candidate; exact parent, typed normalized config and reproducibility identity.
CREATE TABLE ar.experiments (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    hypothesis_id uuid,
    parent_experiment_id uuid,
    kind text NOT NULL CHECK (kind IN ('baseline','candidate')),
    configuration jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(configuration) = 'object'),
    config_schema_version integer NOT NULL CHECK (config_schema_version > 0),
    fingerprint ar.sha256 NOT NULL,
    status text NOT NULL CHECK (status IN ('proposed','validated','queued','executing','evaluating','eligible','rejected','confirmed','failed','cancelled')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    failure_code text,
    PRIMARY KEY (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, hypothesis_id) REFERENCES ar.hypotheses (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, parent_experiment_id) REFERENCES ar.experiments (workspace_id, project_id, campaign_id, id),
    UNIQUE (workspace_id, project_id, campaign_id, fingerprint),
    CHECK ((kind = 'baseline' AND parent_experiment_id IS NULL AND hypothesis_id IS NULL) OR (kind = 'candidate' AND parent_experiment_id IS NOT NULL AND hypothesis_id IS NOT NULL)),
    CHECK (parent_experiment_id IS NULL OR parent_experiment_id <> id)
);

-- M2: One physical run/retry/repeat; external operation identity, seed, environment and artifact refs.
CREATE TABLE ar.experiment_attempts (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    experiment_id uuid NOT NULL,
    attempt_no integer NOT NULL CHECK (attempt_no > 0),
    purpose text NOT NULL CHECK (purpose IN ('validation','confirmation','final')),
    operation_id uuid NOT NULL DEFAULT gen_random_uuid(),
    seed bigint,
    provider text NOT NULL,
    provider_run_id text,
    environment jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(environment) = 'object'),
    resource_usage jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(resource_usage) = 'object'),
    manifest_artifact_id uuid,
    status text NOT NULL CHECK (status IN ('queued','running','succeeded','failed','timed_out','cancelling','cancelled','uncertain')),
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz,
    failure_code text,
    PRIMARY KEY (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, experiment_id) REFERENCES ar.experiments (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, manifest_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, campaign_id, experiment_id, attempt_no),
    UNIQUE (workspace_id, project_id, campaign_id, experiment_id, id),
    UNIQUE (operation_id)
);

-- M2: Official non-holdout score record; evaluator-only writer.
CREATE TABLE ar.evaluations (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    experiment_id uuid NOT NULL,
    attempt_id uuid NOT NULL,
    stage text NOT NULL CHECK (stage IN ('development','validation','confirmation')),
    evaluation_key text NOT NULL,
    evaluator_build text NOT NULL,
    input_sha256 ar.sha256 NOT NULL,
    passed boolean NOT NULL,
    constraint_results jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(constraint_results) = 'object'),
    details_artifact_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, experiment_id, attempt_id) REFERENCES ar.experiment_attempts (workspace_id, project_id, campaign_id, experiment_id, id),
    FOREIGN KEY (workspace_id, project_id, details_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, campaign_id, evaluation_key)
);

-- M2: One scalar metric per official evaluation; values finite and units explicit.
CREATE TABLE ar.metrics (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    evaluation_id uuid NOT NULL,
    metric_name text NOT NULL,
    value ar.finite_number NOT NULL,
    unit text NOT NULL,
    sample_count integer CHECK (sample_count > 0),
    lower_ci ar.finite_number,
    upper_ci ar.finite_number,
    PRIMARY KEY (workspace_id, project_id, campaign_id, evaluation_id, metric_name),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, evaluation_id) REFERENCES ar.evaluations (workspace_id, project_id, campaign_id, id),
    CHECK ((lower_ci IS NULL AND upper_ci IS NULL) OR (lower_ci IS NOT NULL AND upper_ci IS NOT NULL AND lower_ci <= upper_ci))
);

-- M5: Sealed final selection; one finalization per campaign; no scores in this table.
CREATE TABLE ar.finalizations (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    baseline_experiment_id uuid NOT NULL,
    candidate_experiment_id uuid NOT NULL,
    holdout_split_id uuid NOT NULL,
    selected_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL CHECK (status IN ('sealed','running','completed','inconclusive')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, baseline_experiment_id) REFERENCES ar.experiments (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, candidate_experiment_id) REFERENCES ar.experiments (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, holdout_split_id) REFERENCES ar.benchmark_splits (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, campaign_id),
    CHECK (baseline_experiment_id <> candidate_experiment_id)
);

-- M5: Holdout exposure registry; record before first protected query, one content digest per workspace.
CREATE TABLE vault.holdout_consumptions (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    finalization_id uuid NOT NULL,
    holdout_sha256 ar.sha256 NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, finalization_id) REFERENCES ar.finalizations (workspace_id, project_id, campaign_id, id),
    UNIQUE (workspace_id, holdout_sha256),
    UNIQUE (workspace_id, project_id, campaign_id, finalization_id)
);

-- M5: Restricted final pair scores and private evidence location. Publish only after terminal decision.
CREATE TABLE vault.final_scores (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    finalization_id uuid NOT NULL,
    experiment_id uuid NOT NULL,
    attempt_id uuid NOT NULL,
    side text NOT NULL CHECK (side IN ('baseline','candidate')),
    metrics jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(metrics) = 'object'),
    constraints jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(constraints) = 'object'),
    passed boolean NOT NULL,
    evidence_sha256 ar.sha256 NOT NULL,
    private_object_key text NOT NULL,
    private_object_version text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, finalization_id) REFERENCES ar.finalizations (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, experiment_id, attempt_id) REFERENCES ar.experiment_attempts (workspace_id, project_id, campaign_id, experiment_id, id),
    UNIQUE (workspace_id, project_id, campaign_id, finalization_id, side)
);

-- M4: Searchable factual or speculative observation, with lifecycle and provenance.
CREATE TABLE ar.research_findings (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    agent_id uuid,
    hypothesis_id uuid,
    evaluation_id uuid,
    kind text NOT NULL CHECK (kind IN ('observation','hypothesis','verified_result','negative_result')),
    title text NOT NULL,
    body text NOT NULL,
    revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
    status text NOT NULL CHECK (status IN ('active','superseded','retracted')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, agent_id) REFERENCES ar.agents (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, hypothesis_id) REFERENCES ar.hypotheses (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, evaluation_id) REFERENCES ar.evaluations (workspace_id, project_id, campaign_id, id),
    CHECK (kind NOT IN ('verified_result','negative_result') OR evaluation_id IS NOT NULL)
);

-- M4: Precise source-version citations for findings.
CREATE TABLE ar.finding_sources (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    finding_id uuid NOT NULL,
    source_version_id uuid NOT NULL,
    locator text NOT NULL,
    excerpt_sha256 ar.sha256 NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, finding_id) REFERENCES ar.research_findings (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, source_version_id) REFERENCES ar.source_versions (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, campaign_id, finding_id, source_version_id, locator)
);

-- M4: Derived knowledge or candidate index generation, fingerprint, manifest and readiness.
CREATE TABLE ar.search_builds (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    purpose text NOT NULL CHECK (purpose IN ('knowledge','memory','candidate')),
    corpus_version_id uuid,
    build_sha256 ar.sha256 NOT NULL,
    index_name text NOT NULL,
    mapping_version text NOT NULL,
    embedding_model text NOT NULL,
    embedding_dimension integer NOT NULL CHECK (embedding_dimension > 0),
    settings jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(settings) = 'object'),
    status text NOT NULL CHECK (status IN ('pending','building','ready','failed','deleting','deleted')),
    document_count integer NOT NULL CHECK (document_count >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    ready_at timestamptz,
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
    FOREIGN KEY (workspace_id, project_id, corpus_version_id) REFERENCES ar.corpus_versions (workspace_id, project_id, id),
    UNIQUE (index_name),
    UNIQUE (workspace_id, project_id, purpose, build_sha256),
    CHECK (purpose <> 'candidate' OR corpus_version_id IS NOT NULL)
);

-- M4: Exact candidate index generation used by an attempt; build identity is not the trial identity.
CREATE TABLE ar.attempt_search_builds (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    attempt_id uuid NOT NULL,
    search_build_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, campaign_id, attempt_id, search_build_id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, attempt_id) REFERENCES ar.experiment_attempts (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, search_build_id) REFERENCES ar.search_builds (workspace_id, project_id, id)
);

-- M2: Typed links for logs, predictions, resource reports and reproducibility artifacts (non-holdout only).
CREATE TABLE ar.attempt_artifacts (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    attempt_id uuid NOT NULL,
    artifact_id uuid NOT NULL,
    kind text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, campaign_id, attempt_id, artifact_id, kind),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, attempt_id) REFERENCES ar.experiment_attempts (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id)
);

-- M2: Durable queue including ingest/index jobs before a campaign exists.
CREATE TABLE ar.jobs (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    campaign_id uuid,
    task_id uuid,
    attempt_id uuid,
    job_type text NOT NULL,
    operation_key text NOT NULL,
    payload jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(payload) = 'object'),
    status text NOT NULL CHECK (status IN ('queued','running','succeeded','failed','cancelled','reconciling')),
    priority integer NOT NULL DEFAULT 0,
    run_after timestamptz NOT NULL DEFAULT now(),
    lease_owner text,
    lease_until timestamptz,
    fencing_token bigint NOT NULL DEFAULT 0 CHECK (fencing_token >= 0),
    attempt_count integer NOT NULL CHECK (attempt_count >= 0),
    max_attempts integer NOT NULL CHECK (max_attempts > 0),
    last_error_code text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, task_id) REFERENCES ar.tasks (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, attempt_id) REFERENCES ar.experiment_attempts (workspace_id, project_id, campaign_id, id),
    UNIQUE (workspace_id, project_id, operation_key),
    CHECK (campaign_id IS NOT NULL OR (task_id IS NULL AND attempt_id IS NULL)),
    CHECK (status <> 'running' OR (lease_owner IS NOT NULL AND lease_until IS NOT NULL))
);

-- M4: Durable versioned events, not authoritative business state.
CREATE TABLE ar.outbox_events (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    campaign_id uuid,
    event_type text NOT NULL,
    aggregate_id uuid NOT NULL,
    aggregate_version bigint NOT NULL CHECK (aggregate_version >= 0),
    schema_version integer NOT NULL CHECK (schema_version > 0),
    payload jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(payload) = 'object'),
    status text NOT NULL CHECK (status IN ('pending','publishing','published','failed')),
    run_after timestamptz NOT NULL DEFAULT now(),
    lease_owner text,
    lease_until timestamptz,
    fencing_token bigint NOT NULL DEFAULT 0 CHECK (fencing_token >= 0),
    attempt_count integer NOT NULL CHECK (attempt_count >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz,
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, event_type, aggregate_id, aggregate_version)
);

-- M3: Outstanding estimate per external operation; unknown charges remain reserved.
CREATE TABLE ar.budget_reservations (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    operation_key text NOT NULL,
    category text NOT NULL,
    reserved_amount_micros ar.usd_micros NOT NULL DEFAULT 0,
    settled_amount_micros ar.usd_micros NOT NULL DEFAULT 0,
    status text NOT NULL CHECK (status IN ('reserved','settled','released','uncertain')),
    rate_card_version text NOT NULL,
    usage_estimate jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(usage_estimate) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    closed_at timestamptz,
    PRIMARY KEY (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    UNIQUE (workspace_id, project_id, campaign_id, operation_key),
    CHECK (reserved_amount_micros > 0)
);

-- M3: Append-only reserve/settle/release/adjust entries with idempotency; exact USD micros.
CREATE TABLE ar.usage_ledger (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    reservation_id uuid NOT NULL,
    entry_key text NOT NULL,
    entry_type text NOT NULL CHECK (entry_type IN ('reserve','settle','release','adjust')),
    reserved_delta_micros bigint NOT NULL,
    spent_delta_micros bigint NOT NULL,
    provider_usage_id text,
    usage jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(usage) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, reservation_id) REFERENCES ar.budget_reservations (workspace_id, project_id, campaign_id, id),
    UNIQUE (workspace_id, project_id, campaign_id, entry_key),
    CHECK ((entry_type = 'reserve' AND reserved_delta_micros > 0 AND spent_delta_micros = 0) OR (entry_type = 'settle' AND reserved_delta_micros <= 0 AND spent_delta_micros >= 0) OR (entry_type = 'release' AND reserved_delta_micros < 0 AND spent_delta_micros = 0) OR (entry_type = 'adjust' AND reserved_delta_micros = 0 AND spent_delta_micros <> 0))
);

-- M6: Sanitized UI stream; transactional monotonically increasing cursor per campaign.
CREATE TABLE ar.campaign_events (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    sequence bigint NOT NULL CHECK (sequence > 0),
    event_type text NOT NULL,
    schema_version integer NOT NULL CHECK (schema_version > 0),
    payload jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(payload) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, campaign_id, sequence),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id)
);

-- M6: Human approval for exact action digest; single use, expiry and decision.
CREATE TABLE ar.approvals (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    requested_by uuid NOT NULL,
    decided_by uuid,
    action_type text NOT NULL,
    action_sha256 ar.sha256 NOT NULL,
    action_payload jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(action_payload) = 'object'),
    status text NOT NULL CHECK (status IN ('pending','approved','denied','expired','consumed')),
    expires_at timestamptz NOT NULL,
    decided_at timestamptz,
    consumed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (requested_by) REFERENCES ar.users (id),
    FOREIGN KEY (decided_by) REFERENCES ar.users (id)
);

-- M5: Immutable released report revision, final outcome and evidence manifest.
CREATE TABLE ar.reports (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    campaign_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    report_artifact_id uuid NOT NULL,
    manifest_artifact_id uuid NOT NULL,
    finalization_id uuid,
    revision integer NOT NULL CHECK (revision > 0),
    outcome text NOT NULL CHECK (outcome IN ('verified_improvement','no_verified_improvement','inconclusive','cancelled','failed')),
    published_summary jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(published_summary) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, project_id, campaign_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id) REFERENCES ar.campaigns (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, report_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, manifest_artifact_id) REFERENCES ar.artifacts (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, campaign_id, finalization_id) REFERENCES ar.finalizations (workspace_id, project_id, campaign_id, id),
    UNIQUE (workspace_id, project_id, campaign_id, revision),
    CHECK (outcome <> 'verified_improvement' OR finalization_id IS NOT NULL)
);

-- M6: Append-only security/action audit, bounded sanitized metadata, no sensitive payload.
CREATE TABLE ar.audit_events (
    workspace_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    project_id uuid,
    actor_user_id uuid,
    actor_kind text NOT NULL,
    actor_ref text NOT NULL,
    action text NOT NULL,
    target_type text NOT NULL,
    target_id text NOT NULL,
    outcome text NOT NULL,
    request_id text,
    details jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(details) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, id),
    FOREIGN KEY (workspace_id) REFERENCES ar.workspaces (id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES ar.projects (workspace_id, id),
    FOREIGN KEY (actor_user_id) REFERENCES ar.users (id)
);

-- Cyclic pointers and targeted indexes.
ALTER TABLE ar.campaigns ADD CONSTRAINT campaign_baseline_fk
  FOREIGN KEY (workspace_id, project_id, id, baseline_experiment_id)
  REFERENCES ar.experiments (workspace_id, project_id, campaign_id, id);
ALTER TABLE ar.campaigns ADD CONSTRAINT campaign_best_fk
  FOREIGN KEY (workspace_id, project_id, id, best_experiment_id)
  REFERENCES ar.experiments (workspace_id, project_id, campaign_id, id);
CREATE UNIQUE INDEX one_baseline_per_campaign ON ar.experiments (workspace_id, project_id, campaign_id) WHERE kind='baseline';
CREATE INDEX sessions_user_expiry ON ar.sessions(user_id, expires_at);
CREATE INDEX memberships_by_user ON ar.memberships(user_id, workspace_id);
CREATE INDEX campaigns_by_status ON ar.campaigns(workspace_id, project_id, status, created_at DESC);
CREATE INDEX tasks_by_status ON ar.tasks(workspace_id, project_id, campaign_id, status, created_at);
CREATE INDEX experiments_by_status ON ar.experiments(workspace_id, project_id, campaign_id, status, created_at);
CREATE INDEX evaluations_by_experiment ON ar.evaluations(workspace_id, project_id, campaign_id, experiment_id, stage, created_at);
CREATE INDEX findings_by_status ON ar.research_findings(workspace_id, project_id, campaign_id, status, created_at);
CREATE INDEX ready_jobs ON ar.jobs(workspace_id, job_type, priority DESC, run_after, id) WHERE status='queued';
CREATE INDEX expired_leases ON ar.jobs(workspace_id, lease_until) WHERE status IN ('running','reconciling');
CREATE INDEX outbox_ready ON ar.outbox_events(workspace_id, run_after, id) WHERE status IN ('pending','publishing');
CREATE INDEX audit_by_time ON ar.audit_events(workspace_id, created_at DESC);
CREATE INDEX active_reservations ON ar.budget_reservations(workspace_id, project_id, campaign_id, created_at) WHERE status IN ('reserved','uncertain');
-- Append-only protection; deletion/retention via dedicated maintenance migration role/procedure.
CREATE FUNCTION ar.reject_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'immutable record: %', TG_TABLE_NAME; END; $$;

CREATE TRIGGER immutable_record BEFORE UPDATE OR DELETE ON ar.evaluation_protocols FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();

CREATE TRIGGER immutable_record BEFORE UPDATE OR DELETE ON ar.evaluations FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();

CREATE TRIGGER immutable_record BEFORE UPDATE OR DELETE ON ar.metrics FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();

CREATE TRIGGER immutable_record BEFORE UPDATE OR DELETE ON ar.usage_ledger FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();

CREATE TRIGGER immutable_record BEFORE UPDATE OR DELETE ON ar.reports FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();

CREATE TRIGGER immutable_record BEFORE UPDATE OR DELETE ON ar.audit_events FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();

CREATE TRIGGER immutable_record BEFORE UPDATE OR DELETE ON vault.holdout_consumptions FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();

CREATE TRIGGER immutable_record BEFORE UPDATE OR DELETE ON vault.final_scores FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();

CREATE TRIGGER immutable_record BEFORE UPDATE OR DELETE ON vault.split_objects FOR EACH ROW EXECUTE FUNCTION ar.reject_mutation();

-- Reject changes to identity and scientific inputs. Lifecycle fields remain writable.
CREATE FUNCTION ar.protect_columns() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE col text;
BEGIN
  FOREACH col IN ARRAY TG_ARGV LOOP
    IF (to_jsonb(OLD)->col) IS DISTINCT FROM (to_jsonb(NEW)->col) THEN
      RAISE EXCEPTION 'immutable column %.%', TG_TABLE_NAME, col;
    END IF;
  END LOOP;
  RETURN NEW;
END; $$;
CREATE TRIGGER experiment_identity BEFORE UPDATE ON ar.experiments FOR EACH ROW EXECUTE FUNCTION ar.protect_columns('workspace_id','project_id','campaign_id','id','hypothesis_id','parent_experiment_id','kind','configuration','config_schema_version','fingerprint');
CREATE TRIGGER campaign_identity BEFORE UPDATE ON ar.campaigns FOR EACH ROW EXECUTE FUNCTION ar.protect_columns('workspace_id','project_id','id','protocol_id','graph_thread_id','graph_version','objective');
CREATE TRIGGER attempt_identity BEFORE UPDATE ON ar.experiment_attempts FOR EACH ROW EXECUTE FUNCTION ar.protect_columns('workspace_id','project_id','campaign_id','id','experiment_id','attempt_no','purpose','operation_id','seed','provider');
CREATE TRIGGER agent_identity BEFORE UPDATE ON ar.agents FOR EACH ROW EXECUTE FUNCTION ar.protect_columns('workspace_id','project_id','campaign_id','id','parent_agent_id','role','objective','model_id','model_provider','model_profile','prompt_version','policy_version','validated_spec','approved_grants','spec_sha256','delegation_depth');
CREATE TRIGGER finalization_identity BEFORE UPDATE ON ar.finalizations FOR EACH ROW EXECUTE FUNCTION ar.protect_columns('workspace_id','project_id','campaign_id','id','baseline_experiment_id','candidate_experiment_id','holdout_split_id');
CREATE TRIGGER source_identity BEFORE UPDATE ON ar.source_versions FOR EACH ROW EXECUTE FUNCTION ar.protect_columns('workspace_id','project_id','id','source_id','revision','raw_artifact_id','content_sha256','parser_version');
CREATE TRIGGER artifact_identity BEFORE UPDATE ON ar.artifacts FOR EACH ROW EXECUTE FUNCTION ar.protect_columns('workspace_id','project_id','id','bucket','object_key','object_version','sha256','size_bytes');
CREATE TRIGGER corpus_identity BEFORE UPDATE ON ar.corpus_versions FOR EACH ROW EXECUTE FUNCTION ar.protect_columns('workspace_id','project_id','id','manifest_sha256','manifest_artifact_id');
CREATE TRIGGER dataset_identity BEFORE UPDATE ON ar.dataset_versions FOR EACH ROW EXECUTE FUNCTION ar.protect_columns('workspace_id','project_id','id','dataset_id','corpus_version_id','revision','manifest_sha256');
CREATE TRIGGER split_identity BEFORE UPDATE ON ar.benchmark_splits FOR EACH ROW EXECUTE FUNCTION ar.protect_columns('workspace_id','project_id','id','dataset_version_id','split','split_sha256','query_count');
-- Application transaction additionally locks corpus/version rows before freeze; no insertions after freeze.

ALTER TABLE ar.workspaces ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.workspaces FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.workspaces USING (id = ar.workspace_context()) WITH CHECK (id = ar.workspace_context());

ALTER TABLE ar.memberships ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.memberships FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.memberships USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.projects ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.projects FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.projects USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.artifacts ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.artifacts FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.artifacts USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.sources FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.sources USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.source_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.source_versions FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.source_versions USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.corpus_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.corpus_versions FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.corpus_versions USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.corpus_documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.corpus_documents FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.corpus_documents USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.datasets ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.datasets FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.datasets USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.dataset_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.dataset_versions FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.dataset_versions USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.benchmark_splits ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.benchmark_splits FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.benchmark_splits USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE vault.split_objects ENABLE ROW LEVEL SECURITY;
ALTER TABLE vault.split_objects FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON vault.split_objects USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.evaluation_protocols ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.evaluation_protocols FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.evaluation_protocols USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.campaigns ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.campaigns FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.campaigns USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.agents ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.agents FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.agents USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.tasks ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.tasks FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.tasks USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.task_dependencies ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.task_dependencies FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.task_dependencies USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.hypotheses ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.hypotheses FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.hypotheses USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.experiments ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.experiments FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.experiments USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.experiment_attempts ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.experiment_attempts FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.experiment_attempts USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.evaluations ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.evaluations FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.evaluations USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.metrics ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.metrics FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.metrics USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.finalizations ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.finalizations FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.finalizations USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE vault.holdout_consumptions ENABLE ROW LEVEL SECURITY;
ALTER TABLE vault.holdout_consumptions FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON vault.holdout_consumptions USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE vault.final_scores ENABLE ROW LEVEL SECURITY;
ALTER TABLE vault.final_scores FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON vault.final_scores USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.research_findings ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.research_findings FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.research_findings USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.finding_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.finding_sources FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.finding_sources USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.search_builds ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.search_builds FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.search_builds USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.attempt_search_builds ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.attempt_search_builds FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.attempt_search_builds USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.attempt_artifacts ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.attempt_artifacts FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.attempt_artifacts USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.jobs FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.jobs USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.outbox_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.outbox_events FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.outbox_events USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.budget_reservations ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.budget_reservations FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.budget_reservations USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.usage_ledger ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.usage_ledger FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.usage_ledger USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.campaign_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.campaign_events FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.campaign_events USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.approvals ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.approvals FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.approvals USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.reports ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.reports FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.reports USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

ALTER TABLE ar.audit_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE ar.audit_events FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON ar.audit_events USING (workspace_id = ar.workspace_context()) WITH CHECK (workspace_id = ar.workspace_context());

-- Least privilege group roles. No login/passwords created. Provision LOGIN members separately.
-- Migration owner must not be a runtime identity. Avoid BYPASSRLS for runtime accounts.
DO $$ DECLARE r text; BEGIN
  FOREACH r IN ARRAY ARRAY['ar_control','ar_research','ar_execution','ar_evaluator','ar_ingestion','ar_finalizer','ar_identity','ar_benchmark_importer'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=r) THEN EXECUTE format('CREATE ROLE %I NOLOGIN',r); END IF;
  END LOOP;
END; $$;
GRANT USAGE ON SCHEMA ar TO ar_control, ar_research, ar_execution, ar_evaluator, ar_ingestion, ar_finalizer, ar_identity, ar_benchmark_importer;
GRANT USAGE ON SCHEMA vault TO ar_evaluator, ar_finalizer, ar_benchmark_importer;
-- Identity path has no workspace-context on users/sessions; never grant these tables to agents.
GRANT SELECT, INSERT, UPDATE ON ar.users, ar.sessions TO ar_identity;
GRANT SELECT ON ar.memberships, ar.workspaces TO ar_identity;
-- Trusted identity lookup sets app.user_id from the verified session; no user SQL access.
CREATE POLICY identity_membership_lookup ON ar.memberships FOR SELECT TO ar_identity
  USING (user_id = nullif(current_setting('app.user_id', true), '')::uuid);
GRANT SELECT ON ar.workspaces, ar.memberships, ar.projects, ar.sources, ar.source_versions, ar.corpus_versions, ar.corpus_documents, ar.datasets, ar.dataset_versions, ar.benchmark_splits, ar.evaluation_protocols, ar.campaigns, ar.agents, ar.tasks, ar.hypotheses, ar.experiments, ar.experiment_attempts, ar.evaluations, ar.metrics, ar.research_findings, ar.finding_sources, ar.artifacts, ar.attempt_artifacts, ar.jobs, ar.reports, ar.campaign_events, ar.finalizations, ar.approvals, ar.budget_reservations, ar.usage_ledger, ar.outbox_events, ar.search_builds, ar.attempt_search_builds, ar.task_dependencies, ar.audit_events TO ar_control;
-- Trusted control service only: application methods enforce state transitions and field allowlists.
GRANT INSERT, UPDATE ON ar.workspaces, ar.memberships, ar.projects, ar.campaigns, ar.approvals, ar.budget_reservations, ar.jobs, ar.outbox_events TO ar_control;
GRANT INSERT ON ar.evaluation_protocols, ar.usage_ledger, ar.campaign_events, ar.audit_events, ar.experiments, ar.experiment_attempts TO ar_control;
GRANT UPDATE (status, failure_code, updated_at) ON ar.experiments TO ar_control;
GRANT UPDATE (status, provider_run_id, resource_usage, environment, manifest_artifact_id, started_at, finished_at, failure_code) ON ar.experiment_attempts TO ar_control;
GRANT SELECT ON ar.projects, ar.sources, ar.source_versions, ar.corpus_versions, ar.corpus_documents, ar.datasets, ar.dataset_versions, ar.benchmark_splits, ar.evaluation_protocols, ar.campaigns, ar.agents, ar.tasks, ar.task_dependencies, ar.hypotheses, ar.experiments, ar.experiment_attempts, ar.evaluations, ar.metrics, ar.research_findings, ar.finding_sources, ar.search_builds, ar.artifacts TO ar_research;
GRANT INSERT, UPDATE ON ar.agents, ar.tasks, ar.hypotheses, ar.research_findings TO ar_research;
GRANT INSERT ON ar.task_dependencies, ar.finding_sources, ar.experiments, ar.outbox_events TO ar_research;
-- Research requests jobs/budgets through trusted control path, not direct mutation.
GRANT SELECT ON ar.projects, ar.sources, ar.source_versions, ar.corpus_versions, ar.corpus_documents, ar.experiments, ar.experiment_attempts, ar.search_builds, ar.artifacts TO ar_execution;
GRANT INSERT, UPDATE ON ar.search_builds, ar.artifacts TO ar_execution;
GRANT INSERT ON ar.attempt_artifacts, ar.attempt_search_builds TO ar_execution;
GRANT SELECT ON ar.projects, ar.corpus_versions, ar.dataset_versions, ar.benchmark_splits, ar.evaluation_protocols, ar.campaigns, ar.experiments, ar.experiment_attempts, ar.finalizations, ar.artifacts, vault.split_objects, vault.holdout_consumptions, vault.final_scores TO ar_evaluator;
GRANT INSERT ON ar.evaluations, ar.metrics, vault.holdout_consumptions, vault.final_scores TO ar_evaluator;
GRANT SELECT, INSERT, UPDATE ON ar.sources, ar.source_versions, ar.artifacts, ar.corpus_versions, ar.search_builds TO ar_ingestion;
GRANT INSERT ON ar.outbox_events TO ar_ingestion;
GRANT SELECT, INSERT ON ar.corpus_documents, ar.datasets, ar.dataset_versions, ar.benchmark_splits TO ar_ingestion;
GRANT UPDATE ON ar.dataset_versions TO ar_ingestion;
GRANT SELECT ON ar.campaigns, ar.evaluation_protocols, ar.dataset_versions, ar.benchmark_splits, ar.experiments, ar.experiment_attempts, ar.evaluations, ar.metrics, ar.finalizations, vault.holdout_consumptions, vault.final_scores, ar.artifacts TO ar_finalizer;
GRANT INSERT, UPDATE ON ar.finalizations TO ar_finalizer;
GRANT INSERT ON ar.reports, ar.artifacts TO ar_finalizer;
GRANT SELECT ON ar.benchmark_splits TO ar_benchmark_importer;
GRANT INSERT, SELECT ON vault.split_objects TO ar_benchmark_importer;
-- Provision benchmark importer separately, never grant that identity to agents.
-- Checkpointer tables belong in a separate database with its own migration/runtime roles.
-- No runtime direct queue lease update across tenants: control job API/repository mediates claim and fencing.
COMMIT;

```

# Appendix C — OpenSearch example mappings

## `opensearch-candidate-mapping.example.json`

```json
{
  "settings": {
    "index": {
      "knn": true,
      "number_of_shards": 1,
      "number_of_replicas": 0
    }
  },
  "mappings": {
    "dynamic": "strict",
    "properties": {
      "workspace_id": {
        "type": "keyword"
      },
      "project_id": {
        "type": "keyword"
      },
      "content_sha256": {
        "type": "keyword"
      },
      "embedding_model": {
        "type": "keyword"
      },
      "embedding_version": {
        "type": "keyword"
      },
      "chunk_id": {
        "type": "keyword"
      },
      "source_id": {
        "type": "keyword"
      },
      "source_version_id": {
        "type": "keyword"
      },
      "corpus_version_id": {
        "type": "keyword"
      },
      "build_id": {
        "type": "keyword"
      },
      "schema_version": {
        "type": "keyword"
      },
      "title": {
        "type": "text"
      },
      "body": {
        "type": "text"
      },
      "start_offset": {
        "type": "integer"
      },
      "end_offset": {
        "type": "integer"
      },
      "created_at": {
        "type": "date"
      },
      "vector": {
        "type": "knn_vector",
        "dimension": 384,
        "method": {
          "name": "hnsw",
          "engine": "lucene",
          "space_type": "cosinesimil",
          "parameters": {
            "m": 16,
            "ef_construction": 100
          }
        }
      }
    }
  }
}
```

## `opensearch-knowledge-mapping.example.json`

```json
{
  "settings": {
    "index": {
      "knn": true,
      "number_of_shards": 1,
      "number_of_replicas": 0
    }
  },
  "mappings": {
    "dynamic": "strict",
    "properties": {
      "workspace_id": {
        "type": "keyword"
      },
      "project_id": {
        "type": "keyword"
      },
      "record_id": {
        "type": "keyword"
      },
      "revision_id": {
        "type": "keyword"
      },
      "content_sha256": {
        "type": "keyword"
      },
      "embedding_model": {
        "type": "keyword"
      },
      "embedding_version": {
        "type": "keyword"
      },
      "chunk_id": {
        "type": "keyword"
      },
      "source_id": {
        "type": "keyword"
      },
      "source_version_id": {
        "type": "keyword"
      },
      "corpus_version_id": {
        "type": "keyword"
      },
      "build_id": {
        "type": "keyword"
      },
      "schema_version": {
        "type": "keyword"
      },
      "kind": {
        "type": "keyword"
      },
      "title": {
        "type": "text"
      },
      "body": {
        "type": "text"
      },
      "start_offset": {
        "type": "integer"
      },
      "end_offset": {
        "type": "integer"
      },
      "created_at": {
        "type": "date"
      },
      "vector": {
        "type": "knn_vector",
        "dimension": 384,
        "method": {
          "name": "hnsw",
          "engine": "lucene",
          "space_type": "cosinesimil",
          "parameters": {
            "m": 16,
            "ef_construction": 100
          }
        }
      }
    }
  }
}
```

## `opensearch-memory-mapping.example.json`

```json
{
  "settings": {
    "index": {
      "knn": true,
      "number_of_shards": 1,
      "number_of_replicas": 0
    }
  },
  "mappings": {
    "dynamic": "strict",
    "properties": {
      "workspace_id": {
        "type": "keyword"
      },
      "project_id": {
        "type": "keyword"
      },
      "record_id": {
        "type": "keyword"
      },
      "revision_id": {
        "type": "keyword"
      },
      "content_sha256": {
        "type": "keyword"
      },
      "embedding_model": {
        "type": "keyword"
      },
      "embedding_version": {
        "type": "keyword"
      },
      "build_id": {
        "type": "keyword"
      },
      "schema_version": {
        "type": "keyword"
      },
      "kind": {
        "type": "keyword"
      },
      "title": {
        "type": "text"
      },
      "body": {
        "type": "text"
      },
      "created_at": {
        "type": "date"
      },
      "vector": {
        "type": "knn_vector",
        "dimension": 384,
        "method": {
          "name": "hnsw",
          "engine": "lucene",
          "space_type": "cosinesimil",
          "parameters": {
            "m": 16,
            "ef_construction": 100
          }
        }
      },
      "campaign_id": {
        "type": "keyword"
      },
      "finding_id": {
        "type": "keyword"
      },
      "evaluation_id": {
        "type": "keyword"
      },
      "status": {
        "type": "keyword"
      },
      "provenance_kind": {
        "type": "keyword"
      },
      "revision": {
        "type": "integer"
      }
    }
  }
}
```

# Appendix D — Transaction implementation patterns

```sql
-- Reference transaction fragments, not an executable migration.
-- :parameters must be safely bound by the trusted repository layer.
-- Every transaction must set workspace context using validated authorization.
-- Use SELECT set_config('app.workspace_id', :workspace_id, true) after BEGIN.

-- 1. Claim a queued job (control role). Commit before external calls.
BEGIN;
SELECT set_config('app.workspace_id', :workspace_id, true);
WITH next_job AS (
    SELECT workspace_id, project_id, id FROM ar.jobs
    WHERE workspace_id = :workspace_id AND job_type = :job_type
      AND status = 'queued' AND run_after <= now()
      AND attempt_count < max_attempts
    ORDER BY priority DESC, run_after, id
    FOR UPDATE SKIP LOCKED LIMIT 1
)
UPDATE ar.jobs AS j SET status = 'running', lease_owner = :worker_id,
    lease_until = now() + make_interval(secs => :lease_seconds),
    fencing_token = j.fencing_token + 1, attempt_count = j.attempt_count + 1,
    updated_at = now()
FROM next_job AS n
WHERE (j.workspace_id, j.project_id, j.id) = (n.workspace_id, n.project_id, n.id)
RETURNING j.*;
COMMIT;

-- 2. Heartbeat: zero returned rows means lease lost. Never resurrect expired lease.
UPDATE ar.jobs SET lease_until = now() + make_interval(secs => :lease_seconds), updated_at = now()
WHERE workspace_id = :workspace_id AND project_id = :project_id AND id = :job_id
  AND status = 'running' AND lease_owner = :worker_id AND fencing_token = :fence
  AND lease_until > now() RETURNING id;

-- 3. Admission: lock campaign BEFORE reservation, experiment, attempt, job and events.
-- In one transaction, re-check status, operation uniqueness, budget (including final reserve),
-- candidate cap, parallel limit, and eligibility. Insert reservation + reserve ledger,
-- experiment/attempt/job/outbox (or reference existing proposal) before commit.
SELECT * FROM ar.campaigns WHERE workspace_id = :workspace_id AND project_id = :project_id
  AND id = :campaign_id FOR UPDATE;
-- If eligible and operation is new, use guarded update; abort on zero rows.
UPDATE ar.campaigns SET reserved_micros = reserved_micros + :reserve_micros,
  experiments_admitted = experiments_admitted + 1, row_version = row_version + 1,
  updated_at = now()
WHERE workspace_id = :workspace_id AND project_id = :project_id AND id = :campaign_id
  AND status = 'running' AND experiments_admitted < max_experiments
  AND spent_micros + reserved_micros + :reserve_micros + :protected_final_reserve <= budget_limit_micros
RETURNING id;
-- This fragment is for a NEW candidate, not a baseline, retry, or model call.
-- All reservation/ledger/job inserts and deduplication are required before committing.

-- 4. Settlement: lock campaign then reservation. If entry_key already exists,
-- return existing result; never apply delta twice. Confirm provider usage and
-- outstanding reservation. Insert ledger and update both counters atomically.
SELECT * FROM ar.budget_reservations WHERE workspace_id = :workspace_id
  AND project_id = :project_id AND campaign_id = :campaign_id AND id = :reservation_id FOR UPDATE;
-- For a full, single settlement with confirmed amount (not partial/uncertain):
UPDATE ar.campaigns SET reserved_micros = reserved_micros - :released_micros,
  spent_micros = spent_micros + :actual_micros, row_version = row_version + 1,
  updated_at = now()
WHERE workspace_id = :workspace_id AND project_id = :project_id AND id = :campaign_id
  AND reserved_micros >= :released_micros RETURNING id;
-- Do not reject actual overage: stop future admission, preserve actual cost.

-- 5. Finalization: control checks job lease under lock, committed evaluator result,
-- matching attempt/experiment/protocol, artifact hashes and current campaign status.
-- Official scores written only by evaluator. Finish job only after reconciliation.
-- Lock order campaign -> reservation (if applicable) -> attempt/job -> events.

-- 6. Append sanitized SSE event in same transaction as business state change.
WITH allocated AS (
  UPDATE ar.campaigns SET event_sequence = event_sequence + 1
  WHERE workspace_id = :workspace_id AND project_id = :project_id AND id = :campaign_id
  RETURNING workspace_id, project_id, id, event_sequence
)
INSERT INTO ar.campaign_events(workspace_id, project_id, campaign_id, sequence,
  event_type, schema_version, payload)
SELECT workspace_id, project_id, id, event_sequence, :event_type, 1, CAST(:payload AS jsonb)
FROM allocated;
-- Outbox claim and completion follow the same lease/fence pattern as jobs.
-- Reconcile expired operations; do not blindly retry unknown external effects.

```

# Appendix E — Validation plan

# V1 schema validation and implementation gates

## Static checks performed

- 40 distinct tables in DDL and catalog; all have a data dictionary entry.
- All JSON artifacts parse successfully.
- 95 inline catalog foreign keys checked for existing columns, arity and declared target primary/unique keys. Findings: 0.
- These checks do not cover all ALTER TABLE constraints, triggers, role grants, RLS behavior or database syntax. No live PostgreSQL, OpenSearch or MinIO server was available for testing.

## Required tests before adoption

| Test | Expected invariant |
|---|---|
| Apply DDL to clean pinned PostgreSQL container | All statements succeed; inspect catalog and constraints |
| Alembic upgrade and controlled downgrade | Reproducible schema; data-preserving migration plan |
| Role and RLS tests with two workspaces | Cross-tenant read/write and mismatched composite FKs denied; unset context fails closed |
| Identity bootstrap and session revocation | Only authorized membership; no plaintext provider tokens |
| Agent tool authorization | Model output cannot expand permissions or execute SQL |
| Benchmark import and corpus freeze | Manifests and qrels tied to immutable corpus version |
| Evaluation permissions | Candidate/research identities cannot write official scores or read vault |
| Finalization races | One sealed selection; protected holdout cannot be adaptively queried |
| Concurrent budget reservations | No new admission beyond approved balance or candidate/parallel cap |
| Duplicate settlement | One ledger effect; counters reconcile; actual overage preserved |
| Queue lease/heartbeat race | Stale fence rejected; expired jobs reconciled rather than blindly retried |
| Crash after provider call | Recover known operation; unknown charge stays reserved |
| OpenSearch mapping and filtering | Dimension mismatch rejected; tenant/project scope applied before retrieval |
| Outbox replay and reordered events | No stale projection overwrite; partial failures retried |
| Object upload/DB commit crash | Ready refs verified; orphan staging cleaned safely |
| Backup/restore and deletion | Checkpoint, DB and object consistency; indexes rebuilt; access revoked |
| Query plan/load checks | Use realistic data, EXPLAIN ANALYZE, measured p95/heap/disk; tune indexes |

## Release gate

Do not mark schema production-ready until live migration, adversarial authorization, crash-recovery and representative workload tests pass. Record versions, test outputs and any deviations in an ADR. SQL recipes are illustrative parameterized fragments, not executable migrations; application-level guards and transaction composition remain required.
