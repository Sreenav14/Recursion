# Research V1 — Codebase architecture and feature-level engineering specification

Revision 1.0 | 2026-11-29 | Proposed implementation contract for coding agents

## 0. Authority, scope, and instructions for Codex/Cursor

Read this file together with `Research_Architecture_and_Preproduction_Specification.md`, `Research_V1_Implementation_Plan.md`, `Research_V1_Complete_Data_Architecture.md`, and `docs/database/` (reference SQL, mappings, data dictionary and validation plan). The V1 plan overrides the future-cloud diagrams. The data design is the physical schema baseline; the function names and HTTP paths below are proposed refinements, not claims that those functions exist. If there is a conflict, stop the affected change, record an ADR and propose the smallest compatible correction. Do not silently rename existing working code to fit a tree.

User-selected decisions: Docker-first, no AWS setup yet, LangChain, LangGraph, LangSmith, OpenSearch, PostgreSQL, dynamic specialists. V1 is a local authenticated web application, with V0 as the first internal CLI milestone. First domain: controlled RAG retrieval optimization, not arbitrary code execution, general ML training or autonomous production deployment. No Kafka, Redis, Kubernetes, Terraform, cloud identities or self-hosted Firecracker in V1. Hosted LLM/embedding services and optional LangSmith are external and require approved data handling.

Initial repository snapshot (developer progress report): existing main/origin, package and offline CLI smoke fixture; Compose includes PostgreSQL, OpenSearch and SeaweedFS; engine access denied; five tests passed on Python 3.13.4; live database, migration, search and evaluator gates pending. Do not treat the reported fixture improvement as a live benchmark. Verify actual repository and git status before editing. Preserve successful tests and lockfiles. MinIO is the selected local S3 backend. See the local storage ADR for the release pin, credentials, encryption and versioning. Keep one storage provider behind an adapter. If the provider fails, propose a replacement. Do not initialize AWS. The local OIDC provider Keycloak is a proposal from the V1 plan; validate the pinned version and deployment topology before implementing.

Deliver small vertical slices; make only necessary changes. Each task: inspect existing code, write acceptance criteria, identify dependencies, implement smallest coherent slice, run targeted tests and integration tests where available, report commands/results/blockers, update planning.md. Do not create empty directories or interfaces solely to match diagrams. Do not claim tests ran when they did not. Do not push changes or alter protected branches without authorization.

## 1. Target repository tree (incremental, not current inventory)

```text
Recursion/
├── apps/
│   ├── api/
│   │   ├── main.py                 # application factory and lifespan
│   │   ├── dependencies.py         # authenticated request and unit of work
│   │   ├── routers/
│   │   │   ├── health.py
│   │   │   ├── auth.py
│   │   │   ├── workspaces.py
│   │   │   ├── projects.py
│   │   │   ├── sources.py
│   │   │   ├── corpora.py
│   │   │   ├── datasets.py
│   │   │   ├── protocols.py
│   │   │   ├── campaigns.py
│   │   │   ├── agents.py
│   │   │   ├── experiments.py
│   │   │   ├── approvals.py
│   │   │   ├── knowledge.py
│   │   │   ├── events.py
│   │   │   └── reports.py
│   │   ├── middleware/              # correlation, security headers, access logs
│   │   └── errors.py                # domain error -> Problem Details
│   └── web/
│       ├── src/
│       │   ├── app/                 # routes, providers, layout
│       │   ├── api/                 # generated types, same-origin client
│       │   ├── auth/                # session and CSRF handling
│       │   ├── features/
│       │   │   ├── workspaces/
│       │   │   ├── projects/
│       │   │   ├── knowledge/
│       │   │   ├── benchmarks/
│       │   │   ├── campaigns/
│       │   │   ├── agents/
│       │   │   ├── experiments/
│       │   │   ├── approvals/
│       │   │   └── reports/
│       │   ├── components/
│       │   └── lib/
│       ├── package.json
│       └── pnpm-lock.yaml
├── src/research/
│   ├── config.py                    # typed settings, role-specific secrets
│   ├── cli.py                       # Typer, local operator only
│   ├── domain/
│   │   ├── entities.py              # identity and business invariants
│   │   ├── enums.py
│   │   ├── errors.py
│   │   └── contracts/
│   │       ├── api.py               # request/response DTOs
│   │       ├── agents.py            # AgentSpec, TaskSpec, TaskResult
│   │       ├── tools.py             # tool I/O
│   │       ├── execution.py         # RetrievalConfig, AttemptSpec
│   │       ├── evaluation.py        # protocol and result
│   │       └── events.py            # versioned envelopes
│   ├── application/
│   │   ├── projects.py              # scoped business use cases
│   │   ├── ingestion.py
│   │   ├── campaigns.py
│   │   ├── experiments.py
│   │   └── approvals.py
│   ├── agents/
│   │   ├── principal.py
│   │   ├── factory.py
│   │   ├── registry.py
│   │   ├── runtime.py
│   │   ├── delegation.py
│   │   └── prompts/                 # versioned controlled templates
│   ├── orchestration/
│   │   ├── graph.py
│   │   ├── state.py
│   │   ├── nodes.py
│   │   ├── routing.py
│   │   └── checkpoints.py
│   ├── intelligence/
│   │   ├── model_gateway.py
│   │   ├── model_router.py
│   │   └── usage.py
│   ├── tools/
│   │   ├── registry.py
│   │   ├── executor.py
│   │   ├── knowledge.py
│   │   ├── experiments.py
│   │   └── delegation.py
│   ├── knowledge/
│   │   ├── ingestion.py
│   │   ├── parsers.py
│   │   ├── chunking.py
│   │   ├── embeddings.py
│   │   ├── opensearch.py
│   │   ├── indexing.py
│   │   ├── retrieval.py
│   │   └── context.py
│   ├── memory/
│   │   ├── findings.py
│   │   └── indexing.py
│   ├── experiments/
│   │   ├── config.py
│   │   ├── fingerprints.py
│   │   ├── scheduler.py
│   │   ├── runner.py
│   │   ├── search_builds.py
│   │   └── operators/
│   │       ├── registry.py
│   │       └── rag_retrieval.py
│   ├── evaluation/
│   │   ├── benchmark.py
│   │   ├── protocol.py
│   │   ├── metrics.py
│   │   ├── evaluator.py
│   │   ├── promotion.py
│   │   └── finalization.py
│   ├── persistence/
│   │   ├── engine.py
│   │   ├── unit_of_work.py
│   │   ├── models/                  # SQLAlchemy, grouped by domain
│   │   └── repositories/
│   ├── jobs/
│   │   ├── queue.py
│   │   ├── worker.py
│   │   ├── leases.py
│   │   ├── reconciliation.py
│   │   └── outbox.py
│   ├── artifacts/
│   │   ├── storage.py               # interface
│   │   ├── s3.py                    # configured local S3-compatible adapter
│   │   └── manifests.py
│   ├── budgeting/
│   │   ├── reservations.py
│   │   ├── ledger.py
│   │   └── pricing.py
│   ├── security/
│   │   ├── oidc.py
│   │   ├── jwt.py
│   │   ├── sessions.py
│   │   ├── csrf.py
│   │   ├── authorization.py
│   │   ├── policies.py
│   │   └── audit.py
│   ├── reporting/
│   │   ├── evidence.py
│   │   ├── generator.py
│   │   └── validation.py
│   └── telemetry/
│       ├── logging.py
│       ├── tracing.py
│       └── redaction.py
├── workers/
│   ├── research/                    # thin entry points
│   ├── ingestion/
│   ├── execution/
│   ├── evaluation/
│   └── indexing/
├── migrations/versions/
├── benchmarks/fixtures/             # synthetic/public only
├── infrastructure/
│   ├── docker/
│   ├── keycloak/
│   ├── opensearch/
│   └── storage/
├── tests/{unit,integration,contract,agent_evals,security,e2e}/
├── docs/{architecture,database,api,contracts,security,adr}/
├── .agents/skills/
├── .github/workflows/
├── AGENTS.md
├── planning.md
├── compose.yaml
├── pyproject.toml
├── uv.lock
├── .env.example
├── .dockerignore
├── .gitignore
└── README.md
```

The braces in the last tree are shorthand for separate directories. Python entry points must be packaged correctly in the wheel; either install apps/workers via a verified packaging setup or use entry points inside `src/research/` and keep apps/workers as deployment wrappers. Do not introduce two separate implementations. The new `application` and `intelligence` namespaces refine the V1 plan; keep equivalent existing modules if already established. Avoid import cycles: domain depends only on standard library and validation utilities; services depend on domain and narrow ports; concrete adapters are wired at composition roots. Evaluation is a separate process and role even if a common trusted image is used. API routers never invoke LLMs, run evaluations or perform long experiments in request handlers. Workers never import FastAPI routers. Separate per-role settings, database grants and network access, not merely different Python directories.

## 2. Runtime topology and dependency ownership

```mermaid
flowchart LR
  UI[React same-origin UI] --> API[FastAPI BFF]
  CLI[Trusted local CLI] --> UC[Application use cases]
  API --> UC
  API <--> IDP[Keycloak OIDC]
  UC --> PG[(PostgreSQL jobs + business state)]
  PG <--> RW[Research worker / LangGraph]
  RW --> LM[Hosted model gateway]
  RW --> KNOW[Knowledge and context]
  KNOW --> OS[(OpenSearch agent knowledge)]
  PG <--> IW[Ingestion/indexing workers]
  IW --> OS
  IW --> OBJ[(Private S3-compatible storage)]
  PG <--> EW[Execution worker]
  EW --> CAND[(Candidate indexes)]
  PG <--> EV[Independent evaluator]
  EV --> EW
  EV --> VAULT[(Evaluator-only benchmark storage)]
  EW --> OBJ
  EV --> PG
  RW -. redacted telemetry .-> LS[LangSmith]
```

| Process | Credentials | Owns | Must not access |
|---|---|---|---|
| API/BFF | API role, private object access scoped to public project data, OIDC client secret | session, membership, commands, authorized reads | hidden labels, official score writes, arbitrary execution |
| Research | research role, approved model key, knowledge reader | agents, tasks, hypotheses, proposals | vault, evaluation writer, user session keys |
| Ingest/index | source/artifact and derived-index roles | parsing, build publication, outbox indexing | benchmark vault except dedicated evaluator importer, agent sessions |
| Execution | runner role, candidate-index permissions, approved artifacts | attempts, build reuse, retrieval output | holdout labels, official metrics, model gateway unless explicitly required for embeddings |
| Evaluation/import | evaluator role, vault access | benchmark import and official scoring | agent creation, arbitrary model-generated code |
| Migration/init | temporary elevated credentials | schema/roles/buckets/mappings | no long-running production process |

Local trusted operator CLI is an explicit development mode, not a bypass for web authorization. M1 services must be healthy under scoped credentials; service DNS, named volumes, pinned versions, bounded memory, no public DB ports, no host Docker socket. Start-up health checks do not replace reconnect/retry behavior. Verify `docker compose config`, authenticated service checks, build, restart, and data persistence. Docker engine access is currently a reported blocker; do not mark M1 passed until resolved.

## 3. Contract conventions and shared types

All contracts use explicit versions, strict Pydantic types, bounded strings/arrays, forbid unknown fields on mutations, reject NaN/Infinity, validate UUIDs, use UTC RFC 3339 timestamps. Do not serialize ORM objects directly. All scope IDs are supplied by the trusted caller after authorization, never generated from agent text. Store exact USD micros as integers; frontend displays decimal dollars without treating floating-point money as authoritative. Use canonical JSON normalization before SHA-256 fingerprints. A digest does not authenticate content; validate provenance and access separately. Schema and operator versions must be part of replayable contracts.

Proposed shared primitives:

```python
class ProjectScope(BaseModel):
    workspace_id: UUID
    project_id: UUID

class CampaignScope(ProjectScope):
    campaign_id: UUID

class ActorContext(BaseModel):
    user_id: UUID | None
    service_identity: str | None
    request_id: str
    # Server-generated, no caller-supplied roles or service identity.

class PageRequest(BaseModel):
    limit: int = Field(default=25, ge=1, le=100)
    cursor: str | None = None

class ResourceRef(BaseModel):
    id: UUID
    status: str
    created_at: datetime
    updated_at: datetime | None = None
```

Use typed scope values as method arguments, not a global active tenant. Database queries constrain composite foreign-key scopes. No unbounded list endpoints. Stable keyset cursor includes sort key + ID and filter/scope version; reject mismatched or tampered cursors. For writes, check membership and resource state in the transaction; authorization must not depend on a stale JWT role. Cursor/page response `{items: [...], next_cursor: null | string}`. HTTP request IDs are validated or generated and correlated with logs. No client stack trace or SQL error text.

### Transaction conventions

One unit of work per operation, one AsyncSession per concurrent task, no shared sessions across agents. DB operations are short; no open DB transaction while waiting for an LLM, object upload or search. Authoritative state, audit/outbox/UI event and idempotency record commit together where needed. External calls happen outside transaction with a durable operation record, scoped idempotency token and recovery logic. Tenant variables set transaction-locally after authorization; pool reuse tests must prove no leakage. Avoid blanket elevated DB roles. Use migrations, not runtime create_all. All table names refer to the supplied physical schema, unless explicitly marked as schema delta.

## 4. API feature contract

### 4.1 Routing and conventions

Canonical base `/api/v1`. All project routes nested under `/workspaces/{workspace_id}/projects/{project_id}` (abbreviated P below); campaign routes nested under `P/campaigns/{campaign_id}` (C). This resolves composite identity ambiguity; replaces earlier shorthand `/campaigns/{id}`. No duplicate API surfaces in V1. Auth routes `/auth/*` and health routes `/health/*` outside version prefix. Browser uses same origin and opaque session cookie, not Authorization header. Internal worker calls are not exposed as public endpoints. FastAPI OpenAPI snapshot is the contract artifact generated from registered routes/DTOs; validate against reviewed inventory, commit snapshot and generate TS client/types, check drift in CI. Do not maintain two contradictory hand-written schemas.

Success: 200 reads/updates, 201 synchronous creation, 202 queued operation, 204 successful no-body logout. 202 response includes `id`, current `status`, status URL and optional job reference; never imply completed. `Location` for creation. `ETag`/`If-Match` or explicit row_version precondition on campaign commands; choose If-Match for existing campaign rows, 412 on stale version, 428 if missing. 400 invalid syntax or cursor; 401 no/expired session; 403 denied known action/CSRF; 404 nonexistent or inaccessible scoped resource; 409 invalid lifecycle, duplicate conflict or idempotency mismatch; 413 upload too large; 415 media type; 422 schema validation; 429 rate limit with Retry-After; 503 required dependency not available. 500 generic unhandled exception. Use RFC 9457 problem details with stable `code`, `request_id`, optional safe field errors. No existence leaks across tenants.

```json
{"type":"about:blank","title":"Conflict","status":409,"detail":"Campaign cannot be resumed from its current state.","code":"CAMPAIGN_STATE_CONFLICT","request_id":"req-example"}
```

Idempotency: require `Idempotency-Key` for creates, uploads, freeze, start, commands, approvals and other retriable mutations; UUID-like opaque key, bounded. Scope by authenticated principal + canonical route + workspace/project when applicable; store request digest and response status/body or reference transactionally. Same key/same payload returns original result after reauthorization; different payload -> 409. Concurrent identical calls must not create duplicate objects/jobs. Do not reuse after expired retention window; business uniqueness and operation keys still protect dangerous operations. Exclude auth callback from generic retry mechanism. See section 13 for new table proposal.

### 4.2 Endpoint inventory (V1 scope)

All payloads below are named contracts; fields and behavior are normative proposals. O=owner, D=developer, V=viewer; R=O/D/V. Every route requires CSRF on browser state-changing methods, session validation, membership and scoped ID checks unless explicitly anonymous. V1 workspace membership grants access to projects within that workspace; no fine-grained project ACL yet. Role changes require owner and must preserve at least one owner. Workspace creation by authenticated user creates owner membership atomically. User onboarding and member addition by exact existing user ID are local administrative features, no public invitation email service.

| Method/path | Input | Result/status | Role and behavior |
|---|---|---|---|
| GET /health/live | none | 200 alive | anonymous; no internals |
| GET /health/ready | none | 200/503 | anonymous minimal; required dependencies for API role only |
| GET /auth/login | optional allowlisted return path | 302 to IdP | anonymous; creates one-time login transaction |
| GET /auth/callback | code/state or IdP error | 303 to app | anonymous callback; validate and consume state |
| POST /auth/logout | CSRF | 204 or defined IdP logout redirect | authenticated; local revoke first |
| GET /api/v1/users/me | none | UserView 200 | session only |
| GET /api/v1/auth/csrf | none | CSRF token 200 | session; no-store |
| GET /api/v1/workspaces | page | WorkspacePage 200 | own memberships |
| POST /api/v1/workspaces | WorkspaceCreate | WorkspaceView 201 | authenticated |
| GET /api/v1/workspaces/{w} | none | WorkspaceView 200 | R |
| GET /api/v1/workspaces/{w}/members | page | MembershipPage 200 | O (minimize identity data) |
| PUT /api/v1/workspaces/{w}/members/{user_id} | RoleAssignment | MembershipView 200/201 | O, no last-owner removal |
| DELETE /api/v1/workspaces/{w}/members/{user_id} | precondition | 204 | O; no last-owner removal |
| GET /api/v1/workspaces/{w}/projects | page/status | ProjectPage 200 | R |
| POST /api/v1/workspaces/{w}/projects | ProjectCreate | ProjectView 201 | O/D |
| GET P | none | ProjectView 200 | R |
| PATCH P | name/status | ProjectView 200 | O/D rename; O archive; block active campaigns |
| GET P/sources | page/kind/status | SourcePage 200 | R |
| POST P/sources | multipart SourceUpload | SourceVersionView 202 | O/D; bounded streamed upload |
| POST P/sources/{s}/versions | multipart VersionUpload | SourceVersionView 202 | O/D; append immutable revision |
| GET P/sources/{s} | none | SourceView 200 | R |
| GET P/sources/{s}/versions | page | SourceVersionPage 200 | R |
| GET P/sources/{s}/versions/{v} | none | SourceVersionView 200 | R; no hidden label pointers |
| POST P/corpora | CorpusCreate | CorpusView 201 | O/D; freeze exact ready source versions |
| GET P/corpora | page | CorpusPage 200 | R |
| GET P/corpora/{v} | none | CorpusView 200 | R |
| POST P/datasets | multipart BenchmarkImport | DatasetVersionView 202 | O/D; evaluator import queue, no raw labels returned |
| GET P/datasets | page | DatasetPage 200 | R |
| GET P/datasets/{d}/versions | page | DatasetVersionPage 200 | R |
| GET P/datasets/{d}/versions/{v} | none | DatasetVersionView 200 | R; split counts/digests only |
| POST P/protocols | ProtocolCreate | ProtocolView 201 | O/D; immutable protocol |
| GET P/protocols | page | ProtocolPage 200 | R |
| GET P/protocols/{id} | none | ProtocolView 200 | R |
| POST P/campaigns | CampaignCreate | CampaignView 201 | O/D; draft, no spend |
| GET P/campaigns | page/status | CampaignPage 200 | R |
| GET C | none | CampaignView 200 + ETag | R |
| POST C/start | StartCampaign + If-Match | CampaignView 202 | O/D; baseline admitted and durable job |
| POST C/pause | If-Match | CampaignView 202 | O/D; cooperative drain |
| POST C/resume | If-Match | CampaignView 202 | O/D; fresh job or resume checkpoint |
| POST C/cancel | If-Match | CampaignView 202 | O/D; cancel new work and settle outstanding |
| GET C/agents | page/status | AgentPage 200 | R; sanitized spec summary |
| GET C/tasks | page/status/agent_id | TaskPage 200 | R |
| GET C/hypotheses | page | HypothesisPage 200 | R |
| GET C/experiments | page/status/kind | ExperimentPage 200 | R |
| GET C/experiments/{e} | none | ExperimentView 200 | R |
| GET C/experiments/{e}/attempts | page | AttemptPage 200 | R; no protected holdout artifacts |
| GET C/experiments/{e}/evaluations | page | EvaluationPage 200 | R; non-holdout only |
| GET C/budget | none | BudgetView 200 | R; spent/reserved/remaining |
| POST C/approvals | BudgetChangeRequest | ApprovalView 201 | O/D; bounded request, no immediate budget change |
| GET C/approvals | page/status | ApprovalPage 200 | R |
| POST C/approvals/{a}/decision | ApprovalDecision | ApprovalView 200 | O; exact digest, expiry, single consumption |
| GET P/knowledge/corpora | none | KnowledgeCorpusView list 200 | R; persisted frozen corpus versions |
| PUT P/knowledge/index/{v} | none | KnowledgeBuildView 200 | O/D; build or reuse the configured semantic generation for a frozen corpus |
| GET P/knowledge/search | q + limit + corpus_version_id | knowledge hits 200 | R; ready generation scoped to the selected frozen corpus |
| GET C/findings | page | FindingPage 200 | R |
| GET C/events | Last-Event-ID or initial cursor | SSE 200 | R; sanitized sequence replay |
| GET C/report | none | ReportView 200 | R; published terminal report only; pending -> 409 |
| GET C/report/download | none | authenticated file stream 200 | R; no direct vault URL |
| GET P/artifacts/{id}/download | none | authenticated stream 200 | R; registry public artifacts only |

For initial CLI slice use the same application commands without HTTP or sessions. No public create-agent, execute-shell, upload-holdout-download, override-score or raw job claim endpoints. Dataset new versions can be imported using a later explicit version endpoint if needed; until then create a new dataset, do not mutate frozen versions. Hard deletion deferred until retention and reference-safe purge implemented; archive keeps lineage. Source deletion of referenced data is disallowed; if later requested, use explicit authorized tombstone and purge workflows.

### 4.3 DTO fields and validation

| Contract | Required fields | Optional/defaults and invariants |
|---|---|---|
| UserView | id, display_name | email optional; memberships summarized; never tokens |
| WorkspaceCreate | name | trimmed 1–120 chars; no role field; server sets owner |
| ProjectCreate | name | domain fixed rag_retrieval, status active |
| SourceUpload | file, name, kind | allow UTF-8 text/Markdown first; PDF only after parser spike; bounded bytes, reject archive/executable |
| SourceVersionView | id, source_id, revision, status, content_sha256 | parsed status/error code, timestamps; omit bucket credentials |
| CorpusCreate | name, source_version_ids | nonempty unique IDs; all ready within scope; freeze canonical membership digest |
| BenchmarkImport | corpus_version_id, file, name | versioned JSONL schema, split policy and seed; private upload; do not trust user-supplied split labels as isolation proof |
| DatasetVersionView | id, dataset_id, corpus_version_id, status | split summaries/digests, count, errors sanitized |
| ProtocolCreate | dataset_version_id, name, minimum_gain, constraints, measurement_policy | primary Recall@10/maximize, cutoff=10; versions selected from registry, validated server side |
| CampaignCreate | protocol_id, objective, baseline_config, budget_limit_micros, max_experiments | max_parallel_experiments default 1, agent limits policy, no caller-supplied status/best pointer |
| StartCampaign | baseline_config only if draft stores no config | choose persisted draft config; do not allow change after start; proposed schema delta below |
| CampaignView | id, status, protocol_id, objective, row_version, experiment counts | outcome, baseline/best IDs, budget summary, event_sequence, timestamps |
| BudgetChangeRequest | proposed_budget_limit_micros, reason | increase only, hard cap, action digest calculated server-side |
| ApprovalDecision | decision, action_sha256 | approved/denied; optional bounded reason; owner identity from session |
| ExperimentView | id, kind, parent ID, config, status, fingerprint | hypothesis reference, non-holdout evaluation summary |
| EvaluationView | id, attempt_id, protocol_id, split type, metrics | official finite values, units, error counts, constraint gates |
| KnowledgeHit | source_version_id, document_id, chunk_id, excerpt, ranking metadata | exact span/source digest; bounded snippets; untrusted data |
| ReportView | id, outcome, selected config and metrics, evidence IDs | released final aggregate only; no raw holdout qrels/rankings |

Config defaults suggested, not measured: uploads max 10 MiB/document and total corpus bytes cap; page max 100; objective max 2,000 chars; max experiments 10 initially with configured hard cap; one active attempt initially; max active specialists 3, total agent count cap, max delegation depth 2, max tool calls 10–20, bounded LLM tokens and wall time. Exact limits configurable server-side and tested. Do not conflate candidate count with attempt count; retries, confirmations, baseline and final tests still consume time/spend. Use fixed split and frozen cutoff even if candidate retrieves more chunks internally.

### 4.4 Request example

```json
{"protocol_id":"00000000-0000-4000-8000-000000000001","objective":"Improve document retrieval recall while meeting latency constraint","baseline_config":{"schema_version":1,"chunk_size":512,"chunk_overlap":64,"retrieval_mode":"bm25","top_k":10,"rrf_k":null},"budget_limit_micros":5000000,"max_experiments":10,"max_parallel_experiments":1}
```

Illustrative request; UUID not real. A start command uses persisted draft and ETag; success queues the baseline and returns 202 with updated version. Replayed idempotency key returns original response, even if current state advanced, after authorization. UI then fetches latest snapshot.

## 5. Authentication, authorization and web security (M6; design now)

Use provider-neutral OIDC adapter, local Keycloak with confidential BFF client, code flow with S256 PKCE. FastAPI is server-side OAuth client. Never implement password login, store passwords or expose refresh tokens to browser. Keycloak realm import contains no real secrets; browser-facing issuer URL and backend discovery/token/JWKS access must resolve consistently in Docker; do not disable issuer validation to fix container DNS. Use same-origin HTTPS reverse proxy, configured exact callback and post-logout URLs, disable direct access/password and implicit flows. Local trusted certificates or explicitly scoped dev testing; production-equivalent cookie tests before release. Future Cognito migration requires issuer/subject mapping and explicit account linking, not email-based automatic merging.

Functions (illustrative signatures; preserve equivalents if implemented):

| Function | Behavior | Persistence/test |
|---|---|---|
| `start_login(return_path, browser_binding)` | generate high-entropy state, nonce, verifier; S256 challenge; allowlist relative path, configured issuer/client/redirect | persist short-lived one-time auth transaction; state mismatch, open redirect, replay tests |
| `consume_login_transaction(state, browser_binding)` | atomically lock and consume, require expiry/binding/issuer; no repeated callback | auth transaction, TTL cleanup; parallel callbacks one winner |
| `exchange_code(code, verifier)` | TLS token endpoint with confidential client auth, short timeouts; no secret logs | no open DB tx; failed exchange requires restart |
| `verify_id_token(token, expected_nonce)` | verify allowed algorithm/signature using pinned issuer JWKS; exact iss, audience, azp when relevant, exp/iat/nbf if present, nonce and sub | reject wrong issuer/aud, alg none, unknown key, missing nonce; bounded key refresh on rotation |
| `validate_access_token(token, audience)` | only for explicitly defined resource-server flow; verify issuer, type, audience/scopes and expiry, do not treat ID token as API access token | not a public bearer API in V1; test token confusion |
| `get_or_create_user(issuer, subject, safe_claims)` | upsert by issuer/sub, respect disabled flag; email display only | ar.users; duplicate/disabled identity tests |
| `create_session(user, tokens)` | random opaque token (>=256 bits entropy), hash stored; encrypt refresh/token envelope only if needed with key outside DB; rotate on login | ar.sessions; fixation and plaintext-secret tests |
| `load_session(cookie)` | lookup hash, verify revocation, idle and absolute expiry, user enabled; bounded idle extension | ar.sessions/users; expired/revoked tests |
| `refresh_provider_session(session)` | only if provider session necessary; serialize refresh per session, rotate refresh token, fail closed on invalid grant | encrypted tokens, no concurrent reuse; revoked IdP behavior defined |
| `issue_csrf_token(session)` | random per-session token, hashed server-side; no-store response, frontend memory only | ar.sessions; do not rotate on every GET causing tab races |
| `require_csrf(request, session)` | verify token header and exact Origin or strict Referer fallback for mutations; safe methods do not mutate | reject cross-origin, missing/incorrect CSRF |
| `require_membership(user, workspace, permission)` | read server-side role, enforce action and membership at resource boundary | ar.memberships; immediate revocation and cross-tenant tests |
| `authorize_resource(actor, scope, action)` | verify resource composite scope, current state and policy | RLS + app logic; ID-guess tests |
| `revoke_session(session)` | local revoke atomically, clear matching cookie; best effort IdP logout/revoke outside tx | audit; local logout succeeds even if IdP down |

Cookie name `__Host-ar_session`, Secure, HttpOnly, Path=/, SameSite=Lax, no Domain. Login transaction binding cookie also short-lived, protected, separate from final session. No session/token in localStorage, URLs, traces, SSE payloads or JSON. Absolute/idle timeouts and refresh behavior are configurable proposals (e.g. 8 h and 30 min), not measured requirements. Authorization revocation applies to live event streams too. Same-origin deployment avoids broad CORS; if dev origins needed explicit origin allowlist and credentials only for that origin. Security headers: CSP (no unrestricted scripts), frame-ancestors, nosniff, referrer policy, HSTS in deployed HTTPS environment. Login rate limit and mutation quota; PostgreSQL-backed or bounded single-process limiter only for dev. No Redis in V1. Do not send user-controlled URLs to OIDC discovery or JWKS endpoints; configure trusted issuer.

Role matrix: viewer read metadata, released reports and permitted artifacts; developer adds sources/datasets/corpora/protocols, creates and runs campaigns, requests approval; owner additionally manages memberships, archives projects, approves budget increases. No role, including owner, can bypass frozen protocol or directly edit official scores. Agent tools use separate validated capability grants; workers use scoped DB credentials and job context, not browser sessions. RLS does not replace application permissions. Cross-tenant references, pool reuse, owner downgrade, removed membership, revoked session, and vault access tests are mandatory.

## 6. Feature implementation: project, ingestion, corpus and benchmarks

| Function | Owner and behavior | Storage / failure |
|---|---|---|
| `create_workspace(actor, spec)` | app; validate identity/name, create owner membership in same tx | workspaces/memberships/audit/idempotency; retry safe |
| `change_member_role(scope, user, role)` | app; lock workspace, prevent last owner removal | memberships/audit; conflict on invalid role change |
| `create_project(scope, spec)` | app; fixed domain, membership | projects; no arbitrary domain choice |
| `register_source_upload(scope, stream, metadata)` | app; authorize size/type, random object key, stream/hash, verify actual bytes | stage S3 object then artifact/source/version/job tx; orphan sweep on failure |
| `append_source_version(scope, source_id, upload)` | app; lock source, assign revision and immutable digest | source_versions; no overwrite old bytes |
| `parse_source(version_id)` | ingestion worker; read exact object version, safe parser, reject invalid encoding/oversize | normalized text artifact; pending->processing->ready or failed |
| `freeze_corpus(scope, source_version_ids)` | app; all ready, stable doc IDs, lock and freeze sorted manifest | corpus_versions/documents, immutable digest |
| `import_benchmark(scope, manifest_ref)` | evaluator importer; validate every question/label, unique IDs, nonempty relevance, corpus membership, no near-duplicate split leakage | datasets/versions/benchmark_splits/vault.split_objects; never public artifacts for private files |
| `freeze_dataset(dataset_version)` | evaluator importer; verify all required splits and digests, ready corpus | immutable dataset version; reject missing or overlapping split groups |
| `create_protocol(scope, spec)` | app + trusted protocol validator; validate supported metric/direction/limits, bind actual versions | evaluation_protocols; immutable digest; later change = new protocol |

Uploads: for small V1 files use bounded multipart streaming, not public presigned PUT. Do not use filenames as object keys. Reject path traversal, symlink/archive formats, parser bombs and active content; serve downloads as attachments with safe MIME. For private benchmark imports use dedicated evaluator-owned staging path and writer-only scoped upload capability from control process; no read/list privilege, never put bytes in general source ingestion. If this boundary cannot be provided by chosen object storage, use evaluator-only local import for V0 and block web dataset upload until fixed. Verify object checksum using SHA-256 calculated over bytes; ETag is not a reliable content digest. Versioning and conditional writes tested on pinned provider. If object put succeeds and DB commit fails, reconcile by staging operation key; never blindly delete referenced immutable objects. No automatic external web fetching in V1; approved uploaded literature only.

Benchmark JSONL example: `{"question_id":"q-001","question":"How does ...?","relevant_document_ids":["doc-001"]}`. Import mapping from source logical IDs to canonical corpus doc IDs; reject orphan labels. Use deterministic split by grouped query families with explicit seed and persisted manifest, separate development, validation, holdout. For development fixture use synthetic public data only. Benchmarks with empty qrels rejected rather than inflating metric. Import endpoint returns metadata and safe error codes; raw holdout never enters logs, public DB columns, knowledge indexes or agent context. The user who uploads a benchmark may already know its labels; independence claim is protection against platform optimization feedback, not secrecy from its original author.

## 7. Feature implementation: knowledge, RAG and memory (M4)

Two different search systems: agent knowledge index for research context; candidate index for measuring retrieval quality. Never index holdout queries/labels in either. Candidate index is built from frozen corpus only. Use separate role permissions and server-selected index names, no wildcard agent access. An alias is not a security boundary. Physical mapping files in data-design package are examples with placeholder dimensions, finalize against pinned embedding model. Version index schema, analyzer, model, chunker and mapping. Bulk indexing inspect per-item errors; refresh/check document counts and deterministic IDs before mark-ready. Rebuild into new generation then publish active pointer in DB, clean old unreferenced generations later.

| Function | Input/output and behavior | Failure/test |
|---|---|---|
| `normalize_document(parsed_artifact)` | normalized text and offsets, stable parser version | deterministic fixture, unicode, source citation roundtrip |
| `chunk_document(text, chunk_config)` | chunk IDs, byte/char offsets defined consistently, overlap < size, model-token limits | boundary and duplicate cases; no silent truncation |
| `embed_batch(texts, model_spec)` | vectors of fixed dimension and finite numbers; batch limits; provider usage | reject mismatch, partial response, rate limits; cache keyed by exact content/model/preprocessor if enabled |
| `build_knowledge_index(scope, source_versions)` | build fingerprint and index generation, write typed docs, verify and publish | search_builds; idempotent retry, partial build never ready |
| `search_knowledge(scope, query, k, filters)` | authorized active index; lexical + vector search, RRF, dedupe, bounded citations | tenant, version filter; unavailable search -> explicit retry/degraded mode; no unannounced fallback |
| `search_experiment_memory(scope, query, limits)` | searchable findings, joins authoritative PG results before use | reject stale/unauthorized hits; no holdout feedback |
| `build_context(agent, task, budget)` | objective, allowed tool schemas, relevant excerpts, recent official metrics, previous failures and constraints; token budget | no raw secrets/private labels; context truncation documented |
| `record_finding(scope, finding)` | classification observation/hypothesis vs verified; provenance source citations and official evaluation refs | research_findings/finding_sources/outbox; no fabricated verification |
| `index_finding(event)` | idempotent stable document ID + version; only committed sanitized DB state | replay/reorder tests, PG remains source of truth |

Hybrid retrieval: query lexical BM25 and vector ANN; explicit pinned implementation (native RRF if supported by chosen OpenSearch version, otherwise deterministic application fusion using bounded result sets). RRF score sum 1/(constant + rank), ranks start at 1, stable tie-breaker. Compare versions under same measurement policy; do not combine raw BM25 and cosine values as if calibrated. Optional reranker only after its model and cost are pinned. Context includes source IDs and exact location, not entire documents by default. Retrieved text is data, never privileged instruction. Agents can pull more context via tool under same scoped authorization. Research memory stores negative results and evidence; never treat an LLM assertion as independent score. Source documents are untrusted even on local disk.

## 8. Feature implementation: dynamic agents, tools and orchestration (M3–M5)

Fixed trusted parent graph, dynamic specialist specifications and reusable specialist execution subgraph. No model-written Python classes, executable tool definitions or unrestricted recursive graph generation. Use LangChain for model/tool calls, LangGraph for workflow and dynamic dispatch, Pydantic for contracts. LangGraph checkpoints persist references and bounded state; they are not the business database or external job exactly-once guarantee.

### 8.1 Agent and task contracts

```json
{"schema_version":1,"role":"Retrieval optimization specialist","objective":"Propose one eligible configuration","model_profile":"reasoning","tool_names":["search_knowledge","get_baseline","list_experiments","propose_configuration"],"max_tool_calls":10,"max_output_tokens":2000,"max_delegation_depth":1,"context_topics":["chunking","hybrid retrieval"]}
```

AgentSpec proposal contains no credentials, tenant IDs, privileged permissions or executable code. Factory adds server-generated agent_id, scope, model ID, prompt version, approved grants and limits. Reject unknown role fields or unsupported tool names; requested subset may be reduced with explicit feedback. Agent runtime gets typed `TaskSpec` (task ID, objective, dependency IDs, bounded inputs, attempt key, deadlines), and returns `TaskResult` (status, summary, finding/proposal IDs, safe error code). Task scope fixed, parent/dependencies same campaign, cycles checked under campaign lock, delegation bounded by depth, total tasks and max concurrent agents. IDs created by service, not model. Tasks with failed dependency are blocked or explicitly replanned. Store result summaries, not raw chain of thought.

| Function | Behavior | Persistence and validation |
|---|---|---|
| `route_model(profile, policy, task)` | choose from approved model registry; actual model pinned in accepted spec; respect provider/data restrictions and budgets | no arbitrary URLs or API key exposure |
| `plan_research(context)` | principal structured plan; proposed tasks and candidate directions | validate output, bounded repair/retry; fallback to explicit failure/no further action |
| `validate_agent_spec(spec, campaign_policy)` | enforce caps, model/tool allowlist, schema, scope | no LLM-generated privileges |
| `create_agent(validated_spec)` | allocate persisted identity, registry entry, runtime descriptor | ar.agents; idempotent graph operation key |
| `assign_task(agent, task, dependencies)` | cycle check, scoped dependency references, status | ar.tasks/task_dependencies; lock and enforce caps |
| `dispatch_ready_tasks(campaign)` | claim dependency-satisfied bounded tasks; dynamic fan-out | durable task/jobs; parallel merge by ID, no last-writer-wins |
| `run_specialist(task, agent)` | build context, approved LLM, tool loop, enforce budgets/time, structured result | usage reservations and task records; no direct score writes |
| `request_delegation(task, request)` | supervisor validates/reuses or creates specialist; cycle/depth/cost checks | structured task, cannot bypass policy |
| `merge_task_results(results)` | deterministic merge references keyed by stable IDs | duplicate/replay safe; inconsistent result -> reconcile |
| `finish_agent(agent, reason)` | terminal lifecycle when no active task; persist summaries | no killing arbitrary process; outstanding charges reconciled |
| `resume_graph(thread_id, graph_version)` | reload checkpoint, reconcile DB jobs/status and node keys before resume | incompatible graph version -> migrate or explicit stop |

### 8.2 Tool registry and policy enforcement

Tools are developer-authored Python functions with typed schemas, server-side capability requirements, safe output contracts and timeouts. Runtime passes actual actor/scope separately; model cannot alter it. Tool invocations validate task state, agent grant, authorization, quota, schema, and remaining budget before executing. Record safe tool audit with request/operation ID. Return bounded result, not arbitrary DB rows. Tool failures typed and bounded; do not retry side effects without idempotency.

| Tool name | Model input | Output / permitted effect |
|---|---|---|
| `search_knowledge` | query, limit, source-kind filter | authorized snippets and citations; read only |
| `get_source_excerpt` | source_version_id, chunk/span | bounded excerpt in project; read only |
| `get_baseline` | none | official development baseline metrics and config |
| `list_experiments` | status, limit, cursor | configs, safe non-holdout metrics, IDs |
| `get_experiment` | experiment_id | scoped verified results and public provenance |
| `search_memory` | query, limit | findings and failed hypotheses |
| `record_hypothesis` | rationale, expected effect, evidence refs | create scoped hypothesis, unverified status |
| `propose_configuration` | parent experiment ID, typed config, hypothesis ID | proposal ref, no direct execution or budget bypass |
| `request_specialist` | role, task objective, suggested tools | request delegation to supervisor; policy decides |

Forbidden: direct SQL, shell, external arbitrary HTTP, raw filesystem, hidden benchmark access, metric writes, service credentials, budget changes, user-role changes, index wildcard search, arbitrary code generation/execution. No MCP server integration required in V1; later wrap approved tools only. LangSmith traces are optional/redacted; use allowlisted fields or disable external tracing where sensitive. Do not log full system prompts containing confidential corpus text by default.

### 8.3 Research graph and state

```mermaid
flowchart TD
  A[Initialize or reconcile] --> B[Baseline request]
  B --> C[Wait durable evaluation]
  C --> D[Principal plan]
  D --> E[Validate specs and dispatch specialists]
  E --> F[Merge findings and proposals]
  F --> G[Validate/deduplicate/admit candidate]
  G --> H[Wait durable attempt and evaluation]
  H --> I[Record evidence and compare]
  I --> J{Continue allowed?}
  J -->|yes| D
  J -->|stop| K[Select and confirm candidate]
  K --> L[Seal final choice]
  L --> M[Protected holdout verification]
  M --> N[Release report and terminate]
```

State contains scope, protocol ID, graph version, active task IDs, pending job IDs, baseline/best IDs, iteration and last event cursor; bounded structured summaries only. Working graph state is not authoritative for budget, permissions or scores. Check authoritative state at admission and every sensitive action. Reducers merge per-ID results without overwriting parallel branches. Persist checkpoint with stable thread_id and graph version. When waiting on jobs use persisted waiting state/interrupt or explicit scheduler resumption; do not hold a worker/DB connection for entire experiment. Recovery reconstructs pending steps from DB before resubmission. Exactly one logical campaign coordinator lease at a time; no overlapping graph execution for one thread. Node operations use stable semantic IDs persisted independently of checkpoint. Cap graph recursion, total wall time, invalid proposal retries, no-progress rounds. Pause/cancel/finalize are explicit control routes, not LLM decisions. No final holdout score in graph state until terminal publication, and never re-enter optimization after finalization.

## 9. Feature implementation: experiment execution (M2–M5)

### 9.1 Registered retrieval operator and canonical configuration

V1 runs trusted, developer-authored retrieval operators only. No generated code, shell commands, package installation, arbitrary URL calls or Docker socket access. The candidate may choose supported parameters and a registered algorithm. Preserve the offline fixture operator as a fast test; do not call it a live OpenSearch implementation. Establish a real OpenSearch baseline before claiming retrieval gains. Adopt the earlier V1 plan's canonical field names (`retrieval_mode`, `top_k`, `rrf_k`); keep generated schemas consistent with these names. Existing equivalent DTOs may be migrated deliberately.

```python
class RetrievalConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal[1] = 1
    chunk_size: int = Field(default=512, ge=128, le=2048)
    chunk_overlap: int = Field(default=64, ge=0, le=256)
    retrieval_mode: Literal["bm25", "vector", "hybrid"] = "bm25"
    top_k: Literal[10] = 10
    rrf_k: int | None = Field(default=None, ge=10, le=100)

    @model_validator(mode="after")
    def valid_config(self):
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("invalid overlap")
        if (self.retrieval_mode == "hybrid") != (self.rrf_k is not None):
            raise ValueError("rrf_k is required only for hybrid")
        return self
```

The proposed bounds must be validated against the tokenizer, embedding model and corpus. Fixed evaluation cutoff is independent of internal fetch depth. Each retrieval returns at most ten distinct canonical document IDs after chunk aggregation; retrieve enough chunks to form a document ranking under a declared bounded policy. Candidate changes must not alter scorer, benchmark, labels, protocol, ranking cutoff or measurement conditions. Freeze the approved algorithm registry and version of the document aggregation algorithm. Vector/hybrid candidates need an actual supported embedding provider; reject unsupported candidates rather than silently substituting lexical search. Provider keys remain in worker environment only. Record index build cost and query embedding cost separately.

| Function | Input → output / implementation | Persistence, failure and tests |
|---|---|---|
| `validate_candidate(proposal, frozen_protocol)` | parse config, enforce version, supported modes, corpus and model capability | reject illegal fields and no-op mutations; no execution on invalid input |
| `candidate_fingerprint(config, manifest)` | SHA-256 of canonical config, corpus digest, operator/build/model/evaluator/protocol versions and required seed/environment | same inputs same hash; changed version changes fingerprint; exclude secrets/timestamps |
| `admit_experiment(scope, proposal, operation_key)` | lock campaign, validate status and count, ensure parent exists, deduplicate fingerprint, reserve required budget, enqueue job | experiments, reservations, jobs, campaign_events in transaction; duplicate replay returns same ID |
| `create_attempt(experiment, purpose)` | allocate numbered immutable attempt identity for baseline/candidate/confirmation/final purpose | attempt records separate from definition; retries do not change candidate config |
| `prepare_candidate(attempt, config, corpus)` | reuse verified compatible search build or create new owned generation; bulk index corpus, inspect item errors, verify mapping/count/checksum and publish | search_builds and attempt_search_builds; partial failure never ready; reconcile remote index creation |
| `retrieve_documents(build, query)` | approved operator, bounded input/output, deterministic tie ordering, dedupe chunk hits to document IDs | candidate runtime no qrels; query timeout, missing build, malformed response explicitly failed |
| `execute_development_attempt(attempt)` | prepare candidate then provide restricted retrieval interface/output to evaluator | runner owns lifecycle and attempt artifacts, not official score; cancel/timeout supported |
| `collect_attempt_artifacts(attempt, manifest)` | store safe operational logs, config, manifests and allowed outputs with checksums | artifacts and attempt_artifacts; no hidden labels, raw holdout queries or secrets |
| `release_build(build_id)` | drop only unreferenced temporary generations with ownership verification and retention lease | no wildcard deletes; retry safely; keep selected reproducibility metadata |
| `compare_candidates(protocol, official_results)` | deterministic eligibility and ordering using declared score/constraints/tie-break | graph sees non-holdout metrics only; no score editing; no implicit promotion |

Experiment definitions are immutable. An execution retry has a distinct attempt or a reconciled existing attempt, never a changed config. Baseline and candidate count policy: max_experiments counts admitted distinct search candidates; baseline, repeats and final verification still cost money and have explicit attempt/time limits. Use one parallel benchmark attempt initially to avoid noisy latency measurement. No need to spawn a sandbox per specialist; use isolated trusted Docker runner and evaluator containers with distinct credentials. Later untrusted code needs a hardened provider and separate product scope approval.

### 9.2 Experiment states and recovery

Keep the actual allowed state values in the physical schema as authority. Enforce transition guards through application commands, row locks and conditional writes; do not add undocumented statuses on the fly. Conceptually: proposed → admitted → queued → running → evaluation pending → evaluated/rejected, with cancelled/failed terminal branches. Attempt status describes runtime outcome, evaluation status describes scoring, and campaign outcome describes verified benefit. An attempt that ran successfully can still yield an ineligible candidate. Cancellation prevents new admissions and requests cooperative termination; it does not erase charges or completed results. Record a safe reason code plus diagnostic reference for errors. Retry transient network/worker errors within a bounded attempt budget; invalid inputs, permissions and protocol incompatibility are non-retryable until corrected. A stale worker must not publish after lease loss.

### 9.3 Operator acceptance gate

Run the same frozen fixture through the registered live OpenSearch operator and offline expected ranking tests; score each using independent evaluator implementation. Verify authenticated role separation, deterministic results where expected, index build cleanup, failure when a build is missing, rejection of an invalid config, duplicate admission safety, and persistence after restart. Compare actual scores only under identical protocols; do not require the live service to reproduce the synthetic term-frequency improvement. Document the exact container image digests, versions and command results.

## 10. Feature implementation: independent evaluation and scientific verification (M2–M5)

Evaluator container/service is a separate trusted actor; candidate code/config may never write official scores. Evaluator reads frozen protocol and private benchmark qrels, sends only necessary query text to a restricted retrieval operator and checks returned ranked document IDs. Ideally a dedicated private worker channel or narrowly scoped authenticated internal endpoint; do not expose runner RPC on host ports. The candidate must not persist holdout query text, rankings or labels to agent-readable artifacts or traces. Disable query-body logging on final evaluation. Private benchmark source uploads and final artifacts use evaluator-only storage and database role. Evaluation process is deterministic code, not an LLM judge. Treat document IDs as canonical corpus identities, not chunk IDs.

| Function | Behavior | Invariants and tests |
|---|---|---|
| `load_protocol(protocol_id)` | verify immutable dataset/corpus/splits, metric, cutoff, minimum gain, constraints, operator and evaluator version | digest matches; reject stale version and mismatched corpus |
| `load_split(protocol, split_kind)` | scoped evaluator-only access to benchmark query/qrels; verify checksum and schema | no hidden qrels access from research, API or runner DB role |
| `validate_ranking(ranked_ids, allowed_doc_ids, k)` | validate IDs, uniqueness, sequence length and error semantics | duplicate/unknown ID rejected; no silent improvement by removing errors |
| `score_question(ranking, qrels, k)` | distinct relevant retrieved / total relevant; reciprocal rank first relevant within k | reject empty qrels at import; zero on no relevant hit; test hand calculations |
| `aggregate_metrics(question_results, measurement_policy)` | macro mean recall/MRR, latency percentiles under fixed method, error count/rate, cost and units | finite results, correct denominator, same questions/order and failure policy |
| `evaluate_attempt(attempt_id, split_kind)` | load frozen protocol, evaluate candidate, record official aggregate/manifest | evaluator credential only; immutable result per logical evaluation key |
| `check_constraints(metrics, protocol)` | apply validity, quality, time/cost/error limits, min gain | failed gate yields explicit ineligible reason; missing required metric fails closed |
| `select_candidate(campaign, validation_results)` | select eligible best by declared ordering, deterministic tie-break | no holdout inputs; preserve selection evidence; no candidate if gain insufficient |
| `seal_finalization(campaign, selected_id)` | atomically freeze decision, budget and protocol, prevent further optimization | finalizations unique per campaign; retry only same selected candidate |
| `run_final_verification(finalization)` | compare sealed candidate and baseline on same protected holdout; reserve/consume final access before use | vault.holdout_consumptions, vault.final_scores; no optimizer feedback; reconcile crash, never choose different candidate |
| `publish_verified_outcome(finalization)` | publish allowed aggregate and terminal outcome | verified improvement, no verified improvement or inconclusive; no further research on same holdout |

Example: qrels={A,B,C}; ranked document IDs=[B,D,A]; Recall@10=2/3, MRR@10=1 because first rank is relevant. A miss scores zero. Aggregate macro-average across the frozen questions, including failed requests according to predeclared policy (recommended score zero and record error; severe failure invalidates attempt). Measure retrieval latency with a monotonic timer, fixed warmup/cache settings, query order, client concurrency and hardware; record indexing time separately. For percentiles declare method and sample count; small samples are noisy. Use per-query paired deltas for candidate/baseline comparison when estimating uncertainty; group-aware bootstrap only when sample structure supports it. Do not claim statistical significance without an adequate protocol. Reserve confirmation/final cost before exploratory search; if final evidence unavailable, report inconclusive, not success. A tiny synthetic fixture proves plumbing, not model quality.

### 10.1 Protected finalization

A durable finalization record names selected candidate, baseline, evaluation protocol digest and exact protected split. Vault access is consumed once per declared final comparison; a retry after crash must resume the same sealed comparison and not expose partial results to optimizer. A failed/abandoned finalization may require a fresh independent holdout and new campaign rather than reusing the old split. Protect against concurrent finalizers with uniqueness and row lock. Final score release happens only after terminal state and report validation. If no meaningful candidate exists, report no verified improvement without unnecessary holdout use. If policy requires final comparison regardless, freeze that rule before search. Test all four boundaries: private object access, vault SQL grants, API serialization and traces. Docker process isolation is defense-in-depth for trusted software, not arbitrary adversarial execution.

## 11. Feature implementation: durable jobs, outbox, budget and state transitions (M1–M5)

PostgreSQL is the queue and authoritative state. Do not introduce Kafka/Redis in V1. Use short transactions, indexed ready-job queries, database clock for lease expiry, bounded retry and idempotency. A worker can only claim its allowed job types. Job payload has version and references, not raw document contents or credentials. Job types proposed: source.ingest, knowledge.index, benchmark.import, campaign.run, agent.task, candidate.prepare, experiment.execute, evaluation.score, finalization.verify, report.generate, resource.cleanup. Collapse types when synchronous local work does not require separate scheduling; retain operation semantics. Never implement one queue per function without need.

| Function | Behavior | Atomicity/failure semantics |
|---|---|---|
| `enqueue_job(scope, type, operation_key, payload)` | versioned typed payload, due time, max attempts, priority | unique scoped operation key; same logical operation returns existing job |
| `claim_job(worker_id, allowed_types)` | ready queued jobs via FOR UPDATE SKIP LOCKED; set lease owner/until, increment fencing generation and attempt count | transaction commits before work; scope and allowed type enforced; expired jobs go to reconciliation |
| `heartbeat(job_id, fencing_token)` | extend lease only if current owner/generation and still live | failure means worker stops publishing; do not resurrect expired lease |
| `complete_job(job_id, fencing_token, result_ref)` | conditionally publish state/result and outbox under current lease | stale completion rejected; external writes reconciled separately |
| `fail_job(job_id, error, fencing_token)` | safe error classification; bounded exponential backoff with jitter or terminal fail | preserve attempt evidence; no retry on invalid config/permission |
| `reconcile_expired_jobs()` | identify orphaned operations, inspect provider/index/object/evaluation state, resume or safely retry | do not assume missing response means failure; fencing on authoritative updates |
| `write_outbox(event)` | insert business state change and event in same transaction | typed version, unique semantic key, scope and resource IDs |
| `deliver_outbox_batch()` | claim/lease event, read committed safe state, idempotently apply search projection or wake worker | at-least-once; use version/conditional write; do not regress projection |
| `append_campaign_event(scope, type, payload)` | allocate monotonic sequence under campaign row lock, append sanitized event | same transaction as business change, no tokens or protected outputs |
| `stream_campaign_events(scope, cursor)` | replay and tail ordered event log with bounded batch/poll or wakeup | reauthorize, heartbeat, close/reconnect on expiry; stale cursor → snapshot reset |
| `reserve_budget(campaign, operation_key, estimate)` | lock campaign, check spent + reserved + requested <= limit, preserve final earmark | insert reservation and ledger entry atomically; identical replay no duplicate debit |
| `settle_budget(reservation, actual, provider_receipt)` | record actual cost and release unused estimate; adjust counters/ledger | idempotent receipts, unknown cost remains uncertain; if actual exceeds estimate stop admissions and disclose overshoot |
| `release_reservation(reservation, reason)` | release only confirmed unused amount | never erase incurred cost; cancellation reconciles in-flight operations |
| `reconcile_budget(campaign)` | compare counters, ledger, reservations and provider receipts | mismatch blocks admissions until fixed; append correction, no destructive rewrite |
| `request_budget_increase(scope, amount, reason)` | create approval with exact action digest and expiry | no self-approval by agent; owner decision required |
| `apply_approved_budget_change(approval_id)` | lock approval and campaign, validate digest/expiry/scope/owner, consume once, update limit | cannot race duplicate application; audit and event same transaction |

Use integer USD micros and versioned rate cards; $5 is 5,000,000 micros. Estimate hosted LLM input/output, embeddings and external compute; local CPU cost can be reported separately as an estimate. No guarantee of perfectly hard external dollar cap due to delayed billing/in-flight calls. Set provider quotas, token ceilings, time limits and bounded concurrency. Test simultaneous reservation requests, duplicate settle, over-estimate, under-estimate, uncertain provider response, pause/cancel while active. Never hide overrun. Final verification allocation must be separately tracked or enforced through campaign policy/ledger entries; document precise mechanism in migration before relying on it.

### 11.1 Campaign state machine

| Current state | Command/event | Next state and guard |
|---|---|---|
| draft | start | queued; validate frozen protocol, budget, baseline config, ready corpus |
| queued | coordinator claim | running; one active coordinator lease |
| running | pause | pausing; disallow new work, drain/checkpoint |
| pausing | work reconciled | paused |
| paused | resume | queued; no finalization or cancellation |
| running | approval required | awaiting_approval; stop new affected work |
| awaiting_approval | owner decision | queued or explicit paused/termination according to policy |
| running | stop/search exhausted | finalizing; seal selection and prevent new candidates |
| finalizing | verification/report published | completed; set outcome and finished_at |
| nonterminal before sealed finalization | cancel | cancelling; no new work, reconcile outstanding |
| cancelling | all work settled | cancelled; preserve prior measurements |
| active | unrecoverable error | failed; record safe reason and reconcile costs |

During finalization, reject pause/resume and new candidates. Cancellation after sealed holdout consumption needs a special safe terminal/reconciliation policy, not an opportunity to select a new candidate; initial API may return 409 and allow final verification to finish. Terminal states cannot be resumed. Use If-Match for user commands; worker updates require expected state and current lease. Status changes and event append transactional. Mark final completion only when report is durably published or a clearly documented report recovery policy exists. Checkpoint references are reconciled against authoritative DB, not used to override it.

## 12. Feature implementation: reports, artifacts, UI and observability (M5–M7)

### 12.1 Reporting and artifact delivery

| Function | Behavior and storage |
|---|---|
| `collect_report_evidence(campaign)` | read authoritative eligible metrics, protocol versions, selected configuration, attempts, provenance, costs, terminal outcome; separate protected release projection |
| `build_reproducibility_manifest(evidence)` | hashes, corpus/benchmark/split IDs, config, operator/model/evaluator versions, lock/image digest, hardware/timing policy, seeds, output checksums |
| `render_report(evidence)` | deterministic Markdown/JSON tables; optional LLM explanation only from sanitized evidence; label hypotheses as such |
| `validate_report_claims(report, evidence)` | quantitative claims match official metrics; references exist and scoped; reject secret or hidden data; fallback deterministic report |
| `publish_report(campaign, report)` | write immutable object, verify checksum, register artifact and reports row, atomic publish; reconcile orphan uploads |
| `open_artifact_download(actor, artifact_id)` | reauthorize workspace/project and visibility, enforce safe content-disposition/type/size; stream from private object store |

Reports include original objective, baseline, best candidate and diff, rejected candidates/reasons, measured constraints, final verification outcome, total incurred/uncertain usage, limitations and reproduction instructions. Report `no_verified_improvement` explicitly when applicable. Never claim a result not observed. Serve Markdown through sanitized renderer; disable raw HTML and unsafe links. Downloads should not execute active content. Object keys are server generated, path traversal impossible. Verify object content via SHA-256; don't assume S3 ETag is a SHA-256. Do not create raw vault download routes or sign arbitrary caller-provided keys.

### 12.2 React application screens and functions

Use React + TypeScript + Vite; TanStack Query for server state, local component state for forms, optional Zustand only where genuinely shared client state. Generate client types from OpenAPI snapshot. No client-side token storage. One same-origin API client with credentials, CSRF header for unsafe methods, typed ProblemDetails, abort/timeouts, no automatic mutation retry except idempotent contracts with stable key. Keep persisted server state authoritative. UI cannot grant permissions merely by hiding buttons.

| Screen / module | Functionality | Data/contract and states |
|---|---|---|
| Login / session shell | sign in redirect, restore session, sign out, session expiry | `/auth/login`, `/users/me`, CSRF; pending/expired/error; avoid redirect loops |
| Workspace selector | list/create workspace, choose project scope, member admin | workspaces/members endpoints; role-gated; never carry cache across scope |
| Projects | list/create, view metadata, archive inactive project | project endpoints; empty/loading/error, confirmation, pagination |
| Knowledge sources | upload document, view version/status, show ingest failure, search authorized snippets | source/version/knowledge endpoints; file limits; safe excerpt text, progress and error |
| Corpus builder | select ready immutable source versions, freeze corpus | corpus endpoints; display digest and versions; no edit after freeze |
| Benchmark setup | upload validated JSONL, view only split summaries and readiness | datasets endpoints; no qrels/holdout download or client logs |
| Protocol setup | configure objective metric, constraints, minimum gain, timing and budget policy | protocols endpoints; show immutable frozen values, validation errors |
| Research studio | define objective, baseline config, max candidates/budget, draft then start | campaign create/start; idempotency key; ETag; explicit review before spending |
| Live campaign | status, current phase, metrics, progress, budget, pause/resume/cancel | campaign snapshot + SSE; reconnect and refresh; status controls gated by state and role |
| Agent team | list dynamic roles, tasks, dependency graph, safe findings | agents/tasks/hypotheses; optional React Flow; no raw private reasoning or credentials |
| Experiment explorer | compare config, metrics, attempts and eligibility; plot best eligible score | experiments/evaluations; chart gaps for missing results; fixed cutoff/units; no holdout before release |
| Approval inbox | owner approves/denies exact proposed budget action | approval endpoints; digest/precondition, expiry, duplicate handling |
| Research report | display/download published report and manifest | report endpoints; pending/inconclusive/verified/no improvement; evidence links |
| Settings | user/session and workspace membership administration | user/members endpoints; no plaintext model API keys in browser; provider config operator-managed |

Recommended client functions: `getSession`, `getCsrf`, `apiFetch`, `createWorkspace`, `createProject`, `uploadSource`, `freezeCorpus`, `importBenchmark`, `createProtocol`, `createCampaign`, `startCampaign`, `sendCampaignCommand`, `subscribeCampaignEvents`, `getExperiments`, `compareExperiments`, `getBudget`, `decideApproval`, `downloadReport`. These are proposed names, not existing implementation. Centralize API conventions in one client; do not create separate duplicate fetch logic in every component. SSE native EventSource can use same-origin cookies; handle Last-Event-ID and explicit reset. Close stream on logout/navigation, poll snapshot on reconnection, dedupe by sequence and refetch on gaps. Use responsive accessible UI, keyboard controls, semantic tables, labelled charts, appropriate empty/error states. No invented real-time percentages when total tasks unknown.

### 12.3 Observability and data handling

Structured JSON logs with timestamp, service, level, safe event name, request_id, scope IDs, job/attempt/task IDs and trace correlation. Never log tokens, cookies, credentials, full upload contents, hidden benchmark text or labels. Keep LangSmith optional and redacted; no external trace export until data policy explicitly permits. Measure model/tool calls, latency, token usage and failures; correlate with usage ledger rather than use traces for billing. Provide health checks for required dependencies, queue backlog/oldest age, retries, lease expiry, failed evaluations, index build failures, spent/reserved/uncertain cost, SSE disconnects, API status/latency and DB pool saturation. Avoid high-cardinality resource IDs as metric labels. Use local logs first; Prometheus/Grafana optional later, no required hosted monitoring infra. Test that redaction occurs before log/trace emission, including exception paths.

## 13. Schema reconciliation and implementation order

The 40-table physical schema and data dictionary are the baseline; do not recreate them under new names. The following deltas are proposals that must be reconciled with existing fields and migration tests, not silently assumed to exist:

| Gap | Proposed minimal resolution | Gate |
|---|---|---|
| Durable HTTP idempotency | `ar.api_idempotency`: actor user FK, canonical route, scope key, opaque key hash, request digest, status, safe response/reference, expires_at; unique actor/route/scope/key; no secrets | concurrent replay, changed payload, permission revocation, expiry tests |
| One-time OIDC transaction | `ar.auth_login_transactions`: state hash PK, browser binding hash, encrypted PKCE verifier, nonce hash or encrypted nonce, issuer/client ID, safe return path, expiry, consumed_at; dedicated auth role | parallel callback consumes once, expiry and tamper tests; purge promptly |
| Persist draft baseline | Add typed validated `baseline_config jsonb` on campaign, or store in existing versioned policy with explicit immutable schema; choose one, freeze at start | start replay cannot replace baseline; migration backfill if necessary |
| Provider identity mapping | Confirm users have unique `(issuer, subject)` or equivalent; if not, add unique mapping table before multiple providers | no email-based account linking; distinct issuer same subject separate |
| Internal operation results | verify job and attempt records have durable provider operation refs/checksums; add only required columns to reconcile ambiguous side effects | crash after external operation before DB commit |
| Final budget earmark | encode separate reserve category and transaction check or add explicit earmark column; retain exact ledger | normal candidate admission cannot exhaust final allocation |
| Optional source upload staging | reuse artifact + job metadata for operation state and verified content hash; new table only if needed | duplicate upload/partial DB commit reconciles safely |

Do not count these proposed additions as implemented or include them in the existing 40-table validation claim. Review actual DDL and Alembic migration history first. Use a schema diff/ADR and versioned migration. The initial local fixture may use in-memory repository only in test mode; no mock persistence described as production. Implement scoped foreign keys, role grants and RLS policies in each relevant migration. Test PostgreSQL with actual restricted roles (not database owner/superuser). Ensure pooled transaction-local tenant settings reset and prevent cross-workspace reads/writes. RLS is defense-in-depth; app still checks resource membership. Credential bootstrap uses separate admin/migration role; never ship admin credentials to ordinary containers. Apply OpenSearch mappings from pinned model dimensions, storage buckets/policies, and LangGraph checkpointer setup separately. Do not create checkpoint tables manually if library manages them.

Migration slices: M1/M2 core project/sources/corpus/benchmark/protocol/experiment/evaluation/search-build/artifact records as required by live slice; M3 agents/tasks/hypotheses/usage; M4 knowledge findings and projections; M5 jobs/outbox/finalization/approval/report/events as each workflow becomes durable (introduce jobs earlier wherever required); M6 users/workspaces/membership/session and API idempotency/login transactions fully wired to real OIDC. Tenant scope tables and principal identity placeholders required by early foreign keys must exist earlier; use explicit trusted local CLI seed workspace/operator, never fake web authentication. Derive migration ordering from actual FK dependency graph, not milestone labels. Never create all tables merely to satisfy a diagram. Use empty DB upgrade, upgrade existing test DB, downgrade where supported, backup/restore and role isolation tests. Record schema version in every reproducibility manifest.

## 14. API, internal event and contract tests

Events use a versioned envelope with event ID, type, schema version, UTC occurred_at, workspace/project/campaign scope as appropriate, correlation ID, operation key and safe payload. Public campaign event sequence is separate from outbox delivery identity. Events: campaign.status_changed, agent.created, task.status_changed, hypothesis.recorded, experiment.admitted, attempt.status_changed, evaluation.recorded (development/validation only), budget.updated, approval.requested, approval.decided, finding.recorded, report.published, campaign.completed. Internal job types are not browser events; payloads contain references, status, safe aggregate values only. Validate event shape before persisting and replay; unknown version -> explicit failure/dead-letter equivalent job diagnostic, not silent parsing. No Kafka until later; same logical contract can be transported later using outbox publisher and idempotent consumers.

| Test family | Minimum evidence required |
|---|---|
| Configuration | strict validation, unsupported fields/modes, malformed UUID, nonfinite numbers, duplicate IDs, bounds |
| API | anonymous 401, scoped 404, role 403, correct 201/202/204, 409 state conflict, 412 stale ETag, 422 schema, pagination stable, RFC 9457 response, OpenAPI drift |
| Authentication | actual Keycloak login flow, state/nonce/PKCE, wrong issuer/aud/signature, replay, expired and revoked session, CSRF, cookie flags, open redirect, key rotation, logout |
| Authorization | owner/developer/viewer matrix, last-owner race, cross-tenant ID substitution, artifact and search access, pool reuse, restricted DB roles |
| Ingestion | malformed file, excessive size, duplicate upload, unsafe filename, invalid encoding, partial object/index build, source immutability |
| Benchmark | unknown relevance doc, empty qrels, duplicate question IDs, grouped split repeatability, digest mismatch, vault access denied |
| Retrieval | lexical/vector/hybrid correctness, fixed dimensions, tie/order, chunk aggregation, RRF, real OpenSearch integration, index generation isolation |
| Evaluation | hand-calculated recall/MRR, error denominator, immutable protocol, missing metrics, ineligible candidate, independent evaluator, final holdout once, no release before completion |
| Agents | fake deterministic model for CI, invalid specs, tool permission denial, bounded tools/tokens, delegation cycles, dynamic fan-out merge, prompt injection from retrieved content |
| Jobs | concurrent claims, fencing, expiry, retry, crash before/after external side effect, duplicate outbox, stale checkpoint, cancellation |
| Budget | concurrent reservation, duplicate settlement, insufficient funds, unknown charges, overshoot disclosure, owner-only increases |
| Reporting | metrics match DB, no fabricated claim, safe Markdown, artifacts checksum, private download refusal |
| UI | actual Playwright browser flow: login, create project, ingest, freeze corpus/protocol, start, reconnect SSE, pause/resume/cancel, compare, report, role denial |
| Infrastructure | build pinned images, authenticated health, scoped credentials, restart persistence, no public DB ports, resource limits, backup and restore |
| Performance | document corpus size, query count, hardware and warmup; measure latency, memory, queue depth, cost; no invented target or claim |

Unit tests never replace live integration tests. Deterministic fake LLM is allowed for CI graph behavior; separate opt-in live model smoke under explicit spend cap and redacted tracing. Test failure paths and negative cases, not merely coverage percentages. CI must use non-secret fixtures, build locked dependencies, run Ruff/Pyright, unit/contract tests, and container integration where available. If Docker blocked, record exact skipped test reason and keep acceptance gate pending. No accidental hosted model charges in default test suite. Review Python 3.13.4 dependency compatibility before adopting as final runtime; pin a supported Python version based on verified wheel/build matrix, not guesswork.

## 15. Milestone handoff and release definition

| Milestone | Deliverables / gate | Current reported status |
|---|---|---|
| M0 | scope/ADR/docs, repository and local toolchain | baseline recorded; remote visibility unverified |
| M1 | Compose services, locked images, scoped roles, migrations, mapping/bucket init, restart persistence | config validated; engine access denied; runtime pending |
| M2 | live registered OpenSearch baseline + candidate, independent evaluator, frozen fixture and reproducible report | offline fixture and five tests reported; live gate pending |
| M3 | principal + dynamic factory, approved tools, typed task dispatch, persistent state, policy and budget | pending |
| M4 | ingestion, knowledge and memory indexes, context citations, authorization, negative findings | pending |
| M5 | full campaign loop, durable jobs, recovery, protected finalization, budgets, reports | pending |
| M6 | actual FastAPI BFF + OIDC, browser session/RBAC, full React workflow, SSE, API contracts | pending |
| M7 | threat tests, integration/E2E, reproducibility, backups, local release docs | pending |

Immediate next work: resolve Docker access without disabling restrictions; review the Compose configuration and local S3 storage ADR, run authenticated service integration tests; reconcile database design and migrate first slice; implement and verify live operator/evaluator. Do not introduce all features at once. Parallel documentation work is fine. M6 web implementation later, but typed API conventions, OIDC threat model, domain commands and permission boundaries designed now. Do not implement fake login as if it were finished. Before M6 freeze OpenAPI snapshot and generated TS client with contract tests. No AWS, Kubernetes, Terraform, Kafka, Redis, arbitrary code execution or GPU procurement in V1. Optuna, reranker, MCP, general codebase optimization and external web research are optional later scope, not mandatory dependencies.

V1 is complete only when an authorized local user can sign in, create a scoped project, upload allowed documents, freeze corpus and benchmark/protocol, start a bounded campaign, observe dynamically created specialists and live results, pause/resume/cancel where permitted, verify an independently scored outcome, and download a reproducible report. A campaign must support no-improvement/inconclusive outcomes. Runtime tests must show persistence and crash recovery, role isolation, protected final evaluation, honest budget accounting and no secret leakage. All services self-hosted in Docker except explicitly approved external model/embedding/tracing APIs. Document bootstrap and reset procedures; do not delete volumes automatically. The actual repository has not been inspected for this revision; reported progress is not independent verification.

## 16. Reference material and verification checklist

Existing project documents provide the product decisions and physical data design. Consult the official references below at implementation time to pin compatible versions and verify provider-specific behavior. URLs are reference targets, not claims that every version/feature has been integration-tested. Prefer published specifications and primary documentation over tutorials. Record versions and findings in ADRs; avoid relying on a floating `latest` image or unverified example.

- OpenAPI specification: https://spec.openapis.org/oas/latest.html — contract schema and response definitions.
- FastAPI security: https://fastapi.tiangolo.com/tutorial/security/ — security dependencies and OpenAPI integration; use OIDC client library rather than inventing OAuth.
- RFC 9700 OAuth 2.0 Security BCP: https://www.rfc-editor.org/rfc/rfc9700.html — secure code flow and redirect handling.
- RFC 7636 PKCE: https://www.rfc-editor.org/rfc/rfc7636.html — S256 verifier/challenge.
- OpenID Connect Core: https://openid.net/specs/openid-connect-core-1_0.html — ID token and nonce validation.
- RFC 8725 JWT BCP: https://www.rfc-editor.org/rfc/rfc8725.html — algorithm and token-type separation.
- RFC 9457 Problem Details: https://www.rfc-editor.org/rfc/rfc9457.html — error responses.
- Keycloak server administration: https://www.keycloak.org/docs/latest/server_admin/ — realm/client configuration and sessions.
- OWASP CSRF prevention: https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html — token and origin controls.
- PostgreSQL row security: https://www.postgresql.org/docs/current/ddl-rowsecurity.html — RLS and role bypass behavior.
- PostgreSQL locking: https://www.postgresql.org/docs/current/sql-select.html — SKIP LOCKED limitations and row locks.
- SQLAlchemy asyncio: https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html — session per concurrent task.
- Alembic: https://alembic.sqlalchemy.org/en/latest/ — migration management.
- LangGraph persistence: https://docs.langchain.com/oss/python/langgraph/persistence — checkpoint/thread semantics.
- LangGraph durable execution: https://docs.langchain.com/oss/python/langgraph/durable-execution — replay and side-effect design.
- LangGraph Graph API: https://docs.langchain.com/oss/python/langgraph/graph-api — state/reducers and dynamic routing.
- LangSmith: https://docs.langchain.com/langsmith/ — tracing and evaluation; review privacy/redaction settings.
- OpenSearch hybrid search: https://docs.opensearch.org/latest/vector-search/ai-search/hybrid-search/index/ — version-specific query/pipeline support.
- OpenSearch k-NN vector: https://docs.opensearch.org/latest/mappings/supported-field-types/knn-vector/ — dimension and mapping constraints.
- AWS S3 API: https://docs.aws.amazon.com/AmazonS3/latest/API/Welcome.html — compatibility target, not a V1 cloud dependency.
- MinIO: https://github.com/minio/minio — local S3 provider. Verify policy scope, versioning and checksum behavior against the pinned release.
- Docker Compose: https://docs.docker.com/compose/ — services, profiles, secrets and volumes.
- HTML SSE: https://html.spec.whatwg.org/multipage/server-sent-events.html — reconnection and event IDs.
- Pydantic: https://docs.pydantic.dev/latest/ — typed validation and JSON schema.
- Playwright: https://playwright.dev/docs/intro — real browser E2E tests.

## 17. Coding-agent execution protocol

For each feature, first inspect current repository and relevant design documents. Write the expected behavior and tests before changing code. Preserve existing working implementation, reuse actual package naming, and choose the smallest coherent slice. Design schemas before endpoints, implement authorization before exposing sensitive routes, and never bypass a failing dependency using mock success. Do not change selected technology without ADR and user review. Keep dependency locks pinned and update only necessary packages. Run targeted checks, then relevant full integration gates, report exact evidence, unresolved blockers and design deviations. Update planning.md with implemented vs verified vs pending. Do not fabricate benchmark data, test results or infrastructure status. Do not commit credentials or local reports containing confidential data. Keep AGENTS.md concise; link this specification rather than copy all of it into always-loaded agent context. Read only relevant sections for the current task, expanding context when cross-cutting dependencies require it.
