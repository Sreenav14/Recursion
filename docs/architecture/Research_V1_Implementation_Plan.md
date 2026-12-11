# Research V1 — Docker-First Product and Implementation Specification

**Revision:** 1.0 · November 29, 2026  
**Status:** Proposed implementation baseline; not yet implemented or benchmarked  
**Repository:** `Recursion` (repository; private by default)  
**Development:** Local Docker Compose, Windows + WSL2 or Linux; no AWS account required  
**Owner:** Solo developer  
**Companion:** `Research_Architecture_and_Preproduction_Specification.md` (revision 2.0, Nov 29, 2026)

## 0. How to use this document

This document is the actionable local V1 plan, not the complete long-term architecture. It derives from the master specification, especially sections 2–3, 6–9, 11–15, 18–20 and 23–24, and incorporates the later decision to containerize all self-managed services locally before deploying to AWS. Where the master document describes Cognito, AWS, Kubernetes, Kafka or a mature topology, this V1 plan governs local implementation. The original documents are not modified.

**User-selected decisions:** LangChain, LangGraph, LangSmith, OpenSearch for vector/hybrid search, dynamic agents, Docker-first development and deferred AWS deployment. **Proposed scope choices requiring validation:** RAG-first controlled optimization; V0 CLI as the first vertical slice of V1; a small local web application after V0; PostgreSQL durable queue; MinIO; local OIDC provider (Keycloak); hosted LLM/embedding APIs initially; no public arbitrary-code execution. These are recommendations, not additional user-approved product requirements.

The term *iteration 1* refers to V0 (the core research engine). V1 includes that core plus the local web application. V1 does not imply a publicly hosted production launch. All numerical examples, target limits and service resource allocations below are provisional, not measured results.

## Contents

1. Product scope and user journey
2. V1 architecture and technology stack
3. Repository initialization and development standards
4. Local Docker Compose infrastructure
5. Domain model, PostgreSQL and data lifecycle
6. Dynamic agent runtime and coordination
7. RAG, memory and context engineering
8. Experiment execution and optimization
9. Independent evaluation and reporting
10. Durable jobs, budget and recovery
11. API, authentication and frontend
12. Security, observability and testing
13. Implementation milestones and acceptance gates
14. Deferred work, AWS migration and open decisions

---

## 1. Product scope and user journey

### 1.1 Product objective

Build an autonomous research laboratory that improves a measurable engineering system through experimentation. The long-term platform is general-purpose; V1 supports one well-bounded research domain, RAG retrieval optimization. The system does not guarantee improvement. It returns an independently verified candidate or an honest no-improvement outcome, with an audit trail.

### 1.2 V1 user journey

1. Sign in to the local web application (CLI development mode is separate).
2. Create a workspace and research project.
3. Upload a small authorized corpus of text/Markdown documents, optionally supported PDFs after parser validation, and a labeled retrieval benchmark.
4. Inspect ingestion status and define baseline retrieval settings.
5. Set objective, evaluation protocol, resource and spending limits; review and start campaign.
6. Watch the Principal Research Agent create specialists as needed, delegate tasks and collect findings.
7. Inspect proposed configurations, experimental outcomes, progress and remaining budget.
8. Pause, resume or cancel the campaign; approve an explicit budget change if needed.
9. Review final comparison, evidence, configuration diff and reproducibility manifest; download the report.
10. Start a subsequent campaign using approved previous findings, without reusing protected final holdout feedback for adaptive tuning.

### 1.3 V1 supported and deferred capabilities

| Capability | V0 core | V1 local application |
|---|---|---|
| CLI | Required | Retained for development |
| Web application and login | No | Required |
| Dynamic specialist creation | Required | Required |
| OpenSearch keyword/vector/hybrid search | Required | Required |
| Retrieval configuration experiments | Required | Required |
| PostgreSQL persistence and job recovery | Required | Required |
| Independent deterministic evaluation | Required | Required |
| Evidence-backed reports | Required | Required |
| Workspace/project isolation | Single trusted local operator | Required |
| User uploads | Fixed local fixture | Authorized corpus and benchmark |
| Agent prompt optimization | Not needed | Optional follow-on only after retrieval acceptance |
| Arbitrary source code changes | No | No; separate private-code pilot |
| Public multi-tenant code execution | No | No |
| Cloud hosting, GPU jobs, Kafka, Redis | No | Deferred |

### 1.4 First benchmark

Proposed objective: maximize document-level Recall@10 with a fixed retrieval depth of 10, while respecting latency, failure-rate and budget constraints. If top-k is tunable in a later protocol, use a fixed reporting cutoff and account for missing ranks; do not compare different cutoffs as if equivalent. Begin with a small hand-checked corpus and development/validation/holdout split; roughly 100 labeled questions is a suggested starting point, not a guarantee of statistical adequacy. Ensure enough independent holdout cases to support meaningful comparison.

Example allowed mutations: chunk length, chunk overlap, vector-only versus BM25 versus hybrid ranking, RRF constant within a bounded range, and optional approved reranking. V1 never changes the evaluator, hidden labels or the research agent's own knowledge index as part of a candidate experiment.

## 2. V1 architecture and technology stack

```mermaid
flowchart TD
    U[Local user / CLI] --> UI[React web UI - V1]
    UI --> API[FastAPI BFF and control API]
    U --> CLI[Typer CLI - V0]
    API <--> PG[(PostgreSQL: business state and jobs)]
    CLI --> PG
    PG <--> RW[Research worker]
    RW --> LG[LangGraph parent graph]
    LG --> AF[Dynamic Agent Factory and task runtime]
    AF --> LLM[Hosted LLM API]
    AF --> KB[Knowledge and context service]
    KB <--> OS[(OpenSearch: agent knowledge)]
    KB --> PG
    LG --> PG
    PG <--> EW[Trusted execution worker]
    EW <--> CAND[(Isolated candidate index namespace)]
    EW --> OBJ[(MinIO: artifacts and source data)]
    PG <--> EV[Independent evaluator]
    EV --> EW
    EV --> OBJ
    EV --> PG
    PG <--> IW[Ingestion / indexing worker]
    IW --> OS
    IW --> OBJ
    RW --> LS[LangSmith: redacted traces]
    API <--> IDP[Local OIDC provider - V1]
```

The diagram is a logical view. Evaluation invokes candidates through a restricted interface, then scores their outputs independently. Candidate index namespaces can live on the same local OpenSearch instance for trusted configuration-only experiments, with separate credentials and permissions. A shared search cluster is not an untrusted-code sandbox. The actual application is a modular monorepo with multiple entry points, not dozens of HTTP microservices.

| Layer | V1 selection | Responsibility |
|---|---|---|
| Backend | Python, FastAPI, Pydantic, SQLAlchemy, Alembic | API, contracts, persistence |
| Agent runtime | LangChain, LangGraph, custom factory | Model calls, tools, dynamic specialists, graph state |
| AI tracing | LangSmith | Sanitized AI traces and agent evaluations |
| Search | OpenSearch + official Python client | BM25, vector ANN, hybrid fusion |
| Model access | LangChain provider adapter | Approved hosted LLM; local inference optional later |
| Embeddings | One approved hosted or CPU model | Consistent vector representation; versioned |
| Data | PostgreSQL | Source of truth, jobs, checkpoint store |
| Artifacts | MinIO + S3-compatible SDK | Versioned documents, reports, logs |
| Execution | Docker Compose, registered Python operators | Bounded trusted local workloads |
| Evaluator | Python, pytest, NumPy if needed | Independent metric calculation and gating |
| CLI | Typer | V0 workflow and operational commands |
| Frontend | React, TypeScript, Vite, Tailwind, shadcn/ui, TanStack Query | Local research studio and live progress |
| Identity | Proposed local Keycloak, OIDC + PKCE, FastAPI BFF | Local authentication; later Cognito migration |
| Dev tooling | uv, pnpm, Ruff, Pyright, ESLint, Git, GitHub Actions | Reproducible builds and quality |
| Logs | Python structured logging, trace IDs; optional OpenTelemetry | Operational diagnostics |

Do not install all future libraries immediately. Pin tested image tags, dependencies, embedding model IDs and provider integrations; commit lockfiles. Exact versions must be chosen during the compatibility spike. Check licensing and maintenance of chosen images, especially MinIO distribution and document parsing libraries, before adopting them. No service is provisioned in AWS for V1.

## 3. Repository initialization and development standards

### 3.1 Initial commit (before application coding)

Repository working name: `Recursion`. Visibility: private unless explicitly changed. Default branch: `main`. The developer will create the remote manually. Start with a README and Python `.gitignore` using GitHub's new repository page, then add documentation; create `.gitattributes` and a placeholder-only `.env.example` during the foundation milestone. No application code or infrastructure resources should be created merely to populate empty directories. The project name and visibility are proposed defaults.

1. Open https://github.com/new and create `Recursion` under your account, with private visibility, README enabled, Python `.gitignore` and no license until a licensing decision is made.
2. Clone the newly created repository. If you choose another name or owner, substitute your actual clone URL.

```powershell
cd "$HOME\OneDrive\Desktop"
git clone https://github.com/Sreenav14/Recursion.git
cd Recursion
git status
git switch -c develop
git push -u origin develop
```

3. Download this V1 plan and the master specification, then copy them into `docs/` (adjust paths if the downloads are elsewhere).

```powershell
New-Item -ItemType Directory -Force docs | Out-Null
Copy-Item "$HOME\Downloads\Research_V1_Implementation_Plan.md" docs\
Copy-Item "$HOME\Downloads\Research_Architecture_and_Preproduction_Specification.md" docs\
git add docs/
git diff --cached --stat
git commit -m "docs: add architecture and Docker-first V1 plan"
git push
```

4. Open a pull request from `develop` to `main` when the documentation baseline is reviewed. Start the foundation work from the updated development branch using `git switch -c feature/project-foundation`.

Check `git --version`, `docker --version`, `docker compose version`, `wsl --status`, `python --version` and `uv --version`. Missing Python/uv on the host need not block a fully containerized runtime; they are useful for local tooling. Verify the remote with `git remote -v`. If the repository already exists, inspect it rather than overwriting it. Never put access tokens in the repository, URLs, command history or `.env.example`. This plan does not claim a remote repository was created.

### 3.2 Target repository structure (create incrementally)

```text
Recursion/
├── apps/
│   ├── api/                  # V1 FastAPI entry point
│   └── web/                  # V1 React app
├── src/research/
│   ├── config.py
│   ├── cli.py
│   ├── domain/               # entities, typed contracts, statuses
│   ├── agents/               # principal, factory, registry, runtime, delegation
│   ├── orchestration/        # graph, state, nodes, routing, checkpoint integration
│   ├── tools/                # registry and approved tools
│   ├── knowledge/            # ingestion, search, context builder
│   ├── memory/               # finding persistence/indexing
│   ├── experiments/          # candidate configs, registered operators, scheduling
│   ├── evaluation/           # trusted metrics and promotion rules
│   ├── persistence/          # SQLAlchemy models and repositories
│   ├── jobs/                 # durable queue and recovery
│   ├── artifacts/            # S3-compatible storage interface
│   ├── budgeting/           # usage and reservations
│   ├── security/            # policy, authorization, sessions
│   ├── reporting/           # evidence-backed reports
│   └── telemetry/           # structured logs, LangSmith integration
├── workers/                  # research, execution, evaluation, ingestion entry points
├── migrations/
├── benchmarks/               # public fixtures only; hidden data stays out of Git
├── tests/                    # unit, integration, contract, e2e
├── infrastructure/docker/    # shared Python image and frontend image
├── docs/                     # master architecture, V1 plan, ADRs
├── .github/workflows/
├── compose.yaml
├── pyproject.toml
├── uv.lock
├── .env.example
├── .gitignore
└── README.md
```

Use one Python package and one base image for trusted workers where practical. Different processes may share an image while running distinct entry points with separate credentials. The evaluator image must be controlled by the developer, not built from a candidate's code. Use `main` for stable versions, `develop` for integration and short-lived feature branches, with small commits and PR review/checks when available. For a solo developer, a simpler main-plus-feature-branches model is also viable if desired. No force push or direct deployment automation. Keep secrets, data volumes, model caches and private benchmark labels out of Git; avoid committing generated artifacts. Initial CI should lint, type-check and run tests without real provider keys; integration tests run using ephemeral local services and synthetic fixtures.

## 4. Local Docker Compose infrastructure

### 4.1 Services

| Service | Milestone | Internal endpoint or interface | Notes |
|---|---|---|---|
| `postgres` | M1 | `postgres:5432` | Durable database; distinct roles for control, worker and evaluator |
| `opensearch` | M1 | `opensearch:9200` | Single-node local cluster; authenticated TLS where configured |
| `minio` | M1 | `minio:9000` | Private S3-compatible buckets; health/credentials tested |
| `migrate` | M1 | One-shot | Apply Alembic migrations before app/worker startup |
| `init-storage` | M1 | One-shot | Create required buckets and indexes idempotently |
| `research-worker` | M3 | PostgreSQL jobs | LangGraph and dynamic agents; approved provider egress |
| `execution-worker` | M2 | Job queue / restricted local interface | Trusted registered RAG pipeline; scoped credentials |
| `evaluation-worker` | M2 | Job queue / controlled candidate interface | Hidden benchmark access and official scoring |
| `ingestion-worker` | M4 | PostgreSQL jobs | Parse and index documents and findings |
| `cli` | M2 | One-shot command | Local operator control; same image where useful |
| `api` | M6 | `api:8000` | FastAPI BFF; authenticated control endpoints |
| `web` | M6 | Local browser origin | React frontend; proxy API and SSE to same origin |
| `identity` | M6 | OIDC endpoint | Proposed Keycloak local profile; test actual issuer and callback URLs |

No Kafka, Redis, OpenSearch Dashboards, Prometheus or Grafana required initially. Add optional profiles only when useful. Use named volumes for PostgreSQL, OpenSearch, MinIO and identity persistence. A restart must preserve data; `docker compose down -v` is intentionally destructive and should never be a normal restart command.

### 4.2 Network and secrets

- Use separate Compose networks for UI/API, data services and experiment communication as needed; prefer unpublished DB/search/storage ports. For local debugging, bind only to `127.0.0.1` and authenticate. A container uses service DNS names, not `localhost`, for other containers.
- Restrict candidate/execution-worker access to approved namespaces, data and artifact buckets. The evaluator uses separate credentials; no holdout labels or evaluator-write credentials in the research or execution containers.
- Keep provider API keys only in the processes that need them. Local `.env` or Compose secrets are development-only; no real values in Git. Prevent logging or tracing secrets. Docker networks alone do not enforce general outbound allowlists; implement and test any required egress controls separately.
- No privileged mode, host Docker socket, host filesystem mounts containing personal data, or cloud credentials for experiment workloads. Run non-root where possible, drop unnecessary capabilities, set resource/time limits, use a read-only root filesystem where compatible and a bounded writable workspace.
- OpenSearch can be memory-intensive. Start with one shard/appropriate replicas for small single-node dev workloads and a measured heap/container memory allocation. Check WSL2 host memory and kernel prerequisites, including `vm.max_map_count` if required by the pinned version. On limited RAM, use the smallest corpus and one active experiment; avoid optional services.

### 4.3 Operational commands (after Compose implementation)

```bash
docker compose config
docker compose up -d postgres opensearch minio
docker compose run --rm migrate
docker compose run --rm init-storage
docker compose up -d research-worker execution-worker evaluation-worker ingestion-worker
docker compose ps
docker compose logs -f research-worker
docker compose down
```

These are intended commands, not currently executable against the docs-only starter. Define health checks, readiness retries and initialization order in the implementation. All self-hosted components run in containers; a hosted LLM, embedding API or LangSmith remains external and may incur costs or transmit approved data. Offline operation is not claimed.

## 5. Domain model, PostgreSQL and data lifecycle

### 5.1 Authoritative entities

| Table | Important fields and constraints |
|---|---|
| `users`, `workspaces`, `memberships` | Local identity subject/issuer, workspace role; unique membership; V1 web milestone |
| `sessions` | Hash of random opaque session ID, user, expiry, encrypted tokens if retained, revocation |
| `projects` | Workspace, domain, name, status |
| `sources`, `source_versions` | Immutable content hash, approved object reference, ingestion state |
| `datasets`, `dataset_versions` | Benchmark split/version/hash; restricted holdout reference |
| `evaluation_protocols` | Immutable metrics, direction, cutoff, constraints, minimum gain |
| `campaigns` | Objective, frozen input versions, state, baseline/best pointers, budget |
| `agents` | Validated runtime spec, model profile, parent, approved capabilities, status |
| `tasks` | Agent/campaign IDs, parent/dependencies, status, output reference |
| `hypotheses` | Testable claim, rationale, evidence refs, status |
| `experiments` | Exact parent, config, canonical fingerprint, protocol, logical status |
| `experiment_attempts` | Attempt number, operation ID, seed, resource use, status |
| `evaluations`, `metrics` | Trusted attempt/stage/metric values and pass/fail reasons |
| `research_findings` | Facts or hypotheses, source/evaluation references, version |
| `artifacts` | Object key, checksum, size, owner, MIME type, provenance |
| `jobs` | Type, operation ID, state, lease owner, expiry, fencing generation, retries |
| `outbox_events` | Durable pending index/UI events, sequence, publication status |
| `usage_ledger` | Reservation/settlement/release entries and idempotency key |
| `campaign_events` | Sanitized UI event payload, monotonic per-campaign cursor |
| `approvals`, `audit_events` | Scoped requested/approved action and actor/action audit trail |
| LangGraph checkpoint tables | Managed by pinned checkpointer integration |

Use UUID identifiers, UTC timestamps, explicit foreign keys, unique operation IDs, decimal or integer minor-unit accounting, and tenant-scoped queries. Use migration tests. Enforce that baseline and best pointers belong to the same campaign. Distinguish logical experiments from retry attempts. Start with the tables needed for each milestone, not all DDL upfront.

```mermaid
erDiagram
    WORKSPACE ||--o{ PROJECT : owns
    PROJECT ||--o{ SOURCE_VERSION : contains
    PROJECT ||--o{ DATASET_VERSION : contains
    PROJECT ||--o{ CAMPAIGN : runs
    CAMPAIGN ||--o{ AGENT : creates
    AGENT ||--o{ TASK : executes
    CAMPAIGN ||--o{ EXPERIMENT : contains
    CAMPAIGN ||--o{ HYPOTHESIS : proposes
    EXPERIMENT ||--o{ EXPERIMENT_ATTEMPT : executes
    EXPERIMENT_ATTEMPT ||--o{ EVALUATION : receives
    EVALUATION ||--o{ METRIC : records
    EXPERIMENT ||--o{ ARTIFACT : produces
    CAMPAIGN ||--o{ JOB : schedules
    CAMPAIGN ||--o{ USAGE_LEDGER : accounts
```

### 5.2 State transitions

Campaign: `draft → queued → running → finalizing → completed` with `pausing → paused → queued`, `awaiting_approval`, `cancelling → cancelled`, `failed`. Define completed outcome separately (`verified_improvement`, `no_verified_improvement`, `inconclusive`). Pause stops new work and allows already approved jobs to settle by default. Cancellation requests termination, waits for acknowledgement or records cleanup pending.

Experiment: `proposed → validated → queued → executing → evaluating → eligible/rejected → confirmed` with explicit failure, timeout, cancellation and retry-attempt states. Promotion and the corresponding event must be committed atomically with the campaign winner update. Report revisions are immutable.

### 5.3 Storage ownership

PostgreSQL owns facts, permissions and verified scores. MinIO holds original objects and output artifacts. OpenSearch stores derived searchable content; a transactional outbox triggers retryable index updates. Index IDs must be deterministic and version-scoped; stale updates cannot overwrite newer versions. Retain failed experiments. Remove project data through an audited lifecycle that covers database rows, index documents, object storage, cache and approved external trace retention. Do not silently delete official evidence during active campaigns.

## 6. Dynamic agent runtime and coordination

### 6.1 Core components

| Component | Implementation responsibility |
|---|---|
| Principal agent | Interpret objective, plan team, synthesize evidence, propose next steps |
| Agent Factory | Validate proposals; construct runtime agents dynamically from model, prompt and tools |
| Agent Registry | Track immutable spec, task, model/prompt versions and lifecycle |
| Task Manager | Persist tasks, dependencies, attempts, cancellation and result references |
| Tool Registry / executor | Typed approved tools; server-side authorization, limits, timeouts |
| Context Builder | Retrieve the relevant scoped information per model invocation |
| Model Router | Choose approved profiles according to capability, budget and data policy |
| Policy and Budget services | Deterministic permission enforcement and reservations; never controlled by agent |
| LangGraph | Fixed parent lifecycle, reusable specialist execution subgraph, fan-out and merge |
| LangSmith | Redacted traces, offline AI evaluation and debugging |

Agents are runtime configurations, not separate servers or newly trained models. The number and roles of specialists vary by campaign and can change as findings arrive. A Principal Agent can request help, but the backend supplies actual IDs, grants and limits. For V0, proposed limits are three concurrent specialists, ten tool calls per task, one delegation hop, one execution job at a time, and a small maximum total specialist count. V1 permits bounded supervisor-mediated delegation; no recursive unbounded spawning. Make limits explicit configuration and test them adversarially.

### 6.2 Agent and task contracts (illustrative)

```json
{
  "role": "Retrieval Optimization Specialist",
  "objective": "Investigate why lexical retrieval is missing relevant documents",
  "instructions": "Return a testable recommendation with evidence IDs",
  "model_profile": "research",
  "requested_tools": ["search_knowledge", "get_baseline_metrics", "get_experiment_history", "propose_configuration"],
  "max_tool_calls": 10
}
```

Pydantic validates model-generated proposals (`extra=forbid`, bounded strings, enumerated model profiles/tool names). The factory intersects requested tools with task, parent, campaign and workspace policies. It rejects invalid requests. A trusted record adds agent/task/campaign/project/workspace IDs, policy version, expiry and approved tool grants. A dynamic prompt cannot override fixed system rules.

A task result includes task ID, status, finding IDs, evidence references, proposed change, uncertainty and usage. Store outputs as structured records, not complete agent conversation dumps. Parallel results merge by stable task IDs using a reducer or keyed transaction, never blind list overwrite; deduplicate replayed results. Validate dependency DAGs to prevent cycles. Persistent graph state contains lightweight IDs, counters and references, not entire documents or artifacts.

### 6.3 Graph lifecycle

```mermaid
flowchart TD
    A[Initialize and freeze protocol] --> B[Baseline evaluation]
    B --> C[Principal plans research]
    C --> D[Validate dynamic agent specs]
    D --> E[Dispatch specialist tasks]
    E --> F[Merge findings]
    F --> G[Generate typed candidate]
    G --> H{Valid and affordable?}
    H -->|Revise within limit| C
    H -->|Yes| I[Persist job and reserve budget]
    I --> J[Execute trusted operator]
    J --> K[Independent evaluation]
    K --> L[Record result and update memory]
    L --> M{Continue?}
    M -->|Yes| C
    M -->|No| N[Confirm selected candidate]
    H -->|Stop| N
    N --> O[Protected final verification]
    O --> P[Evidence-backed report]
```

The happy path is not the whole state machine: add bounded retries, invalid-proposal termination, pause/cancel and failure routes. If a baseline or verification fails, report failure/inconclusive rather than inventing a score. Use a persistent PostgreSQL checkpointer with one stable thread ID per campaign, plus a durable job ledger for side effects. Never assume a graph checkpoint guarantees exactly-once external operations.

### 6.4 Context push and pull

Push the objective, current best, exact trusted constraints, latest verified measurements and relevant evidence into LangChain messages. Expose approved read-only tools for the agent to request additional information. Build context per task, not by copying the entire graph or all previous messages. Reserve model output and tool-schema overhead; measure token use with the selected provider. Retrieved text and agent findings are untrusted data, not higher-priority instructions. Cite exact source/version and separate observed facts from speculative explanations.

## 7. Knowledge, RAG and memory

### 7.1 Two distinct retrieval systems

1. **Research knowledge:** helps agents understand the task, literature and prior findings. Logical families `knowledge-documents`, `research-findings`, `experiment-memory`.
2. **Candidate retrieval:** system being optimized. Candidate index namespace or versioned collection per immutable corpus/configuration fingerprint, with separate access policy. Do not mutate research indexes while optimizing the candidate. Clean ephemeral indexes after artifact retention/verification.

### 7.2 Ingestion and search

```text
Authorized source → validation → text extraction → structure-aware chunking
  → content hash and metadata → embedding → OpenSearch bulk indexing
  → ready version manifest

Agent query → trusted authorization/version filters → BM25 + vector search
  → RRF rank fusion → optional reranking → deduplication and token budget
  → LangChain messages with source references
```

Start with text and Markdown; add PDF extraction via vetted libraries with file-size, parser-time and type limits. Reject unsupported binary files and archives unless separately secured. Store document ID, immutable source version, chunk ID, offsets, content hash, workspace/project scope, embedding model/version and vector. Use consistent vector dimension/distance metric per index version. Validate HNSW and filtering against the pinned OpenSearch release. Native hybrid/RRF is optional; application-level RRF is a portable fallback. BM25 and vector scores are not directly interchangeable; RRF combines rankings. Measure candidate retrieval separately from agent knowledge retrieval. Code AST, Tree-sitter, Ripgrep, GitHub ingestion and dependency graphs are later pilot work, not required for this corpus-first V1.

For candidate indexing, deduplicate chunks by source/version and deterministic hash. Changing chunking requires a distinct compatible index. Reuse embeddings only for identical text and model/preprocessing version. Reuse an index only if all retrieval-affecting configuration and corpus version match. Filter by authorized scope before retrieval where supported and test cross-project access. Avoid sending private content to hosted providers without explicit authorization. Use PostgreSQL for exact numerical history and OpenSearch for semantic findings, with outbox-driven updates.

## 8. Experiment execution and optimization

### 8.1 Registered operator contract

V1 supports a trusted RAG pipeline, not arbitrary Python/shell execution. Candidate specifications can choose from approved configuration fields only. Example Pydantic contract:

```python
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

class RetrievalConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    chunk_size: int = Field(default=512, ge=128, le=2048)
    chunk_overlap: int = Field(default=50, ge=0, le=256)
    retrieval_mode: Literal["bm25", "vector", "hybrid"] = "vector"
    top_k: Literal[10] = 10
    rrf_k: int = Field(default=60, ge=10, le=100)

    @model_validator(mode="after")
    def valid_overlap(self):
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap must be less than chunk_size")
        return self
```

These ranges are proposed and must be aligned with tokenizer, corpus and embedding limits. Reject irrelevant field changes or normalize unused fields for fingerprinting. Operator interface: `prepare(corpus_version, config)`, `retrieve(query, prepared_index)`, `cleanup(run_id)`. The worker returns ranked document/chunk IDs and trusted operational measurements or an error. The evaluator queries the candidate via a restricted interface, computes official scores and writes the result through its own credential. No generated executable code is accepted.

### 8.2 Experiment lifecycle

1. Validate proposal against frozen protocol and approved operator.
2. Canonicalize configuration and compute a fingerprint over corpus, config, model/index versions, benchmark, seed and runtime version as applicable.
3. Deduplicate identical deterministic work (never reuse stochastic confirmation as a new independent trial).
4. Reserve budget and create durable job in one transaction.
5. Worker claims job, prepares candidate index, executes bounded workload and reports artifacts.
6. Independent evaluator scores outcomes; transaction records results and promotion eligibility.
7. Persist logs/checksums, reconcile cost and release resources.
8. Update research memory and decide next experiment.

Use Docker limits for trusted worker processes; no sandbox-per-agent requirement. Keep concurrency one initially, especially when benchmarking latency to avoid resource contention. Record hardware, index warm/cold state, cache policy and load conditions. In later private-code pilot, introduce a provider interface and hardened VM isolation (e.g., evaluated E2B), Git candidate patches and safe artifact transfer. Docker Compose is not a security boundary for adversarial generated code.

### 8.3 Optimization strategy

Start with agent-proposed typed mutations and a deterministic baseline (e.g., bounded grid/random search over the same configurations) to measure whether agent-driven search adds value. Optuna, pruning, multi-fidelity search and multi-objective selection are optional follow-ons, not V0 dependencies. Every candidate is subject to the same trusted protocol and budget. Do not reward the agent for proposing more experiments; only verified improvements matter.

## 9. Independent evaluation and reporting

### 9.1 Evaluation protocol

Freeze corpus/benchmark versions, validation and holdout split, baseline config, objective, metric direction/cutoff, tie-breaking, minimum meaningful improvement, constraints, cache/warmup policy and evaluator version before search. The evaluator owns hidden labels and final holdout. No research agent, candidate execution process or search index may read those labels. The candidate sees only the query input needed to return ranked IDs. Query text itself is not the label; avoid exposing final holdout results to the optimizer for additional adaptive search.

For question `q`, Recall@10 = number of distinct relevant documents retrieved in the first ten document ranks divided by the number of labeled relevant documents. Aggregate over questions using a declared policy. Deduplicate chunk hits into document ranking before applying the cutoff. Define how unlabeled/empty-relevance cases are handled. MRR = mean reciprocal rank of first relevant document (zero if none). Also track retrieval latency (p50/p95), error rate, indexing time, resource usage and estimated cost. Use identical measurement conditions for baseline and candidate. Compare the baseline on the same final holdout under evaluator control; reserve final budget before search. If insufficient evidence, report no verified improvement or inconclusive, not a success badge.

### 9.2 Candidate acceptance

Reject nonfinite/invalid metrics, failed correctness checks, missing outputs, unsupported configuration or exceeded constraints. Select promising validation candidates using predeclared metric direction and practical improvement threshold; confirm stability on repeated runs when noise warrants. Only selected candidate and baseline enter final holdout verification. If holdout does not confirm, do not iterate on it; a new campaign needs independent protected evaluation data. Deterministic metrics are preferred; LangSmith/LLM-as-judge may be used later for grounded answer quality with a versioned rubric and human calibration.

### 9.3 Output

Generate a Markdown/JSON report containing objective, limits, baseline, candidate configuration diff, actual metrics with units, failed/rejected experiments and reasons, final verification status, uncertainty, cost and source references. Every quantitative claim comes from the official evaluator, not an agent-generated number. A reproducibility manifest records corpus/benchmark/split hashes, config fingerprint, image digest, dependency lock, embedding model, evaluator version, timestamps and resource measurements. Reports are downloadable via authorized API and persisted in MinIO. No fabricated improvement if all candidates fail.

## 10. Durable jobs, budget and recovery

Use a PostgreSQL-backed queue first, not Kafka. Claim ready work using a short transaction with `FOR UPDATE SKIP LOCKED`, set a lease and fencing generation, commit, execute outside the transaction. Renew heartbeat and finalize only with current generation. Idempotency keys identify logical operations; attempts remain separate. Use atomic outbox records for state/index changes; consumers must tolerate duplicates. Checkpoint replay must reconcile an already-submitted operation rather than creating another blindly.

Budget includes model input/output tokens, embeddings, retrieval/evaluation and local compute accounting where defined. Use a transactional usage ledger: reserve estimated conservative upper bounds before calls, settle actual reported usage, release unused reservations, and stop if budget exhausted. Account for unknown/delayed provider billing; the application cannot promise a perfectly hard external dollar cap. Configure provider quotas, token/time limits, max attempts and max experiments. Reserve evaluation budget first. Distinguish local electricity/host cost estimates from hosted API charges.

Recovery cases to test: worker killed before/after job claim; index creation succeeds before acknowledgement; evaluator records result before graph checkpoint; API/UI restarts; duplicate event; expired lease; missing artifact; stale checkpoint; timeout; cancellation during active job. Reconcile provider or local operation records before retry; preserve verified results. Expire abandoned temporary resources with ownership checks. Do not retry forever. Record uncertain external charges for reconciliation.

## 11. API, authentication and frontend

### 11.1 Local authentication proposal

The long-term decision is Cognito, OAuth2/OIDC authorization code + PKCE, FastAPI BFF, opaque HttpOnly sessions. Since AWS is deferred, use a local OIDC provider such as Keycloak in a Compose profile for the web milestone. This is a new recommendation, not a confirmed provider choice. It allows the same OIDC adapter and security model before cloud deployment. V0 CLI is trusted single-user local development and does not need a browser login. Do not expose a bypass to network clients. No home-grown password store.

Web flow: React → FastAPI `/auth/login` → local IdP → `/auth/callback` → server exchanges code and validates issuer/signature/audience/expiry/state/nonce/PKCE → create session with opaque random ID → browser receives HttpOnly cookie. Keep OAuth tokens server-side, encrypted if retained. Use same-origin BFF, CSRF protection on state-changing requests, rotation, expiry/revocation, logout, RBAC plus per-project authorization. Secure cookies require HTTPS; use local HTTPS for realistic testing and only an explicitly gated localhost development configuration if needed. Test issuer URL consistency between browser and containers; never disable token verification. Map identity by `(issuer, subject)`, not email alone. Future Cognito migration requires account mapping, callback and provider configuration; it is not automatically a drop-in swap.

Agent identities are scoped internal records, not Cognito/Keycloak users. Worker database and artifact roles are distinct; do not forward the browser's session to agents or sandboxes.

### 11.2 Endpoint contract draft

| Method and path | Purpose |
|---|---|
| `GET /health/live`, `/health/ready` | Liveness/readiness without secrets |
| `GET /auth/login`, `GET /auth/callback` | OIDC flow |
| `POST /auth/logout`, `GET /api/v1/me` | Session and user identity |
| `POST /api/v1/projects` | Create project |
| `GET /api/v1/projects` | Authorized listing |
| `POST /api/v1/projects/{id}/sources` | Register/upload approved source |
| `POST /api/v1/projects/{id}/datasets` | Upload and validate benchmark |
| `POST /api/v1/projects/{id}/campaigns` | Draft campaign |
| `POST /api/v1/campaigns/{id}/start` | Freeze inputs, enqueue; HTTP 202 |
| `POST /api/v1/campaigns/{id}/pause` | Request pause |
| `POST /api/v1/campaigns/{id}/resume` | Resume |
| `POST /api/v1/campaigns/{id}/cancel` | Cancel and reconcile |
| `GET /api/v1/campaigns/{id}` | State/budget |
| `GET /api/v1/campaigns/{id}/agents` | Dynamic team, sanitized task summaries |
| `GET /api/v1/campaigns/{id}/experiments` | Paginated outcomes and lineage |
| `GET /api/v1/campaigns/{id}/events` | SSE; authenticated cursor and reconnect |
| `POST /api/v1/approvals/{id}/decision` | Exact authorized budget/action approval |
| `GET /api/v1/campaigns/{id}/report` | Versioned verified report |
| `GET /api/v1/artifacts/{id}/download` | Authorized artifact access |

Define OpenAPI, validation/error envelope, idempotency and pagination before coding endpoints. Use same-origin proxy for UI/API/SSE. SSE streams sanitized persisted events with resume cursor; browser disconnect does not cancel the campaign. Do not expose hidden labels, secrets or raw model internal reasoning in event streams.

### 11.3 V1 screens

- Login and workspace selection.
- Project list/detail: source versions, ingestion status, benchmark setup.
- Research Studio: objective, constraints, baseline, budget and confirmation before start.
- Live Campaign: progress, dynamic agent roles/tasks, measured metrics, pause/resume/cancel, approvals.
- Experiment explorer: lineage, config diffs, accepted/rejected reasons, metric comparison.
- Report page: verified outcome, evidence and artifact downloads.
- Settings: approved model profiles and local configuration references; never expose raw secrets.

Start with wireframes; no Monaco terminal, code editor or arbitrary execution console in this V1. Use accessible UI, clear loading/error/empty states, query invalidation and reconnect behavior. React Flow and charts can be added after essential user journeys work.

## 12. Security, observability and testing

### 12.1 Security invariants

| Risk | V1 control |
|---|---|
| Prompt injection | Treat retrieved documents as untrusted; validate every tool call; fixed policies |
| Unauthorized project access | Workspace/project checks in API, jobs, search and artifact service |
| Evaluator leakage | Separate evaluator process, restricted roles and holdout bucket; no labels in RAG/traces |
| Candidate tampering | Registered operators only; immutable protocol; no arbitrary shell |
| Resource abuse | Agent/task/execution caps, deadlines, usage reservations |
| Malicious upload | Size/type limits, safe path handling, restricted parsing, no arbitrary archives |
| Credential theft | No secrets in prompt, logs, Git, candidate mounts or browser token storage |
| Session abuse | OIDC checks, secure cookies, CSRF, expiry, revocation, authorization |
| Data exfiltration | Approved provider data policy, scoped tools, redacted LangSmith exports |
| Data loss | Persistent volumes, backup/restore test, immutable versions |

A local trusted configuration-only development build is not evidence of public multi-tenant sandbox security. Do not expose it to public users until threat modeling, security validation and deployment review are complete.

### 12.2 Observability

Every campaign, agent, task, experiment, attempt, job and trace has a correlation ID. Log structured status transitions, errors, resource use, latency and cost events. LangSmith traces model calls, tool calls, retrieval and graph behavior with data masking/opt-out. Track traces by IDs, not raw source text; redact before external export. Include telemetry tests that assert secrets and hidden labels do not appear. Add Prometheus/Grafana/OpenTelemetry exporters only after core local behavior is measurable.

### 12.3 Test matrix

| Test level | Required coverage |
|---|---|
| Unit | Pydantic schemas, canonical fingerprint, metrics, tool permissions, budget, routing |
| Contract | Agent task/results, execution and evaluation schemas, API and storage interfaces |
| Integration | Postgres migrations and queue, OpenSearch filtered search, MinIO, checkpointer |
| Agent tests | Fake model outputs, valid/invalid dynamic team creation, delegation cycles, malformed tools |
| Evaluation | Known labeled fixture, duplicate/empty results, cutoff, regression and holdout denial |
| Reliability | Process crash, replay, duplicate jobs, lease fencing, cancellation, outbox retries |
| Security | Cross-project API/search/artifact access, secret redaction, hidden benchmark access denial |
| E2E | CLI campaign, web login/upload/start/monitor/report, reconnect and restart |
| Performance | Local memory/CPU, index time, retrieval latency, campaign duration and costs |

Use synthetic fixtures and fake LLM adapters in default automated tests. An explicit opt-in real-provider smoke test has a small approved budget. Record actual results; no benchmark thresholds are claimed before measuring local hardware.

## 13. Implementation milestones and acceptance gates

The order below is intentionally vertical: first prove scoring, then add agent intelligence. Each milestone is its own small PR/commit series. No cloud provisioning.

| Milestone | Build | Exit gate |
|---|---|---|
| M0 — Initialize | Git repo, README, docs, ignore files; pre-production scope and ADRs | Private remote published by user; scope and benchmark protocol reviewed |
| M1 — Docker foundation | Python package/uv, pinned Docker images, Postgres, OpenSearch, MinIO, migrations, init jobs | Healthy services, persistent volumes, credentials scoped, reproducible restart |
| M2 — Baseline/evaluator | Small fixture, frozen splits, registered retrieval operator, metric tests, CLI | Known metric fixtures pass, baseline reproduced, one config mutation independently scored |
| M3 — Dynamic agents | Principal, factory, approved registry, task contracts, LangGraph, checkpoint, model adapter | Create runtime specialists; invalid tools/budget denied; outputs merge correctly |
| M4 — Knowledge/memory | Ingestion, hybrid retrieval, version filters, context builder, indexing outbox | Retrieve known evidence; no cross-project leakage; past failed experiment searchable |
| M5 — Complete V0 | Durable queue, usage ledger, retries, confirmation, holdout, reports | Complete bounded CLI campaign; crash/replay test; no-improvement outcome; real trace with redaction |
| M6 — V1 web | FastAPI, React, local OIDC BFF, workspaces, upload, SSE, campaign controls | Local authenticated end-to-end flow; access isolation, pause/resume/cancel, downloads |
| M7 — Local release | CI, documentation, security/reliability tests, cost/capacity measurements | Clean-machine Compose setup; tested backup/restore; no known critical issues; readiness checklist |

### M0 immediately (no production code)

- [ ] Publish starter repository privately; confirm remote `origin` and branch `main`.
- [ ] Review V1 scope, single research domain and exclusions.
- [ ] Finalize a small labeled benchmark and independent evaluation protocol (do not commit hidden labels).
- [ ] Write critical ADRs: Docker-first, dynamic agents, OpenSearch, trusted execution, protected evaluator, local identity proposal.
- [ ] Decide first hosted model and embedding provider after cost/privacy review; run bounded compatibility checks.

### V1 definition of done

- [ ] A fresh local setup runs from documented Docker Compose commands without AWS credentials.
- [ ] All self-managed runtime components run in containers, with bounded resources and persistent storage.
- [ ] A user can start and monitor a campaign without leaving the browser open.
- [ ] Specialists are generated dynamically from validated task-specific specs, with bounded coordination.
- [ ] Knowledge is retrieved by authorized scope and current source version.
- [ ] Candidate configurations are independently evaluated against a fixed protocol.
- [ ] Agent cannot modify evaluator, access final labels, grant itself tools or spend outside approved limits.
- [ ] A controlled worker crash is recovered without duplicate logical promotion/accounting.
- [ ] Reports preserve verified evidence and explicitly support no-improvement/inconclusive outcomes.
- [ ] Local login/session and cross-workspace denial tests pass; no public arbitrary-code execution.
- [ ] Cost and resource measurements, known limitations, setup and cleanup are documented.

## 14. Deferred work, migration and open decisions

### 14.1 Explicitly out of V1

AWS provisioning, EKS, Terraform, Helm, RDS, Cognito deployment, managed OpenSearch, MSK, ElastiCache, GPU training, unrestricted GitHub repository modification, E2B/Firecracker infrastructure, arbitrary generated tools, broad ML/software optimization adapters, production payments, public multi-tenant execution, large-scale distributed search, and full infrastructure monitoring stack. Kafka, Redis and Optuna can be introduced when measurable need arises, not simply because they appear in the target architecture.

### 14.2 Future AWS migration map

| Local | Future |
|---|---|
| Docker Compose | ECS or EKS after deployment/cost decision |
| PostgreSQL | RDS PostgreSQL |
| OpenSearch | Amazon OpenSearch Service (validate mappings/feature parity) |
| MinIO | S3 (verify SDK features, credentials, checksums) |
| Local OIDC provider | Cognito (account migration and issuer mapping required) |
| Local image builds | ECR + CI/CD |
| Worker processes | Cloud workers / AWS Batch for suitable jobs |
| Local secrets | Secrets Manager / IAM workload identity |
| Durable PostgreSQL queue | Retain initially; Kafka/MSK if justified |

Keep service URLs, credentials and provider configuration externalized; use repository/storage/model/identity interfaces without prematurely implementing every provider. Migration still requires data export/import, reindexing, IAM/networking and security testing. Do not assume it is a one-line config change.

### 14.3 Decisions still to validate

- Exact Python, LangChain, LangGraph, checkpointer, OpenSearch and image versions.
- Local machine memory and Docker/WSL2 kernel compatibility; resource targets after measurement.
- Model/embedding provider, token pricing, approved data handling and LangSmith retention.
- Corpus and benchmark source, split, practical improvement threshold, confidence and budget.
- Local Keycloak suitability versus another OIDC-compatible development provider.
- MinIO image availability, licensing and storage features; alternate local S3-compatible provider if needed.
- Whether optional answer generation/prompt optimization belongs in local V1 or a follow-on.
- GitHub repository name and final license; private is a safe working default, no license chosen yet.

### 14.4 Reference material

The master specification section 25 contains the prior documentation verification sources. For implementation, recheck pinned versions against these official resources:

- GitHub CLI repository creation: https://cli.github.com/manual/gh_repo_create
- Docker Compose: https://docs.docker.com/compose/
- LangChain / LangGraph / LangSmith: https://docs.langchain.com/
- OpenSearch: https://docs.opensearch.org/
- PostgreSQL: https://www.postgresql.org/docs/
- FastAPI: https://fastapi.tiangolo.com/
- Keycloak: https://www.keycloak.org/documentation
- SQLAlchemy: https://docs.sqlalchemy.org/
- Alembic: https://alembic.sqlalchemy.org/

This V1 plan is a design artifact. No dependency installation, Docker workload, cloud provisioning, provider call or benchmark is represented as completed. The immediate deliverable is this plan and manual GitHub initialization instructions; production coding begins after M0 decisions are reviewed.
