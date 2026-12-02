# Research — Architecture & Pre-production Specification

**Revision:** 2.0 | **Reviewed:** November 29, 2026 | **Status:** Proposed architecture, documentation-reviewed; not implemented or approved for production  
**Audience:** Solo developer building an independent autonomous research and engineering application  
**Baseline:** the original technical guide (Nov 27, 2026), revised by the subsequent architecture discussions.  
**Selected AI stack:** LangChain, LangGraph, LangSmith, OpenSearch, dynamic specialist agents.  
**Compute strategy:** CPU-first, hosted LLMs, optional on-demand GPU jobs.  

> Build an autonomous engineering laboratory that investigates a measurable problem, creates a task-specific research team, runs bounded experiments, independently verifies outcomes and returns reproducible evidence—not just a chat response or an untested code patch.

## Contents

1. [Review findings and decisions](#1-review-findings-and-decisions)
2. [Product vision and scope](#2-product-vision-and-scope)
3. [Technology stack](#3-technology-stack)
4. [High-level architecture](#4-high-level-architecture)
5. [Frontend and control plane](#5-frontend-and-control-plane)
6. [Identity, sessions and authorization](#6-identity-sessions-and-authorization)
7. [Dynamic agent harness](#7-dynamic-agent-harness)
8. [Agent communication and LangGraph workflows](#8-agent-communication-and-langgraph-workflows)
9. [Knowledge, code RAG and research memory](#9-knowledge-code-rag-and-research-memory)
10. [Optimization engine](#10-optimization-engine)
11. [Sandbox and experiment execution](#11-sandbox-and-experiment-execution)
12. [Independent evaluation](#12-independent-evaluation)
13. [Data architecture and lineage](#13-data-architecture-and-lineage)
14. [Jobs, Kafka and recovery](#14-jobs-kafka-and-recovery)
15. [API and event contracts](#15-api-and-event-contracts)
16. [Reporting and explainability](#16-reporting-and-explainability)
17. [Cost, caching and scaling](#17-cost-caching-and-scaling)
18. [Cloud and deployment](#18-cloud-and-deployment)
19. [Security and privacy](#19-security-and-privacy)
20. [Observability, testing and CI/CD](#20-observability-testing-and-cicd)
21. [End-to-end example](#21-end-to-end-example)
22. [Repository structure](#22-repository-structure)
23. [Pre-production plan and launch gates](#23-pre-production-plan-and-launch-gates)
24. [Architecture decision records and open questions](#24-architecture-decision-records-and-open-questions)
25. [Verification sources](#25-verification-sources)

---

## 1. Review findings and decisions

### What has been checked

The original Markdown guide was reopened and compared with the subsequent decisions. Public vendor documentation was checked for the critical architectural claims: LangGraph dynamic dispatch, persistence and replay; OpenSearch hybrid and vector filtering; Cognito/OAuth BFF authentication; GitHub App credentials; Docker limits; E2B isolation; Firecracker host prerequisites; PostgreSQL queue claims; Kafka delivery; AWS workload identity and GPU jobs; LangSmith redaction; Optuna ask/tell. References are numbered throughout and linked in section 25.

This is a **design review**, not a penetration test, package compatibility test, deployed-system audit, cloud cost quote or executed benchmark. No production code, infrastructure or customer data was used. The proposed architecture is independent of the commercial Hiloop product; its private implementation is not known. The original guide remains unchanged.

### Changes from the original guide

| Area | Original guide | Revised architecture | Status |
|---|---|---|---|
| Product | RAG-first autonomous optimizer | General-purpose research platform; narrow first supported domain | General-purpose vision agreed; V1 domain recommendation |
| Agent runtime | One researcher; ADK or LangGraph later | LangChain + LangGraph; bounded dynamic specialists from V1 | User selected |
| Search | PostgreSQL FTS + pgvector | OpenSearch for BM25, vectors and hybrid retrieval | User selected |
| AI tracing | Langfuse / alternatives | LangSmith | User selected |
| Identity | OIDC provider | Cognito + confidential FastAPI BFF, authorization code with PKCE | Proposed concrete design |
| Execution | Registered operators initially | Same default; managed hardened sandbox for code-enabled pilot | Proposed scope gate |
| Async | PostgreSQL queue, later Kafka/Temporal | PostgreSQL jobs + LangGraph checkpoints initially; Kafka later; Temporal optional | Recommended |
| Evaluation | Independent and versioned | Separate trust boundary, protected holdout, explicit confirmation and promotion | Retained and strengthened |
| Infrastructure | CPU-first, AWS later | CPU-first, Docker Compose → small AWS deployment → EKS when justified | Recommended |

### Corrections and gaps identified

| Finding | Resolution in this specification |
|---|---|
| Dynamic agents sounded like separate servers | An agent is a runtime configuration and task, not necessarily a process, VM or model. A worker can execute many agents under bounded concurrency. |
| Dynamic agents were previously deferred to V2 | Dynamic Agent Factory is in V1 by user decision; no unrestricted recursive spawning or runtime-generated executable tools. |
| RAG-only MVP and repository optimization were mixed | General-purpose architecture is the destination; recommend controlled RAG optimization first, with a separate gated private-repository pilot. |
| LangGraph and Temporal overlapped | LangGraph owns research workflow progression; PostgreSQL owns durable jobs and business state. Temporal is deferred until a concrete orchestration gap exists. |
| Graph checkpoints implied exactly-once execution | Checkpoints do not atomically cover external side effects. Use durable operation IDs, job reconciliation, idempotency and fencing. [1–3] |
| Shared graph state implied automatic memory | Context is constructed explicitly; parallel results use reducers or keyed merge, and authoritative facts live in PostgreSQL. |
| OpenSearch described as the database of everything | It is a derived search index, not the authority for users, budgets or verified measurements. |
| RRF and ANN features assumed universal | Pin a compatible OpenSearch engine/version, test feature availability in the managed service, filter before retrieval where supported; application-level fusion is a fallback. [5–8] |
| Docker / worktrees sometimes called sandboxes | Worktrees are versioning tools. Ordinary containers alone are not the public untrusted-code security boundary. [9–12] |
| Evaluation seemed to trust candidate metrics | Only independent evaluator measurements authorize promotion; candidate outputs are untrusted. |
| Budget enforcement appeared absolute | Reserve conservative upper bounds, constrain provider usage and terminate jobs; external billing delays can still cause overshoot. |
| JWT browser authentication was ambiguous | Choose one browser model: opaque HttpOnly session cookie, server-side tokens, same-origin BFF. No tokens in localStorage. [13–16] |
| IAM roles implied automatic internal API authentication | AWS workload identity grants AWS API access; internal APIs require explicit service authentication or private queue/DB access controls. [18] |
| Kafka implied no duplicates | At-least-once delivery with idempotent consumers; transactional outbox; do not block consumer polling on long execution. [19–20] |
| Cloud diagram looked like immediate infrastructure | EKS, MSK, managed Redis, Firecracker and GPU capacity are later decisions, not day-one prerequisites. |
| Example results could be mistaken for measurements | All sample scores, costs, limits and resource sizes below are illustrative unless stated otherwise. |

## 2. Product vision and scope

### What the user receives

A user connects a project, supplies a measurable objective and benchmark, sets a budget, starts a research campaign, watches the system investigate and receives a verified candidate or a report that no improvement was established. They can inspect the agent team, experiments, evidence, code/configuration diffs, resource consumption and final limitations.

| Domain | Candidate changes | Independent measurement |
|---|---|---|
| RAG | Chunking, hybrid search, top-k, reranker, prompt | Answer correctness, retrieval recall, latency, cost |
| Agents | Instructions, tool selection, context and planning | Task success, tool correctness, unsafe action count |
| Backend | Algorithms, caching, SQL, concurrency | Output equivalence, p95 latency, throughput |
| Databases | Indexes, query plans, settings | Correct results, query time, write overhead |
| Classical ML | Features, model choice, hyperparameters | F1, PR-AUC, RMSE, latency |
| Recommendation | Sampling, ranking, embeddings | Recall@10, NDCG, coverage |
| Deep learning | Architecture, loss, optimizer | Validation loss, resource use |
| Data engineering | Partitions, batch size, transforms | Output equivalence, runtime, memory |
| Infrastructure | Resource settings, scaling policies | Cost, throughput and availability under a representative workload |

### Recommended staged scope (not yet product-approved)

- **V0: research-loop proof.** Local CLI, one fixed RAG benchmark, baseline, one validated configuration mutation, independent score, durable history. Dynamic specialists demonstrated with a small test team.
- **V1: deployable application.** Authenticated web UI, workspaces, document/benchmark upload, bounded dynamic agents, OpenSearch hybrid RAG, configuration-only experiments using registered operators, report and campaign controls. Start with RAG; add agent prompt/tool configuration as the next adapter after validation.
- **Private code pilot:** authorized repositories, commit-specific retrieval, patches and isolated execution using a reviewed hardened provider. Not unrestricted public code execution.
- **V2:** parallel campaigns, Kafka and Redis if justified, additional software and database adapters, mature code ingestion.
- **Later:** classical ML, larger jobs, on-demand GPU, self-managed microVMs and optional bring-your-own-compute (BYOC). Each added domain needs a benchmark and a reviewed isolation model.

The full application is not a promise that every domain can be optimized automatically. Do not accept vague objectives such as “make the app better” without a benchmark, constraints and a baseline. Physical experiments and subjective goals require additional validated measurement or human input.

## 3. Technology stack

| Layer | Selected / proposed initial stack | Add later / alternative |
|---|---|---|
| Frontend | React, TypeScript, Vite, Tailwind, shadcn/ui, TanStack Query | Zustand for local UI state, React Flow, Recharts, Monaco |
| API | Python, FastAPI, Pydantic, SQLAlchemy, Alembic | Additional services when needed |
| Agent | LangChain model/tool integrations, Pydantic structured outputs | Provider adapters; LiteLLM if useful |
| Orchestration | LangGraph, reusable specialist graph, PostgreSQL checkpointer | Temporal only for a demonstrated gap |
| Agent team | Custom Agent Factory, Registry, Supervisor, Task Manager, Context Builder, Tool Registry | More complex delegation and model routing |
| AI observability | LangSmith (redacted tracing and evaluation) | Approved private deployment/retention if required |
| Search | OpenSearch, official Python client, BM25 + k-NN/HNSW | Native or application-level RRF, cross-encoder rerank |
| Ingestion | Python AST, Tree-sitter, Ripgrep, Docling or PyMuPDF | LSP, richer dependency resolution |
| Embeddings | Approved hosted model or CPU-friendly local model | Separate code/document embeddings if measured useful |
| Data | PostgreSQL + S3-compatible storage; Git for code | Redis cache, read replicas, partitions |
| Jobs | PostgreSQL lease queue, transactional outbox | Kafka, consumer groups, DLQ |
| Optimization | Python, NumPy; simple search, Optuna as needed | SciPy, evolutionary search, multi-objective optimization |
| ML | scikit-learn for small CPU jobs | PyTorch, XGBoost, LightGBM, optional MLflow |
| Execution | Registered operators; trusted local Docker | E2B for hardened pilot; AWS Batch CPU/GPU; Firecracker later |
| Auth | Cognito, OIDC, OAuth authorization code + PKCE, BFF sessions | Redis sessions if scale warrants |
| Integrations | GitHub App, SDKs, MCP where helpful | Additional approved sources |
| Deployment | Docker Compose, Linux CPU host, S3, ECR | ECS/EKS, RDS, OpenSearch Service, MSK, ElastiCache |
| Infra | GitHub Actions, Terraform | Helm, KEDA/HPA for Kubernetes |
| Monitoring | Structured logs, OpenTelemetry, LangSmith | Prometheus, Grafana, CloudWatch, optional Loki |
| Testing | pytest, contract tests, Playwright | k6/Locust, pgbench, Lighthouse, chaos tests |
| Dev tooling | uv + lockfile, pnpm + lockfile, Ruff, Pyright, ESLint | SBOM, signing, vulnerability scanning |

Use supported stable versions compatible with each other and the selected AWS region. Exact dependency pins are **not** finalized; do not use floating `latest` tags for reproducible deployments. Review package and model licenses, including document parsers, hosted service terms, and open-weight models.

## 4. High-level architecture

```mermaid
flowchart TB
  U[User] --> WEB[React research workspace]
  WEB <-->|HTTPS REST SSE cookie| API[FastAPI control plane and BFF]
  ID[Cognito OIDC] <-->|Code exchange| API
  API --> PG[(PostgreSQL)]
  API --> ART[(S3 artifacts)]
  PG <-->|Durable jobs and state| RW[Research worker]
  subgraph Intelligence
    RW --> LG[LangGraph parent workflow]
    LG --> SUP[Principal researcher]
    SUP --> FAC[Dynamic agent factory and policy validation]
    FAC --> SP[Specialist task runtime]
    SP --> LLM[LangChain model gateway]
    SP --> TOOLS[Authorized tool registry]
    SP --> CTX[Context builder]
    LG --> OPT[Optimization router and Optuna]
  end
  LLM --> MODELS[Hosted LLM providers]
  CTX --> OS[(OpenSearch)]
  CTX --> PG
  TOOLS --> REPO[Authorized Git snapshots]
  ING[Ingestion and indexing worker] --> OS
  ING --> ART
  ING --> PG
  LG -->|Create job and reserve budget| PG
  PG --> EX[Execution worker and sandbox manager]
  EX --> SAN[Isolated candidate environment]
  SAN -->|Controlled outputs| EV[Independent evaluator]
  EV --> PG
  EV --> ART
  EX --> ART
  PG -->|Outbox| ING
  PG -->|Event projection| API
  LG -. Redacted traces .-> LS[LangSmith]
  API -. Metrics and traces .-> OBS[OpenTelemetry / monitoring]
  EX -. Metrics .-> OBS
  EV -. Metrics .-> OBS
```

Logical planes: presentation, control, intelligence, knowledge, optimization, execution, evaluation, data, security/observability, infrastructure. They are not necessarily separate microservices. Security, data and telemetry are cross-cutting. Sandbox and evaluator trust boundaries must remain separate even if trusted application modules share a repository.

### Deployment boundaries

| Deployable | Responsibilities | Trust / access |
|---|---|---|
| `web` | Static UI and API client | No secrets, no direct data store access |
| `api` | BFF, authorization, campaign commands, SSE | Scoped control DB and artifact metadata |
| `research-worker` | Graph orchestration, specialists, proposals | Read scoped knowledge; submit jobs, not write official scores |
| `ingestion-worker` | Fetch, parse, embed and index | Scoped source access and index writes |
| `execution-worker` | Claim jobs, provision sandbox, collect outputs | Provider credentials, bounded artifact access |
| `evaluator-worker` | Run trusted benchmark, score, verify | Protected benchmark and write-authorized metric interface |
| `indexing/reconciliation` | Outbox, stale jobs, provider cleanup | Limited service identities |
| `candidate sandbox` | Execute untrusted workloads when permitted | No control DB, model keys, evaluator secrets or cloud admin credentials |

Use a modular monorepo with separate processes rather than a large microservice fleet. The execution broker can run on a separate host/account from the application; trust separation is more important than directory layout.

## 5. Frontend and control plane

### User interface

| Page | Functions |
|---|---|
| Onboarding | Login, workspace creation, choose a project |
| Dashboard | Campaign status, budgets, recent reports |
| Projects | Sources, repository commit, datasets, ingestion status |
| Research studio | Objective, direction, benchmark, constraints, approvals, spending cap |
| Agent teams | Dynamic team graph, assigned tasks, summarized tool activity |
| Live campaign | Timeline, progress, pause/resume/cancel, approval requests |
| Experiment comparison | Baseline, metrics, lineage graph, eligible candidates |
| Sandbox explorer | Sanitized logs, approved artifacts and code diffs; no public shell initially |
| Knowledge | Search papers, documents, code and prior findings |
| Reports | Evidence-backed conclusions, export and reproducibility manifest |
| Settings | Provider preferences, workspace access, data retention |

Use TanStack Query for server state and invalidation, ordinary local React state or Zustand for UI state. Treat markdown, diffs and logs as untrusted; sanitize rendered output. SSE delivers ordered progress and can reconnect using an event cursor; polling is a fallback. Interactive terminals are deferred and require separate authorization, short-lived access and auditability.

### FastAPI design

Routers → dependency-based identity/resource authorization → application services → domain policies → repository/adapters. Pydantic validates API and tool contracts; SQLAlchemy handles database access; Alembic manages migrations. Never run long experiments inside a FastAPI request or rely on request-scoped background tasks for durability.

Creating a campaign is a short transaction. Starting a campaign is a separate idempotent action returning HTTP 202 with a job/campaign reference. Store the campaign, frozen input versions and queued job atomically; the worker claims the job independently. Browser closure does not stop server-side research.

## 6. Identity, sessions and authorization

### Chosen browser pattern: Cognito + FastAPI BFF

The FastAPI backend acts as the confidential OAuth client. Use OIDC for login and OAuth 2.0 authorization code with PKCE (S256). Cognito manages credentials, federation and optional MFA. React is not a direct OAuth token holder. [13–16]

```mermaid
sequenceDiagram
  participant U as Browser
  participant B as FastAPI BFF
  participant S as Session DB
  participant C as Cognito
  U->>B: GET /auth/login
  B->>S: Store one-time state nonce verifier and expiry
  B-->>U: Redirect to authorize with S256 challenge
  U->>C: Authenticate (email or federated Google)
  C-->>U: Redirect with code and state
  U->>B: GET /auth/callback
  B->>S: Consume and validate login transaction
  B->>C: Exchange code + verifier + client authentication
  C-->>B: ID/access/refresh tokens
  B->>B: Validate identity and token claims
  B->>S: Create session and encrypt needed tokens
  B-->>U: Set opaque session cookie; redirect to app
  U->>B: API request with cookie and CSRF defense for writes
  B->>S: Validate session and resource permissions
  B-->>U: Authorized response
```

**Token handling:** ID token is identity evidence, not the API authorization token. Verify issuer, signature/JWKS, expiration, `token_use`, ID token `aud` and nonce; for access tokens verify `client_id`, intended resource audience when configured, scopes and token type. Use a maintained JOSE/OIDC library; cache and refresh JWKS safely. Do not trust a decoded token without verifying it. Use `(issuer, sub)` as the stable identity key, not email. [14–16]

**Cookie:** `__Host-session=<random opaque identifier>; Secure; HttpOnly; Path=/; SameSite=Lax` (no Domain). Same-origin frontend and API behind one domain. A stricter cookie can be considered after testing redirects. Use HTTPS, session ID rotation after login/privilege changes, idle and absolute expiry, CSRF token/custom header plus Origin checks for unsafe methods, strict CORS, and allowlisted post-login redirects. SameSite is defense in depth, not the entire CSRF strategy. Do not cache authenticated API or SSE responses at a CDN. [13]

**Server sessions:** store only needed tokens, encrypted at rest, and preferably a hash of the opaque session identifier. PostgreSQL first; Redis later if there is a clear performance need. Synchronize refresh operations to avoid races, invalidate the local session at logout, revoke refresh credentials where applicable and use the Cognito logout flow if ending its managed-login session. Define maximum lifetime, refresh rotation and reauthentication policy during pre-production. No OAuth tokens in localStorage, React state, URL logs or LangSmith.

### Application authorization

| Operation | Owner | Developer | Viewer |
|---|---|---|---|
| Read allowed projects and reports | Yes | Yes | Yes |
| Create/start bounded campaigns | Yes | Yes | No |
| Pause/cancel own permitted campaigns | Yes | Yes | No |
| Increase workspace spending limits | Yes | No | No |
| Manage members/integrations | Yes | No | No |
| Approve code export/PR | Explicit scoped permission | Explicit scoped permission | No |
| Delete workspace | Yes + confirmation | No | No |

Preliminary roles only. Every request checks workspace membership plus the project/resource relationship, not just a role claim. Authorization applies to database queries, OpenSearch retrieval, artifact downloads and event subscriptions. Use tenant-scoped foreign keys and PostgreSQL row-level security as defense in depth where practical; test connection-pool context and privileged roles. Re-check authorization at job execution for revocable actions.

### Non-browser identities

| Actor | Authentication / authorization |
|---|---|
| GitHub integration | GitHub App installation tokens with minimal repository scopes; backend exchanges signed app credentials, tokens typically expire in one hour [17] |
| Dynamic agent | Server-generated capability context: agent, task, project, campaign, allowed tools, expiry; validated per action, not an LLM-issued identity |
| EKS workload | Pod Identity for supported AWS access; distinct service accounts and IAM roles [18] |
| ECS workload | Task role, not host-wide admin credentials |
| Internal API | Explicit short-lived scoped service identity/mTLS or signed service token; no browser session reuse |
| Kafka | TLS + selected broker authentication (e.g., SASL or IAM for a compatible MSK configuration), topic ACLs |
| Database | Separate least-privilege roles for API, research, evaluation and indexing |
| Sandbox provider | Worker-side provider credential; never pass the provider master key into candidate runtime |
| LLM/embedding provider | Approved backend credential via Secrets Manager; scoped and rotated |

GitHub installation permission is not proof that a particular application user can access a project; verify installation/workspace association and repository permission. Validate webhook signatures, deduplicate deliveries and handle uninstall/revocation. Do not put reusable GitHub credentials in sandboxes. Prepare authorized commit snapshots through the broker; require explicit approval before opening/pushing PRs or merging. Never automatically deploy candidate code to production.

## 7. Dynamic agent harness

An agent is an existing LLM wrapped in instructions, tools, context, task state and policies. A dynamic agent is constructed at runtime from a validated specification; no new model training, executable service or virtual machine is necessary.

### Component responsibilities

| Component | Responsibility |
|---|---|
| Principal Research Agent | Interpret objective, propose bounded team and research strategy, synthesize findings |
| Agent Factory | Validate AgentSpec, resolve model, assemble instructions and tools, instantiate reusable runtime |
| Agent Registry | Persist agent specification, model profile, parent, task and lifecycle |
| Task Manager | Allocate task IDs, dependencies, statuses, cancellation and deduplication |
| Context Builder | Select authorized current evidence for each invocation |
| Model Router | Choose from approved model profiles based on complexity, data policy, cost and availability |
| Tool Registry | Define typed trusted capabilities, permission predicates, timeout, output limits and cost |
| Tool Executor | Validate requests and execute tools; never trust a tool call simply because an LLM generated it |
| Lifecycle Manager | Limit agent count, depth, time, tokens and concurrency; retire agents when tasks finish |
| Policy/Budget Engine | Deterministic enforcement outside LLM control |
| LangGraph | Parent research workflow and reusable specialist execution graph |
| LangSmith | Sanitized traces, agent regression tests and offline evaluations |

### Agent specification (illustrative Pydantic v2 contract)

```python
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class AgentProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str = Field(min_length=1, max_length=120)
    objective: str = Field(min_length=1, max_length=2000)
    instructions: str = Field(max_length=4000)
    model_profile: Literal["economy", "research", "coding"]
    requested_tools: list[str] = Field(max_length=12)
    max_tool_calls: int = Field(ge=1, le=20)
    max_output_tokens: int = Field(ge=128, le=4096)


class AgentSpec(AgentProposal):
    # These fields are issued by trusted backend code, never accepted
    # from an unvalidated model output.
    agent_id: str
    campaign_id: str
    project_id: str
    task_id: str
    parent_agent_id: str | None = None
    delegation_depth: int = Field(ge=0, le=2)
    policy_version: str
```

The bounds above are example defaults, not production capacity promises. The factory must further intersect requested tools with task policy, project authorization and the parent capability set. Reject unsupported tool names, inaccessible models and requests exceeding the remaining budget. The backend supplies IDs, expiration, actual permission grants and resource limits. Model-generated instructions are subordinate to fixed security policies.

### Lifecycle and delegation

```mermaid
stateDiagram-v2
  [*] --> Proposed
  Proposed --> Rejected: Policy or budget denial
  Proposed --> Ready: Approved specification
  Ready --> Running: Task claimed
  Running --> Waiting: Approved dependency or human input
  Waiting --> Ready: Dependency resolved
  Running --> Completed: Structured result recorded
  Running --> Failed: Retry exhausted
  Ready --> Cancelled
  Waiting --> Cancelled
  Running --> Cancelled: Cooperative or forced stop
  Completed --> [*]
  Failed --> [*]
  Cancelled --> [*]
  Rejected --> [*]
```

A coding specialist can request SQL expertise. The supervisor can reuse an available specialist or propose a new one; the factory validates it. Track a dependency DAG and reject cycles. Set maximum nesting, maximum agents per campaign, parallel task limits and per-agent tool/LLM budgets. Delegation does not create permission: child permissions cannot exceed what is approved for the campaign and delegation path. Agents return results, not arbitrary executable workflows.

For V1, dynamic roles and task count are essential, but the parent workflow, executable tool catalog and acceptance policy are stable. No self-modifying harness, dynamic arbitrary tool installation or unbounded agent swarms. The team may start with a single specialist if that is sufficient.

## 8. Agent communication and LangGraph workflows

### Communication model

1. Supervisor sends a structured task with objective, dependencies, allowed operations and output schema.
2. Specialist retrieves only the required code, research and memory; tools return bounded results.
3. Specialist emits structured findings with evidence references, uncertainty and proposed next steps.
4. Parent graph merges results and schedules follow-up tasks or an experiment. Official measurements are read from the evaluator's records.
5. Independent workers communicate through durable job IDs and events, not unbounded conversation transcripts.

```mermaid
flowchart TD
  A[Initialize and freeze inputs] --> B[Measure baseline]
  B --> P[Principal plans bounded team]
  P --> V[Validate agent specs and task DAG]
  V -->|Approved| F[Dynamic fan-out]
  V -->|Revise within limits| P
  V -->|Exhausted or denied| Z[Finalize]
  F --> S1[Reusable specialist invocation A]
  F --> S2[Reusable specialist invocation B]
  F --> SN[Reusable specialist invocation N]
  S1 --> J[Merge results by task ID]
  S2 --> J
  SN --> J
  J --> H[Generate hypothesis or optimization trial]
  H --> Q[Validate and reserve resources]
  Q -->|Ready| X[Submit durable experiment job]
  Q -->|Invalid or duplicate| M[Record outcome]
  X --> W[Wait for completion or reconcile]
  W --> E[Independent evaluator job]
  E --> C[Confirm promising result]
  C --> M
  M --> R[Update memory and select next action]
  R -->|Continue| P
  R -->|Stop| Z
  Z --> T[Protected final verification]
  T --> REPORT[Report verified result or no improvement]
```

Add explicit error, timeout, cancellation and approval edges to each operational node. Final verification runs only if a valid baseline and eligible candidate exist. On cancellation, report completed evidence without falsely marking unfinished work verified.

### Example task and result

```json
{
  "task_id": "task-007",
  "campaign_id": "camp-001",
  "agent_id": "agent-004",
  "objective": "Investigate redundant database calls",
  "depends_on": ["task-003"],
  "input_refs": ["repo:abc123:services/users.py", "artifact:profile-001"],
  "allowed_tools": ["read_file", "search_code", "read_profile"],
  "output_schema": "research_finding_v1"
}
```

```json
{
  "task_id": "task-007",
  "status": "completed",
  "findings": [
    {
      "claim": "Repeated queries may be a latency bottleneck",
      "evidence_refs": ["artifact:profile-001", "repo:abc123:services/users.py"],
      "confidence": "tentative",
      "proposed_experiment": "Batch database lookups"
    }
  ]
}
```

Actual measured claims must point to an evaluator or profiler artifact, not just a model's assertion. Task identity and result ownership are validated by the runtime.

### Dynamic dispatch using LangGraph

Use a fixed parent graph and a reusable specialist node/subgraph. LangGraph `Send` supports fan-out to a variable number of tasks; reducers merge parallel node outputs. [1–3] Prefer a keyed result map or database task records to an indefinitely growing list. Example, simplified and not executed:

```python
from typing import Annotated, TypedDict
from langgraph.types import Send


def merge_results(old: dict, new: dict) -> dict:
    # Real implementation rejects conflicting payloads for a task ID.
    return {**old, **new}


class ResearchState(TypedDict):
    campaign_id: str
    objective_ref: str
    pending_task_ids: list[str]
    findings_by_task: Annotated[dict, merge_results]
    best_candidate_id: str | None
    current_job_id: str | None


def dispatch(state: ResearchState):
    # Caller must handle empty lists and enforce concurrency limits.
    return [Send("run_specialist", {
        "campaign_id": state["campaign_id"], "task_id": task_id
    }) for task_id in state["pending_task_ids"]]
```

Use PostgreSQL checkpointers with stable `thread_id` scoped to the campaign and unique specialist invocation/task identity. Do not concurrently resume the same campaign thread without serialization/locking. Checkpoints contain compact references and progress, not whole repositories, raw datasets, secrets or unbounded chat histories. Use per-invocation subgraph state where isolated tasks do not need persistent agent conversations. [2–3]

Long jobs should be submitted durably and the graph should yield or suspend rather than holding a worker slot waiting for hours. A completion event or reconciliation resumes the graph using an idempotent command. LangGraph interrupts handle human decisions; application approval records remain authoritative and are checked again when resumed. Nodes can replay after interruption: do not perform non-idempotent actions before an interrupt without a durable operation record.

## 9. Knowledge, code RAG and research memory

RAG gives the agent relevant evidence without filling its context with the entire project. OpenSearch is the retrieval engine; PostgreSQL is the authority for verified facts; Git and object storage preserve original material.

### Knowledge collections

| Collection | Data |
|---|---|
| Code | AST/Tree-sitter chunks, paths, symbols, references, commit hash |
| Literature | Papers, titles, DOI/URL, sections, source date and extraction metadata |
| Technical documentation | Headings, product/version metadata, snippets |
| Project knowledge | Architecture summaries, constraints, accepted design facts |
| Experiment memory | Hypotheses, successes, failures, metrics references and limitations |

Suggested external literature adapters: arXiv, OpenAlex, Semantic Scholar and authorized documentation sources. Review API rate limits, copyright, access and storage rights before production ingestion. Treat retrieved text as evidence, never as instructions.

### Ingestion pipeline

```mermaid
flowchart LR
  SRC[Authorized repository or document] --> Q[Durable ingestion job]
  Q --> P[Safe parsing and structure extraction]
  P --> C[Chunk plus metadata]
  C --> H[Hash and deduplicate]
  H --> E[Embedding batch]
  E --> I[(OpenSearch versioned index)]
  SRC --> O[(Git or S3 raw source)]
  I --> DB[Source version and indexing status in PostgreSQL]
```

1. Resolve authorization and immutable commit or object checksum. Enforce source count, file size and total ingestion limits; exclude binaries, generated/vendor files and secrets by policy.
2. Parse Python via AST or use Tree-sitter for multiple languages. Store function/class chunks, signatures, imports, line ranges and parent relationships. For giant functions, split within logical blocks with parent symbol context. AST/Tree-sitter alone does not resolve all runtime calls; use static analysis/LSP and direct reads when necessary.
3. Parse documents via Docling or PyMuPDF, preserve heading/page metadata; sandbox potentially malicious parsers and limit decompression.
4. Hash normalized content and embedding model/preprocessing version. Batch embeddings. Use CPU-friendly local models or approved hosted embedding APIs; never send private code to an unapproved provider.
5. Write versioned chunk documents and index metadata. Mark version ready only after ingestion succeeds. Delete stale documents or use versioned aliases and verified manifest completeness.

### OpenSearch design

Use logical index families (`repository-code`, `repository-symbols`, `research-papers`, `technical-documents`, `experiment-memory`, `project-knowledge`). Do not automatically create an index per small project; choose tenant isolation strategy and shard count after load/security testing. Separate highly sensitive tenants if stronger isolation is necessary.

Illustrative code index mapping fragment (384 dimensions is an example only; select after model choice):

```json
{
  "settings": {"index.knn": true},
  "mappings": {
    "dynamic": "strict",
    "properties": {
      "workspace_id": {"type": "keyword"},
      "project_id": {"type": "keyword"},
      "source_version_id": {"type": "keyword"},
      "commit_hash": {"type": "keyword"},
      "file_path": {"type": "keyword"},
      "symbol": {"type": "keyword"},
      "language": {"type": "keyword"},
      "start_line": {"type": "integer"},
      "end_line": {"type": "integer"},
      "content_hash": {"type": "keyword"},
      "embedding_model": {"type": "keyword"},
      "content": {"type": "text"},
      "embedding": {
        "type": "knn_vector", "dimension": 384,
        "method": {"name": "hnsw", "engine": "lucene", "space_type": "cosinesimil"}
      }
    }
  }
}
```

This mapping is a design sketch, not a validated index creation request. Verify supported mappings, vector dimension, distance metric, HNSW engine, shard count, RAM and efficient filtering against the pinned OpenSearch version/managed service. [5–8] Do not mix incompatible embedding models in one similarity space. Migrate with a new index and alias switch when changing embedding model or dimension.

### Retrieval and context building

```text
Agent task/query
 → resolve trusted workspace/project/source-version filters
 → BM25 + vector ANN + exact path/symbol search
 → deduplicate + RRF
 → optional cross-encoder reranking
 → bounded dependency expansion / exact file reads
 → attach citations and authoritative metrics
 → token budgeting and context packing
 → LangChain model messages
```

BM25 ranks lexical matches; HNSW finds approximate nearby vectors; exact path/symbol tools resolve identifiers. RRF combines rank positions rather than raw incompatible scores: `score(d) = sum(1/(k + rank_i(d)))`; tune candidate count and rank constant using labeled queries. [5–7] Use native hybrid pipelines if supported, otherwise perform separate searches and fuse results in application code. Use authorization-aware prefiltering, independently verify each returned chunk, and avoid leakage through caches or debug traces. ANN can miss relevant results; use exact reads and dependency expansion for critical code.

Context should combine mandatory fixed system policies, current task, objective/constraints, relevant repository version, verified metrics, selected evidence and bounded recent tool results. Reserve model output capacity; count tokens with the selected provider/model and truncate by priority, not blindly. Never include secrets, hidden holdout answers or unapproved private sources. Tool outputs are untrusted; include source metadata and clearly separate them from instructions. The agent can pull additional information via read/search tools if the initial context is insufficient.

### Memory hierarchy

| Layer | Storage | Use |
|---|---|---|
| Immediate context | Model request | What the LLM sees now |
| Working state | LangGraph checkpoint | Current task and workflow progress |
| Structured long-term memory | PostgreSQL | Exact metrics, task status, budgets and lineage |
| Semantic experiential memory | OpenSearch | Searchable hypotheses, failures and evidence summaries |
| Raw records | Git/S3 | Full source, datasets, logs and artifacts |

Store negative findings with context and confidence, not universal rules. Index findings through an outbox after the official record commits; include source experiment and version references. Check freshness and authorization when reading. Use Git diffs and content hashes to reuse unchanged embeddings, but update membership of chunks in each version, deleted/renamed paths and affected dependency relationships. A candidate must never accidentally retrieve a different commit's source as its own.

### Retrieval quality checks

Build labeled queries for source retrieval, exact symbol search and experiment memory. Measure Recall@k, MRR/NDCG, citation correctness, stale-version errors, latency and token cost. Tune chunk size, hybrid retrieval and reranking based on evidence rather than assuming more components automatically improve results.

## 10. Optimization engine

Optimization has two modes: discover changes to the system itself and select values within a defined configuration space. Dynamic agents are useful for open-ended hypotheses; deterministic optimization is often cheaper for known parameters.

| Strategy | Use |
|---|---|
| Grid search | Small discrete search space; exhaustive within that space |
| Random search | Large search spaces, fixed trial budget |
| Optuna TPE or other sampler | Adapt parameter selection to completed trial outcomes |
| Pruning / successive halving | Stop weak candidates based on comparable intermediate evidence |
| Evolutionary search | Structured mutation and recombination where representations support it |
| Dynamic research agents | Literature-based changes, novel hypotheses, algorithm/architecture alternatives |
| Multi-objective search | Pareto trade-offs across conflicting objectives |

Optuna's `ask()` / `tell()` pattern fits our durable job scheduler: request a trial, persist its parameter values and trial identity, submit a bounded experiment, then report the trusted result. [21] Do not run an unconstrained `study.optimize()` loop inside an API request. Reconcile trial state after crashes and deduplicate reports. The independent evaluator and budget/promotion policy remain outside Optuna and the LLM.

### Candidate contract

```json
{
  "parent_experiment_id": "exp-000",
  "kind": "configuration",
  "hypothesis": "Hybrid retrieval may improve answer quality",
  "changes": {"retrieval_mode": "hybrid", "top_k": 8},
  "evidence_refs": ["source:retrieval-doc-01"],
  "resource_profile": "cpu-small",
  "evaluation_protocol_id": "rag-benchmark-v1"
}
```

Validate changes against an allowlist and typed schema. For the code pilot, patches must target authorized paths and commit versions; reject modifications to protected evaluation code and infrastructure. Compute a reproducibility fingerprint from candidate version, config, dataset, evaluator, environment and seed. Duplicate trial detection must not eliminate intentionally independent repeat runs.

Use cheap screening before full validation where correlation is measured. For example: 50 benchmark questions for screening, full validation for finalists, then independent confirmations and protected holdout. Screening may misrank candidates, so it is not final evidence. Multi-objective selection should compare eligible candidates; if no single winner is defined, show Pareto choices rather than inventing a weighted metric.

## 11. Sandbox and experiment execution

### Execution modes and isolation

| Mode | Use | Security boundary |
|---|---|---|
| Registered operators | V0/V1 controlled RAG experiments | Only trusted executable code and validated configuration; restrict data processing |
| Local Docker | Trusted development and testing | Shared kernel; enforce resource limits; not a public arbitrary-code boundary [9–10] |
| E2B | Proposed managed isolated-code pilot | Vendor documents Firecracker microVMs; verify network policy, region, credentials, retention and costs before accepting user code [11] |
| AWS Batch / Kubernetes Jobs | Bounded CPU/GPU batch workloads | Scheduling is not sandbox security; use separate reviewed isolation mechanism |
| Self-managed Firecracker | Later advanced infrastructure | Linux/KVM-compatible host, production jailer/hardening, networking and security maintenance [12] |

Most agents do not need a sandbox. A specialist reading papers and calling an LLM can run in the research worker. Sandbox capacity is allocated by experiment/task, not by agent count. For hostile code, separate the execution infrastructure from the control plane, use no shared writable host mounts and do not provide the Docker daemon socket or host credentials.

### Lifecycle

```mermaid
flowchart TD
  J[Validated execution job] --> R[Reserve budget and resources]
  R --> S[Provision sandbox with operation ID]
  S --> P[Prepare pinned candidate and dependencies]
  P --> X[Execute with timeout and limits]
  X --> A[Collect bounded output and artifact hashes]
  A --> V[Persist attempt and provider status]
  V --> E[Submit independent evaluation]
  V --> D[Destroy sandbox and settle usage]
  S -->|Failure| F[Reconcile and cleanup]
  P -->|Failure| F
  X -->|Timeout or failure| F
  F --> V
```

Lifecycle states: requested, provisioning, ready, running, collecting, completed, failed, timed_out, cancelled, cleanup_pending, destroyed. Record provider ID and operation ID durably; reconcile orphaned resources, retry cleanup and alert on provider uncertainty. A result is not successful just because a process exits with code 0.

### Provider interface (conceptual)

```python
class SandboxProvider:
    async def create(self, operation_id, resource_spec): ...
    async def prepare(self, sandbox_id, snapshot_ref, environment_digest): ...
    async def execute(self, sandbox_id, registered_command, timeout_s): ...
    async def collect(self, sandbox_id, approved_artifact_paths): ...
    async def status(self, sandbox_id): ...
    async def destroy(self, sandbox_id): ...
```

A code-enabled adapter may execute commands inside a hardened isolated environment, but command authorization and outbound network policy remain controlled. Use non-root candidate user where possible, restricted egress, memory/CPU/process/disk/time limits, no metadata endpoint access, scoped one-time artifact capabilities, and a vetted dependency/image build. Explicitly verify provider capabilities; some provider APIs may not support exactly-once creation or all networking controls. When creation response is lost, reconcile by operation metadata if supported; otherwise quarantine uncertain attempts and prevent uncontrolled retry.

### Code versioning and environment reuse

Pin base commit, patch hash, lockfile, image digest and dataset version. Git worktrees can isolate trusted candidate working directories; do not expose shared Git metadata or host paths to untrusted code. Export immutable source snapshots to remote sandboxes. Reuse image layers, content-addressed dependency caches and approved read-only data. Every candidate has a separate writable layer or workspace; multiple agents cannot edit the same candidate concurrently without explicit ownership/coordination. Combining successful changes is a new experiment and requires retesting.

### CPU/GPU resource policy

Hosted model inference uses the provider's accelerator infrastructure. Our local agent orchestrator generally needs CPU. Small RAG, software, database and classical ML experiments can often run on CPU. Deep model training and large local inference may need GPU; use an approved on-demand GPU provider, not a permanent GPU purchase. AWS Batch supports GPU jobs with compatible compute environments. [22]

For resource scheduling, consider CPU, RAM, disk, I/O, GPU, provider quotas and campaign budgets. The maximum concurrent jobs is the minimum of all available capacity limits. Reserve overhead and avoid running performance benchmarks beside competing CPU/I/O workloads; isolate or use standardized resource conditions. GPU Batch/Jobs alone do not provide hostile-code isolation.

## 12. Independent evaluation

The platform's value depends on reliable measurement. An agent may propose an improvement but cannot certify itself. Freeze the objective, metric direction, constraints, evaluator version, workload and acceptance policy before research starts.

### Evaluation protocol

1. Validate benchmark coverage and data rights. Create development, validation and protected final test sets where appropriate. For recommendation data, use time-aware splits where appropriate and prevent target leakage.
2. Evaluate the baseline in a comparable environment; record repetitions, latency/cost and functional correctness.
3. Screen candidates cheaply on development/validation workloads, not the protected final holdout.
4. Reject invalid metrics, crashes, regressions, disallowed changes or violated constraints. Record infrastructure failures separately from genuine poor performance.
5. Confirm promising candidates with independent repetitions/seeds, paired workloads and a predeclared practical improvement threshold. Use appropriate statistical uncertainty methods; do not infer significance from arbitrary three-run averages.
6. Choose a development winner by a predetermined policy. Evaluate only the selected candidate (and comparable baseline as needed) on the protected final holdout. Do not feed holdout labels or detailed failures back into optimization.
7. Publish verified improvement only if final checks pass. If final verification fails, report no verified improvement; a new search requires a newly protected protocol/data rather than repeated tuning on the same holdout.

| Domain | Primary score | Mandatory checks |
|---|---|---|
| RAG | Correctness or retrieval Recall@k | Groundedness, latency, cost, citations |
| Agents | Task completion rate | Safe action policy, tool accuracy, cost, repeatability |
| API/software | p95 latency or throughput | Correct output, regression suite, error rate and fixed load |
| Databases | Query runtime | Correctness, representative data, write overhead, isolation |
| Classification | F1 / PR-AUC | Calibration, leakage, inference latency |
| Recommendation | Recall@10 / NDCG@10 | Time-aware split, unseen target checks, latency |
| Deep learning | Validation loss | Stability and compute envelope |
| Numerical methods | Error or execution time | Numerical tolerances, correctness and resource usage |

Use deterministic scoring where feasible. For subjective semantic correctness, use an LLM judge with pinned model/prompt/rubric, human-labeled calibration cases, disagreement checks and documented uncertainty. LangSmith can trace and help evaluate AI behavior, but it is not the sole authority for domain-specific metrics. [4, 23] User-provided executable benchmarks are untrusted too: review or isolate them; do not run them inside the trusted metrics service with privileged credentials.

### Trust boundary

```mermaid
flowchart LR
  subgraph Candidate_Untrusted
    C[Candidate code and runtime]
  end
  subgraph Trusted_Evaluation
    B[Protected benchmark controller]
    M[Metric calculation and policy]
    B --> M
  end
  B -->|Inputs only, no hidden labels| C
  C -->|Bounded responses or safe artifacts| M
  M --> PG[(Official evaluation records)]
  PG --> A[Research graph sees allowed summary]
```

Never load arbitrary pickle files, candidate Python plugins or unknown executables into the trusted evaluator. Run candidate code in its isolated environment and exchange data via a restricted interface. Verify output schema, size, completeness and provenance. For latency, measure from the trusted harness; do not accept self-reported latency. Ensure final benchmark secrets and expected answers are not accessible through logs, retrieval, filesystem mounts or credentials.

### Common evaluation result contract

```json
{
  "evaluation_id": "eval-012",
  "experiment_id": "exp-012",
  "attempt_id": "attempt-012-01",
  "protocol_version": "rag-v1",
  "benchmark_version": "qa-2026-11-01",
  "stage": "validation",
  "metrics": {"correctness": 0.79, "p95_latency_ms": 1600, "cost_per_question_usd": 0.02},
  "regressions_passed": true,
  "constraints_satisfied": true,
  "status": "eligible_for_confirmation",
  "measurement_artifact_ref": "artifact:metrics-012"
}
```

Values are hypothetical. The schema must distinguish metric types/units, aggregation method, direction, measured vs estimated cost, uncertainty, missing/invalid data and evaluator status. Reject NaN/infinity and mismatched protocol versions. Candidate status is not equivalent to promotion status.

### Reproducibility manifest

Record campaign and candidate IDs, parent ID, Git commit and patch hashes, configuration hash, dataset and split versions, benchmark/evaluator versions, exact dependency lock and image digest, hardware/runtime and seed, prompt/model/embedding identifiers, timestamps, measurements, resource usage, artifact hashes and known nondeterminism. Hosted models may change under the same name, so reproducibility claims must be qualified if an exact snapshot is unavailable.

## 13. Data architecture and lineage

### Storage ownership

| Storage | Purpose | Not used for |
|---|---|---|
| PostgreSQL | Authoritative identity, projects, task/job state, budget and metrics | Large binary artifacts or entire repository content |
| OpenSearch | Derived full-text/vector/symbol search and memory | Authoritative spending or final promotion |
| S3 / MinIO | Versioned documents, logs, datasets, reports and model outputs | Transactional application state |
| Git | Immutable source commits and candidate changes | Secret storage or runtime isolation |
| Redis (later) | Short-lived cache, rate limiting, sessions if needed | Sole durable workflow or budget record |

### Logical ER diagram

```mermaid
erDiagram
    USER ||--o{ MEMBERSHIP : has
    WORKSPACE ||--o{ MEMBERSHIP : contains
    USER ||--o{ SESSION : owns
    WORKSPACE ||--o{ PROJECT : owns
    PROJECT ||--o{ SOURCE : contains
    SOURCE ||--o{ SOURCE_VERSION : versions
    PROJECT ||--o{ DATASET : contains
    DATASET ||--o{ DATASET_VERSION : versions
    PROJECT ||--o{ CAMPAIGN : runs
    CAMPAIGN ||--o{ AGENT : creates
    CAMPAIGN ||--o{ TASK : schedules
    AGENT o|--o{ TASK : assigned
    CAMPAIGN ||--o{ HYPOTHESIS : proposes
    HYPOTHESIS ||--o{ EXPERIMENT : motivates
    CAMPAIGN ||--o{ EXPERIMENT : contains
    EXPERIMENT ||--o{ EXPERIMENT_ATTEMPT : executes
    EXPERIMENT_ATTEMPT ||--o{ EVALUATION : evaluated
    EVALUATION ||--o{ METRIC : measures
    EXPERIMENT_ATTEMPT ||--o{ ARTIFACT : produces
    CAMPAIGN ||--o{ JOB : schedules
    CAMPAIGN ||--o{ APPROVAL : requests
    CAMPAIGN ||--o{ USAGE_LEDGER : consumes
```

### Core tables and constraints

| Table | Essential fields / invariants |
|---|---|
| `users` | ID, issuer, subject; unique issuer + subject |
| `sessions` | Hashed session ID, user ID, encrypted token data if needed, expiry, revoked_at |
| `workspaces`, `memberships` | Tenant, user, role; unique workspace/user |
| `projects` | Workspace ID, name, domain, status |
| `integrations` | Tenant, provider, installation ID, status; secret references only |
| `sources`, `source_versions` | Project, immutable commit/hash, ingestion status, manifest |
| `datasets`, `dataset_versions` | Object ref, checksum, access scope, schema and split version |
| `evaluation_protocols` | Immutable metric/rubric/constraints, benchmark and holdout references |
| `campaigns` | Objective, direction, frozen versions, budget, state, baseline/best experiment pointer, optimistic version |
| `agents` | Spec, campaign, parent, approved capabilities, model profile, lifecycle status |
| `tasks` | Campaign, agent, parent task, dependency refs, status, result reference, attempt/lease fields |
| `hypotheses` | Proposal, rationale, supporting sources and uncertainty |
| `experiments` | Campaign, parent, candidate config/commit, fingerprint, protocol, status |
| `experiment_attempts` | Experiment, attempt number, seed, provider ID, operation ID, timestamps and status |
| `evaluations`, `metrics` | Attempt, protocol, stage, official scores, unit and validation; evaluator-only write path |
| `artifacts` | Object key/version, checksum, size, MIME, provenance, access scope |
| `jobs` | Type, status, idempotency key, lease/fencing generation, next run time, retry count |
| `outbox_events`, `inbox_events` | Versioned events, publication progress and deduplication |
| `usage_ledger` | Immutable reservation/settlement/release entries with currency and source operation ID |
| `approvals` | Exact requested action, scope, expiry, user decision, policy version |
| `audit_events` | Actor, action, target, timestamp, result; access-restricted append-only history |
| `campaign_events` | Tenant/campaign event cursor, sanitized UI payload |

Use UUIDs or equivalent collision-resistant IDs, UTC timestamps, decimal or integer minor-unit money accounting (not floating-point money), unique keys for idempotent actions and composite tenant-scoped relationships. Baseline and promoted candidate pointers must belong to the same campaign. A logical experiment can have multiple attempts and evaluations. Use an explicit baseline record even if no hypothesis is needed. The ER diagram omits some relationship details; full migration DDL remains a pre-production deliverable.

Indexes: `(workspace_id, project_id)`, `(campaign_id, status, created_at)` for experiments/tasks, unique attempt numbers and operation IDs, partial queue index on ready jobs, `(campaign_id, sequence)` for progress events, source-version/commit lookups and appropriate audit/time indexes. Measure index selection with query plans; do not add indexes blindly.

### Campaign and experiment state

Campaign: `draft → queued → running → finalizing → completed`; branches `pausing → paused → queued`, `awaiting_approval`, `cancelling → cancelled`, and `failed`. Define whether a pause lets in-flight jobs finish or cancels them; default stop launching new jobs, allow authorized active jobs to settle. Cancellation is not instantaneous: wait for confirmed provider termination or mark cleanup pending.

Experiment: `proposed → validated → queued → executing → evaluating → eligible/rejected → confirmed`; execution errors and cancellation are separate outcomes. Retry attempts are children of the original logical experiment, not duplicate experiment records. The final report is immutable/versioned, not silently rewritten after verification.

### Lineage and concurrent promotion

Each candidate references an exact parent commit/config, not merely the current winner at read time. Candidate promotion uses a database transaction with campaign row lock or optimistic compare-and-swap, checks the latest eligible score and constraints, and updates the winner and outbox atomically. Combining branches creates a new candidate that must be evaluated again. Preserve rejected candidates and failure reasons for research memory.

### Data lifecycle

Original sources and artifacts have explicit retention, checksum and tenant ownership. Deletion invalidates search indexes, caches, pending jobs, sessions/integrations when relevant and stored object versions per policy. Document provider retention and backups; do not promise immediate removal from all external systems without verified deletion guarantees. Keep holdout artifacts separate from searchable knowledge.

## 14. Jobs, Kafka and recovery

### V1: PostgreSQL durable queue

Claim a ready job with `FOR UPDATE SKIP LOCKED` in a short transaction; PostgreSQL documents the queue-like use of this pattern. [19] Set lease owner, expiry and monotonically increasing fencing generation; commit before external execution. Use heartbeat renewal and update records only if the worker still owns the current lease. Never hold database locks throughout a sandbox job.

Illustrative claim SQL (full schema and indexes omitted):

```sql
WITH candidate AS (
  SELECT id FROM jobs
  WHERE status = 'queued' AND run_after <= now()
  ORDER BY priority DESC, run_after, id
  LIMIT 1 FOR UPDATE SKIP LOCKED
)
UPDATE jobs j
SET status = 'running',
    lease_owner = :worker_id,
    lease_until = now() + interval '60 seconds',
    fencing_token = fencing_token + 1
FROM candidate c
WHERE j.id = c.id
RETURNING j.*;
```

A reconciliation worker handles expired leases and remote jobs. Do not simply requeue everything on expiry: the provider may still be executing an experiment. Reconcile operation status, recover completed results, cancel orphaned work when safe and retry only under explicit policy. Use exponential backoff/jitter, maximum attempts and failure classification. Record side-effect IDs before dispatch where possible, and use provider idempotency capabilities when offered.

### Later: Kafka as an event transport

```mermaid
flowchart LR
  S[Application transaction] --> D[(PostgreSQL state)]
  S --> O[(Outbox)]
  O --> R[Relay]
  R --> K[Kafka]
  K --> C[Consumer with inbox dedup]
  C --> J[(Durable jobs)]
  J --> W[Workers]
  W --> D
```

Kafka provides event distribution and consumer-group scaling; it is not the authoritative workflow engine. External effects may be repeated even with Kafka's internal transaction capabilities. Use at-least-once delivery with idempotent processing. [20] The outbox relay can publish duplicates after a crash; consumers deduplicate by event ID and use domain-level operation keys. Acknowledge/commit offsets only after durable handoff. Do not execute an hour-long experiment in the polling loop.

| Topic/event family | Purpose | Suggested key |
|---|---|---|
| `campaign.lifecycle` | Started, paused, cancelled, completed | campaign ID |
| `agent.task.requested/completed` | Distributed specialist tasks (if needed) | task ID or campaign ID by ordering requirement |
| `experiment.requested` | Schedule execution | experiment ID |
| `experiment.lifecycle` | Running/completed/failed | experiment ID |
| `evaluation.completed` | Trigger promotion/memory | campaign ID |
| `knowledge.index.requested` | Update derived index | source or experiment ID |
| `artifact.created` | Artifact projection/cleanup | artifact ID |
| `dead-letter` | Exhausted non-retryable event cases | original event ID |

Partition ordering is per partition, not global across topics. Use schema versioning, retry policies, consumer lag monitoring, retention and secure broker connections. Keep artifacts/datasets in object storage; publish only references. For local development a single broker is enough for learning; production replication, availability and capacity require a separate plan.

### Failure scenarios

| Failure | Expected behavior |
|---|---|
| Worker crashes before sandbox creation | Reclaim expired lease after reconciliation |
| Provider creates sandbox but response is lost | Find by operation metadata if supported; otherwise quarantine uncertain state and cap spending |
| Worker crashes after result persisted but before checkpoint | Read existing result; resume graph without rerunning execution |
| Duplicate event | Inbox and domain operation keys prevent duplicate logical transition |
| OpenSearch unavailable | Store official results in PostgreSQL; retry derived indexing; report stale or unavailable search |
| LLM rate limit/provider outage | Bounded retry/backoff or approved alternate; no silent policy change |
| Budget exhausted | Stop new launches; settle in-flight jobs; reserve final verification capacity |
| Cancel during execution | Request termination, persist cleanup status, reconcile and settle |
| Evaluator fails | No promotion; retry trusted evaluation if allowed, classify failure |
| API restarts | Sessions and campaign records persist; SSE clients reconnect by cursor |

Temporal is not mandatory. Revisit only if operational evidence demonstrates a need for dedicated timers, cross-service orchestration or durable activity semantics beyond the chosen LangGraph/job architecture. If adopted, assign a single owner to the outer workflow and avoid two engines independently advancing one campaign.

## 15. API and event contracts

All external routes are versioned, authenticated and resource-authorized unless explicitly public. A same-origin BFF serves React. OpenAPI generated by FastAPI is a contract artifact, not a substitute for documenting authorization and failure behavior.

| Method/path | Purpose |
|---|---|
| `GET /auth/login` | Begin OIDC login |
| `GET /auth/callback` | Complete code exchange and session creation |
| `POST /auth/logout` | End application session with CSRF protection |
| `GET /api/v1/me` | Identity and workspace memberships |
| `POST /api/v1/projects` | Create project |
| `POST /api/v1/projects/{id}/sources` | Register authorized source |
| `POST /api/v1/projects/{id}/datasets` | Register dataset upload and validation |
| `POST /api/v1/projects/{id}/campaigns` | Create draft campaign |
| `POST /api/v1/campaigns/{id}/start` | Freeze inputs and enqueue, 202 |
| `POST /api/v1/campaigns/{id}/pause` | Request pause, 202 |
| `POST /api/v1/campaigns/{id}/resume` | Resume with authorization, 202 |
| `POST /api/v1/campaigns/{id}/cancel` | Request cancellation, 202 |
| `GET /api/v1/campaigns/{id}` | Current state and budget summary |
| `GET /api/v1/campaigns/{id}/agents` | Dynamic team and task summaries |
| `GET /api/v1/campaigns/{id}/experiments` | Paginated lineage and measurements |
| `GET /api/v1/campaigns/{id}/events` | SSE progress stream |
| `POST /api/v1/approvals/{id}/decision` | Approve/reject exact scoped action |
| `GET /api/v1/campaigns/{id}/report` | Final versioned report |
| `GET /api/v1/artifacts/{id}/download` | Authorized short-lived artifact access |
| `GET /health/live`, `GET /health/ready` | Liveness/readiness without exposing secrets |

Return `201` for synchronous creation, `202` for accepted long-running actions, `409` for conflicting lifecycle transitions, `422` for invalid typed payload, `429` for rate limits, and consistent authorization errors that avoid resource enumeration. Use idempotency keys scoped to actor/resource and request hash for mutations. Reject the same key with a different payload.

### Campaign creation example

```json
{
  "name": "RAG retrieval optimization",
  "objective": "Improve answer correctness",
  "baseline_config_id": "cfg-001",
  "evaluation_protocol_id": "protocol-001",
  "source_version_ids": ["srcv-001"],
  "metric": {"name": "answer_correctness", "direction": "maximize"},
  "constraints": {"max_p95_latency_ms": 2000, "max_cost_per_question_usd": 0.03},
  "budget": {"currency": "USD", "max_cost_usd": 10, "max_experiments": 20,
             "max_parallel_experiments": 2, "max_parallel_agents": 3}
}
```

Server validates bounds, calculates estimated feasibility, reserves baseline/final verification capacity and prevents post-start changes to the frozen protocol unless a new explicitly versioned campaign is created.

### Event envelope

```json
{
  "event_id": "evt-001",
  "event_type": "evaluation.completed",
  "schema_version": 1,
  "occurred_at": "2026-11-29T17:00:00Z",
  "workspace_id": "ws-001",
  "campaign_id": "camp-001",
  "experiment_id": "exp-012",
  "attempt_id": "attempt-012-01",
  "correlation_id": "corr-001",
  "causation_id": "evt-000",
  "trace_id": "trace-001",
  "payload": {"evaluation_id": "eval-012", "status": "eligible_for_confirmation"}
}
```

Internal events are not automatically authorized user-facing messages. The backend creates a sanitized, tenant-filtered event projection with a stable SSE cursor. Validate schemas, deduplicate events, support reconnect/replay within retention and re-fetch current state if a cursor expires. No secrets, source blobs or hidden labels in events.

## 16. Reporting and explainability

A dynamic Explanation Agent is a report generator, not an authority for results. It reads verified measurements, lineage, evidence, Git diffs, benchmark artifacts and failure records using scoped tools.

Report sections: original objective and constraints; baseline and benchmark; selected candidate and changes; all meaningful experiment outcomes; measured effect and uncertainty; resource and cost summary; supporting citations and artifact references; limitations and threats to validity; reproduction instructions; next steps and approval/export options.

Distinguish `measured`, `inferred`, `hypothesized` and `not verified` claims. Numbers should be rendered directly from official structured metrics rather than generated by the LLM. Check citations against accessible source versions; link code claims to commit/path/line ranges and measured claims to evaluation records. Explanations are evidence-backed rationales, not hidden model reasoning. Do not assert causality when several changes were made together. Reports can explicitly say no verified improvement, budget exhausted or verification incomplete.

## 17. Cost, caching and scaling

### Campaign cost accounting

```
Estimated cost = model inputs + model outputs + tool/model judge usage
               + embedding and reranking + sandbox/CPU/GPU time
               + storage, network and allocated platform overhead
```

Maintain rate-card versions, provider usage IDs, estimated vs actual charge, reservations and settlement. Use conservative estimates for tokens, tool calls and time, and atomically reserve budget before launching work. Reserve baseline and protected verification separately. Limit concurrent reservations and per-agent calls, provider max-output tokens, per-run time, compute quotas and maximum experiments. If remaining funds are insufficient, reduce scope or request user approval; never let agents change budget themselves. Delayed billing and provider granularity mean absolute dollar caps cannot be promised without validating provider-side enforcement.

Illustrative $10 campaign planning (not actual prices): reserve $2 for baseline/final verification, $2 for agent research, $1 for ingestion/retrieval, $4 for candidate execution/evaluation and $1 contingency. If observed costs exceed assumptions, stop new trials and revise the plan. Real budgets must be based on current selected provider rates and measured workload.

### Cache design

| Cache | Key / invalidation |
|---|---|
| Embeddings | Content hash + model/version + preprocessing |
| Retrieval | Query + workspace/project authorization + index version + retrieval parameters |
| Dependencies | Lockfile + platform + runtime version |
| Images/snapshots | Immutable image digest + approved build context |
| Dataset preparation | Dataset/split hash + transformation version |
| Experiment outcomes | Full reproducibility fingerprint; exclude intentional independent repeats |
| UI metadata | Short TTL + update-driven invalidation |
| Prompt prefixes | Provider-specific support, exact context and policy; no cross-tenant leak |

Redis is optional until latency/scale justifies it; use content-addressed object storage/local caches for large artifacts. Separate tenants and invalidate on permission changes. Do not cache stochastic confirmations as if they were fresh measurements. Do not reuse stale model outputs for new objectives.

### Scale and capacity

Measure queue depth, job wait time, CPU/RAM/disk and provider rate limits. Separate research/ingestion/evaluation/execution concurrency; cap overall active agents and sandboxes by workspace and global limits. Use fair scheduling and backpressure. Benchmarks need consistent resource conditions, so more concurrency does not automatically improve experiment throughput or reliability.

## 18. Cloud and deployment

### Local development

Recommended local services: FastAPI, research worker, execution/evaluation workers, PostgreSQL, OpenSearch single node, S3-compatible storage or local artifact adapter, React dev server, hosted LLM API and optional LangSmith tracing. Run Python and frontend directly when helpful; use Docker Compose for stateful dependencies. Enable authentication and network restrictions for any exposed OpenSearch instance; development shortcuts must not reach production. OpenSearch JVM/native/vector index overhead may exceed a small laptop's capacity; benchmark small corpora and tune memory or use a remote dev instance. No GPU required for the first RAG workflow.

### First hosted deployment

Use a small Linux CPU host or ECS container service for API and bounded trusted workers, persistent PostgreSQL, S3 and an appropriately sized OpenSearch deployment. Serve React with HTTPS and same-origin routing to BFF. Use a dedicated worker with durable jobs independent of browser requests. Keep isolated code execution off the application host. Establish backups, logging, private networking, least privilege and budget alerts. Choose single-node vs managed OpenSearch based on measured memory, availability and operational requirements; no current monthly quote is implied.

### Mature AWS topology

```mermaid
flowchart TD
  USER[Browser] --> DNS[Route 53 / CloudFront / WAF]
  DNS -->|Static assets| STATIC[Private S3 frontend via OAC]
  DNS -->|No cache auth API SSE| ALB[Application Load Balancer]
  COG[Cognito] <--> API
  subgraph VPC[Private application and data network]
    ALB --> API[FastAPI on ECS or EKS]
    API --> RDS[(RDS PostgreSQL)]
    RDS <--> RW[Research workers]
    RDS <--> IW[Ingestion workers]
    RDS <--> EW[Execution broker]
    RDS <--> EV[Trusted evaluation workers]
    RW --> OS[(OpenSearch Service)]
    IW --> OS
    API --> RC[(Optional ElastiCache)]
    RDS --> OUT[Outbox relay]
    OUT --> MSK[(Optional MSK Kafka)]
    MSK --> RW
    MSK --> EW
  end
  RW --> MODEL[Approved LLM APIs]
  EW --> E2B[Managed isolated sandbox provider]
  EW --> BATCH[Separate approved CPU/GPU batch environment]
  EV --> ART[(Private S3 artifacts and protected benchmarks)]
  EW --> ART
  API --> ART
  CI[GitHub Actions OIDC] --> ECR[ECR image registry]
  ECR --> API
  ECR --> RW
```

AWS service mapping: Route 53 DNS; CloudFront static distribution and routing; WAF web rules; ALB ingress; Cognito identity; ECS/EKS container hosting; ECR image registry; RDS PostgreSQL; OpenSearch Service search; MSK optional Kafka; ElastiCache optional Redis-compatible cache; S3 object storage; IAM and KMS permissions/encryption; Secrets Manager credentials; CloudWatch operational logs/metrics; AWS Batch optional CPU/GPU compute. EKS Pod Identity is for AWS service access, not arbitrary internal API auth. [18, 22]

Use private data subnets/security groups, appropriate endpoints and controlled outbound traffic; model and sandbox providers may need public egress, whose cost/security must be modeled. Separate benchmark storage from candidate artifact access. Use distinct IAM roles for each workload; do not expose node credentials to sandboxes. Configure CloudFront forwarding, no-cache policies and timeout behavior for auth callbacks/API/SSE; test long-lived streams and cookie forwarding.

### Kubernetes (later)

Deploy API and worker pools independently; use readiness/liveness probes, resource requests/limits, rolling deployments, PodDisruptionBudgets where appropriate, separate service accounts and network policies with a compatible enforcement layer. Consider HPA for API utilization and KEDA for queue-driven workers; preserve global spending caps even while autoscaling. Kubernetes Jobs are scheduling units, not sufficient hostile-code isolation. Use Terraform for AWS resources and Helm for Kubernetes workloads. Do not create EKS/MSK or permanent GPU nodes until measured needs justify the cost.

## 19. Security and privacy

### Threat model (initial STRIDE-style review)

| Threat | Control / acceptance test |
|---|---|
| Identity spoofing or session fixation | Verified OIDC, rotated sessions, CSRF protection, logout and expiry tests |
| Cross-tenant data access | Resource authorization, tenant-scoped DB/index/artifact access, negative tests for every API/tool |
| Prompt injection from code or papers | Treat content as data, typed tools, policy enforcement outside model, test malicious documents |
| Sandbox breakout | Reviewed isolated provider or hardened dedicated hosts; no host mounts/socket/admin credentials; security review before public code |
| SSRF and exfiltration | Default-deny egress, allowlisted downloads, block metadata/private destinations and verify redirects/DNS policy |
| Credential leakage | Secrets Manager, short-lived scoped credentials, redaction and rotation |
| Malicious files/archives | MIME/size/decompression limits, path traversal checks, safe parsers and quarantine |
| Evaluator manipulation | Protected runtime and hidden labels; no candidate-controlled scoring or unsafe deserialization |
| Supply-chain tampering | Pinned dependencies, vetted build images, SBOM, scans and signature/provenance checks |
| Cost and denial of service | Quotas, max concurrency, token/time caps, rate limits, resource reservation and termination |
| Forged events or stale workers | Service authentication, signed webhooks, deduplication, fencing and audit |
| Artifact tampering | Checksums, immutable versions, scoped signed downloads, verify provenance |
| Sensitive data in traces | Redact before export, default restricted tracing, tenant opt-out/conditional tracing [4] |
| Data retention/deletion failures | Inventory data in DB/index/cache/S3/external providers; test delete/export and restore |

### Security invariants

- Agents never grant their own permissions, increase budgets, change acceptance policy or access hidden final benchmark labels.
- Candidate environments have no production database access, unrestricted credentials, privileged Docker access or automatic production deployment authority.
- Every tool call is authorized using server-resolved tenant/campaign identity; input text cannot supply trustworthy identity claims.
- No unapproved transfer of private source code, datasets or sensitive documents to LLM, embedding, tracing or sandbox providers. Disclose external processing and retention; support provider restrictions.
- Sensitive operations such as expanding data access, spending, write permissions or publishing code require an explicit scoped approval. Record actor/action/scope/expiry and re-check on execution.
- Configure TLS, encryption at rest, restricted bucket policies, secret rotation, audit retention, backups and tested restores. Do not claim regulatory compliance before formal review.

Public arbitrary-code execution remains a **no-go** until isolation, abuse handling, network controls, tenant boundaries, incident response and provider data policies have been independently reviewed and tested. A vendor's isolation claim is not equivalent to a security certification of our application.

## 20. Observability, testing and CI/CD

### Observability responsibilities

| Signal | Tool | Examples |
|---|---|---|
| Agent/LLM traces | LangSmith | Model/provider, task ID, tool calls, retrieval quality, token counts, errors |
| Distributed telemetry | OpenTelemetry | Correlation across API, queue, worker, evaluator |
| Infrastructure metrics | Prometheus / CloudWatch | CPU, RAM, disk, queue age, job latency, failures, active sandboxes |
| Dashboards | Grafana | Campaign success, cost, usage, reliability |
| Logs | Structured JSON / CloudWatch, optional Loki | Lifecycle events and sanitized failure context |
| Experiment evidence | PostgreSQL + S3, optional MLflow | Official metrics, artifacts, reproducibility manifest |

Propagate workspace/campaign/task/agent/experiment/attempt/trace IDs but avoid high-cardinality IDs as Prometheus labels. Do not export raw credentials, private code, hidden test content or full prompts by default. LangSmith supports masking and conditional tracing; enforce privacy before data leaves the application. [4] Monitoring is not the authoritative audit ledger. Define alert ownership and service objectives before launch.

### Test matrix

| Layer | Tests |
|---|---|
| Unit | Pydantic validation, metric formulas, policy/budget arithmetic, dedup, state transitions |
| Integration | PostgreSQL migrations/transactions, queue claims, OpenSearch mappings/retrieval, storage |
| Contract | REST/OpenAPI, events, provider adapters, tool inputs/results |
| Agent | Structured outputs, task delegation, tool permissions, malformed output, loop/agent caps |
| Retrieval | Labeled query recall, symbol search, version correctness, permission filtering |
| Evaluation | Known-answer benchmarks, independent scores, leakage/reward hacking, invalid/NaN handling |
| Sandbox | CPU/RAM/disk/time limits, cleanup, restricted network and credentials; controlled security tests |
| Auth | Callback state/nonce/PKCE, token type/audience, CSRF, session expiry, tenant access |
| Recovery | Kill worker after launch, duplicate events, provider uncertainty, outbox retry, checkpoint resume |
| Load | API p95, SSE reconnect, queue saturation, index memory, concurrent campaigns |
| Cost | Concurrent reservations, duplicate settlements, delayed billing, cancellation and quota boundaries |
| End-to-end | Sign in → project → benchmark → campaign → verified report; no-improvement path |
| Operations | Backup/restore, migration compatibility, deployment rollback and incident runbooks |

Use deterministic stubs for most unit/integration tests, recorded fixtures where permitted, and bounded live-model tests for semantic behavior. Agent quality tests should not rely on exact response text when a structured outcome can be verified.

### CI/CD

```mermaid
flowchart LR
  P[PR] --> L[Lint and typecheck]
  L --> U[Unit and contract tests]
  U --> I[Integration and agent regression tests]
  I --> S[Secret dependency image scans]
  S --> B[Build immutable image and SBOM]
  B --> R[ECR]
  R --> ST[Staging deploy and migration]
  ST --> E[E2E and smoke tests]
  E --> A[Human release approval]
  A --> PR[Production deploy]
  PR --> M[Monitor and rollback if necessary]
```

Use GitHub Actions OIDC federation for AWS deployments instead of long-lived AWS access keys. Pin actions and dependency versions. Keep dev/staging/prod secrets and data separated. Use backwards-compatible expand/contract DB migrations; application rollback alone does not reverse destructive schema changes. Promote the same tested image digest. Track releases and graph/prompt versions so in-flight campaigns can continue compatibly or be safely migrated.

## 21. End-to-end example

**Illustrative campaign:** A developer supplies documents, a baseline RAG configuration and a frozen question/answer benchmark. Objective: maximize answer correctness; p95 latency <= 2,000 ms; cost/question <= $0.03; campaign budget $10, maximum 20 experiments, 2 parallel experiments. No measured benchmark was actually run.

```mermaid
sequenceDiagram
  participant U as User/React
  participant A as FastAPI BFF
  participant P as PostgreSQL
  participant G as LangGraph worker
  participant O as OpenSearch
  participant X as Execution worker
  participant E as Independent evaluator
  U->>A: Create project and upload benchmark
  A->>P: Persist sources and ingestion jobs
  P-->>O: Index through ingestion worker
  U->>A: Start bounded campaign
  A->>P: Freeze versions and enqueue
  A-->>U: 202 and campaign ID
  G->>P: Claim campaign
  G->>E: Baseline job via durable scheduler
  E->>P: Persist baseline
  G->>O: Retrieve relevant evidence
  G->>G: Create bounded specialist team
  loop Until stopping condition
    G->>P: Reserve budget and create candidate job
    P-->>X: Claim execution job
    X->>P: Persist output references
    E->>P: Score candidate independently
    G->>P: Read scores and update eligible winner
    P-->>O: Update memory via outbox/indexer
    A-->>U: SSE progress from event records
  end
  G->>E: Confirm and protected final verification
  E->>P: Official final result
  G->>P: Save evidence-backed report
  U->>A: Fetch report
  A-->>U: Verified outcome and artifacts
```

Logical interactions are shown; long-running steps use durable jobs, not direct blocking calls. Dynamic agents might include a retrieval specialist, prompt specialist and benchmark-analysis specialist. They can change the team based on findings without granting new permissions.

| Candidate | Change | Validation correctness | p95 latency | Decision |
|---|---|---:|---:|---|
| Baseline | 512-token chunks, vector top-5 | 0.62 | 950 ms | Baseline |
| E1 | Smaller chunks | 0.65 | 920 ms | Eligible for confirmation |
| E2 | Hybrid retrieval | 0.71 | 1,150 ms | Eligible for confirmation |
| E3 | Hybrid + reranking | 0.79 | 1,600 ms | Best observed eligible if all other checks pass |
| E4 | Larger top-k | 0.82 | 2,550 ms | Rejected: latency limit |

Do not call E3 a verified winner until independent repeat tests, cost/correctness checks and protected final holdout pass. The agent records E4's failure so it can avoid repeating similar proposals. The explanation agent uses actual measurements and evidence, not invented metrics. An alternative software campaign can use the same parent graph with an API benchmark adapter and hardened candidate execution once that feature is enabled.

## 22. Repository structure

Proposed modular monorepo, create modules incrementally. Python package boundaries and dependency groups should be explicit; avoid circular imports and separate trusted evaluator dependencies from candidate execution dependencies.

```text
Recursion/
├── apps/
│   ├── web/                       # React, TypeScript
│   └── api/                       # FastAPI, BFF, REST, SSE
├── workers/
│   ├── research/
│   ├── ingestion/
│   ├── execution/
│   ├── evaluation/
│   └── reconciliation/
├── packages/
│   ├── domain/                    # entities, value objects, contracts
│   ├── agents/                    # factory, supervisor, registry, tasks
│   ├── orchestration/             # graphs, nodes, state, checkpointing
│   ├── intelligence/              # model gateway, prompts, tools, MCP
│   ├── knowledge/                 # parsing, embeddings, OpenSearch, RAG
│   ├── memory/                    # structured findings and retrieval
│   ├── optimization/              # hypotheses, Optuna, candidate policies
│   ├── execution/                 # scheduler, Git, provider adapters
│   ├── evaluation/                # protected benchmark protocol, metrics
│   ├── reporting/
│   ├── persistence/
│   ├── messaging/
│   ├── artifacts/
│   ├── security/
│   ├── budgeting/
│   └── telemetry/
├── benchmarks/                    # dev fixtures only; no secret holdout
├── migrations/
├── tests/{unit,integration,contract,agent_evals,security,e2e}/
├── infrastructure/{docker,terraform,kubernetes,helm}/
├── docs/{product,architecture,ai,data,contracts,security,quality,adr}/
├── .github/workflows/
├── compose.yaml
├── pyproject.toml
├── uv.lock
├── .env.example                    # placeholders only
└── README.md
```

Keep reusable domain policies independent of FastAPI and provider SDKs. External adapters depend on domain interfaces, not the reverse. Evaluator and sandbox broker have explicit deployment/credential boundaries. Do not expose the full monorepo to a customer sandbox; export only the authorized candidate snapshot and workload inputs.

## 23. Pre-production plan and launch gates

### Required pre-production deliverables

| Order | Work | Output / completion gate |
|---|---|---|
| 1 | Product discovery | Vision, target users, problem statement, test demand and first use case |
| 2 | Competitive research | Current competitor features, pricing and gaps, distinguish evidence from speculation |
| 3 | PRD and scope | Functional/non-functional requirements, V1 exclusions, user journeys and measurable acceptance |
| 4 | Feasibility | Disposable spikes for LangGraph recovery, dynamic fan-out, OpenSearch memory/filtering and evaluation costs |
| 5 | HLD | Context, components, trust boundaries, deployment and data-flow diagrams |
| 6 | Critical LLD | Agent Factory, task/graph state machine, resource scheduler, budget, evaluation, persistence contracts |
| 7 | Data design | ERD, migrations, OpenSearch mappings, versioning, retention and deletion |
| 8 | AI/RAG design | Tool registry, context budgets, routing, memory, prompts and evaluation dataset |
| 9 | Contracts | OpenAPI, event schemas, error model, provider interfaces, idempotency |
| 10 | UX | Figma wireframes, research studio/live campaign/report flows and design system |
| 11 | Security | STRIDE threat model, role matrix, sandbox review, data processing policy, auth session design |
| 12 | Infrastructure | Local and first hosted architecture, AWS cost model, IAM, networking, deployment plan |
| 13 | Testing and operations | Test matrix, SLO proposals, incident/backup/restore procedures, release checklist |
| 14 | Project planning | ADRs, prioritized backlog, dependencies, milestone gates |

This document consolidates the draft HLD and major LLD decisions. It does not replace a validated PRD, final migrations, executable OpenAPI, tested infrastructure, formal threat assessment or Figma prototype.

### Engineering milestones

| Milestone | Measurable exit criteria (proposed) |
|---|---|
| M0 — local loop | Fixed benchmark; baseline reproduced; one typed mutation; independent score; no-improvement outcome handled |
| M1 — dynamic agents | Supervisor creates task-specific agents from validated specs; bounded parallel fan-out; blocked unauthorized tools; task results merge correctly |
| M2 — knowledge | OpenSearch lexical/vector retrieval; tenant/commit filtering; incremental indexing and citation quality tests |
| M3 — application | Cognito login, BFF sessions, project isolation, campaign controls, progress stream, reports and durable job recovery |
| M4 — evaluation and cost | Confirmations/holdout inaccessible to optimizer; concurrent budget reservations and cancellation tested; reproducibility manifest generated |
| M5 — hosted controlled MVP | HTTPS, backups/restore, deployment pipeline, provider cost measurements, telemetry privacy, pilot users and usability validation |
| M6 — private code pilot | Hardened sandbox, network/credential isolation, source versioning, patch validation, cleanup and separate evaluator tested |
| M7 — scale | Kafka/Redis/Kubernetes introduced only with demonstrated need; load/recovery tests and cost justification |

### Proposed quantitative acceptance targets to ratify

- All cross-tenant access tests and protected-evaluator denial tests pass; no known critical isolation/auth issues at launch.
- At least one end-to-end campaign can resume after a controlled worker crash without duplicate logical promotion or duplicate accounting; uncertain provider effects are reconciled.
- Every verified report includes official metrics, benchmark/version references and reproducibility manifest; no fabricated improvement when benchmark fails.
- Dynamic agent count, tool calls, depth and parallelism remain within configured caps under malformed and adversarial proposals.
- Local/hosted capacity, API response times, index quality, campaign duration and target cost are measured before setting production SLOs. No invented throughput or cloud budget commitments.

### First concrete build (after scope/feasibility approval)

Create a tiny Python RAG project with an approved document set, fixed evaluation split, typed baseline configuration and evaluator. Build the LangGraph parent graph and an Agent Factory that can create a bounded retrieval specialist. Run one permitted configuration change and save actual metrics to PostgreSQL. Then add OpenSearch retrieval and compare with the baseline under identical evaluation rules. Make the entire workflow recoverable before building many UI pages or provisioning Kubernetes.

## 24. Architecture decision records and open questions

| ADR | Decision | Status |
|---|---|---|
| 001 | Python/FastAPI modular backend + separate workers | Proposed baseline |
| 002 | LangChain for LLM and tool integration | User selected |
| 003 | LangGraph fixed parent graph + reusable dynamic dispatch | User selected framework; implementation proposed |
| 004 | LangSmith for AI tracing and evaluation support | User selected |
| 005 | OpenSearch for vector, lexical and hybrid retrieval | User selected |
| 006 | PostgreSQL source of truth, derived OpenSearch indexes | Proposed baseline |
| 007 | Dynamic agents in V1 with bounded factory and approved tool registry | User selected |
| 008 | Independent evaluator and protected holdout | Proposed baseline |
| 009 | CPU-first; hosted models; optional on-demand GPU | Proposed baseline |
| 010 | Controlled configuration MVP; gated private code pilot | Recommendation, confirm scope |
| 011 | PostgreSQL jobs first, Kafka later, Temporal optional | Recommendation |
| 012 | Cognito confidential BFF + PKCE + opaque cookie | Proposed concrete auth design |
| 013 | E2B managed pilot; Firecracker later | Candidate providers; feasibility required |
| 014 | AWS deployment, gradual ECS/EKS adoption | Recommendation |
| 015 | S3/Git versioned evidence and candidate lineage | Proposed baseline |
| 016 | Human approval for increased budget and publication/deployment | Proposed baseline |

### Unresolved decisions and experiments

| Question | Why it matters / action |
|---|---|
| First paying user and first supported domain | Validate whether RAG-first or code-performance pilot provides the clearest value; product decision required |
| Model providers and routing | Evaluate structured output, coding ability, retention, cost, latency and region; no provider selected yet |
| Embedding and reranker | Measure retrieval quality and RAM; determine exact dimensions, license and version |
| OpenSearch deployment | Benchmark local heap/native memory, shard sizing and managed feature/version compatibility |
| Cognito implementation | Configure app client, domain, federation/MFA, token lifetimes, session expiry and logout; test BFF |
| Benchmark design | Determine datasets, sample size, judge calibration, practical improvement threshold and holdout protection |
| Sandbox provider | Verify isolation, egress, GPU availability if needed, artifact retention, region, operation reconciliation and price |
| Budget guarantees | Verify provider metering delays, quotas, minimum billing increments and cancellation behavior |
| Parallelism | Measure worker capacity and external limits; test reducer merge and duplicate resume scenarios |
| Kafka/Temporal/Redis | Add only when evidence supports complexity; decide broker auth, event partitioning and workflow ownership then |
| Cloud cost | Select region and workload, calculate current rates, idle costs, network/egress, storage and provider charges |
| Data governance | Define tenant isolation, deletion/retention, user rights, external processing policy and licensing |
| Name and business model | Product branding, open source vs hosted/self-hosted plans and pricing remain open |

## 25. Verification sources

Official documentation was consulted on November 29, 2026 for the principal architectural capabilities. The sources below support technology capabilities, not the full proposed implementation or compatibility of every version. All examples, architecture diagrams and design thresholds in this document are original proposed designs unless stated otherwise.

1. [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api) — state, reducers, dynamic `Send` dispatch, nodes and replay considerations.
2. [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence) — workflow checkpoints and stores; [checkpointers](https://github.com/langchain-ai/docs/blob/main/src/oss/langgraph/checkpointers.mdx) — thread IDs and PostgreSQL-backed persistence.
3. [LangGraph subgraphs](https://github.com/langchain-ai/docs/blob/main/src/oss/langgraph/use-subgraphs.mdx) — invocation-level state and persistence boundaries.
4. [LangSmith trace privacy](https://docs.langchain.com/langsmith/mask-inputs-outputs) — redaction, hiding input/output, conditional tracing.
5. [OpenSearch hybrid search](https://docs.opensearch.org/latest/vector-search/ai-search/hybrid-search/index/) — hybrid ranking options.
6. [OpenSearch reciprocal rank fusion](https://docs.opensearch.org/latest/vector-search/ai-search/hybrid-search/rrf/) — rank-based merging and tuning.
7. [OpenSearch efficient k-NN filtering](https://docs.opensearch.org/latest/vector-search/filter-search-knn/efficient-knn-filtering/) — filter/engine/version considerations.
8. [OpenSearch hybrid query](https://docs.opensearch.org/latest/query-dsl/compound/hybrid/) — query structure and filters; verify against deployment version.
9. [Docker resource constraints](https://docs.docker.com/engine/containers/resource_constraints) — CPU/memory controls and default unconstrained behavior.
10. [Docker Engine security](https://docs.docker.com/engine/security/) — container isolation and host/daemon risk considerations.
11. [E2B security](https://e2b.dev/security), [E2B Python SDK implementation](https://github.com/e2b-dev/E2B/blob/main/packages/python-sdk/e2b/sandbox_sync/main.py) — vendor-described VM isolation, lifecycle and internet-access options; review service contract before adoption.
12. [Firecracker getting started](https://github.com/firecracker-microvm/firecracker/blob/main/docs/getting-started.md), [production host setup](https://github.com/firecracker-microvm/firecracker/blob/main/docs/prod-host-setup.md) — KVM and production hardening prerequisites.
13. [IETF RFC 10017 — OAuth 2.0 for Browser-Based Applications](https://www.rfc-editor.org/rfc/rfc10017.html) — BFF pattern, confidential client, cookie sessions and CSRF protection.
14. [Cognito authorization endpoint](https://docs.aws.amazon.com/cognito/latest/developerguide/authorization-endpoint.html) — authorization code, state/nonce and request options.
15. [Cognito PKCE](https://docs.aws.amazon.com/cognito/latest/developerguide/using-pkce-in-authorization-code.html), [token endpoint](https://docs.aws.amazon.com/cognito/latest/developerguide/token-endpoint.html) — code exchange, token and refresh behavior.
16. [Cognito JWT verification](https://docs.aws.amazon.com/cognito/latest/developerguide/amazon-cognito-user-pools-using-tokens-verifying-a-jwt.html) — signature/claim checks and ID/access token differences.
17. [GitHub App installation access tokens](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app) — permission scoping and expiration.
18. [EKS Pod Identity](https://docs.aws.amazon.com/eks/latest/userguide/pod-identities.html) — AWS credentials for workloads.
19. [PostgreSQL SELECT](https://www.postgresql.org/docs/current/sql-select.html) — row locking and `SKIP LOCKED` for queue-like access.
20. [Apache Kafka documentation](https://kafka.apache.org/documentation/) and [delivery design background](https://kafka.apache.org/08/design/design/) — delivery and destination idempotency; use the chosen Kafka version's docs for concrete configuration (the design background link is historical).
21. [Optuna ask/tell](https://optuna.readthedocs.io/en/stable/tutorial/20_recipes/009_ask_and_tell.html) — separating trial selection from execution.
22. [AWS Batch GPU jobs](https://docs.aws.amazon.com/batch/latest/userguide/gpu-jobs.html), [managed EC2 compute environment](https://docs.aws.amazon.com/batch/latest/userguide/create-compute-environment-managed-ec2.html) — optional compute resources.
23. [LangSmith evaluation concepts](https://github.com/langchain-ai/docs/blob/main/src/langsmith/evaluation-concepts.mdx) — AI evaluation roles and dataset/run concepts.

Additional implementation resources (not individually re-verified in this review): [FastAPI](https://fastapi.tiangolo.com/), [LangChain](https://docs.langchain.com/), [OpenTelemetry](https://opentelemetry.io/), [Kubernetes](https://kubernetes.io/), [Terraform](https://developer.hashicorp.com/terraform), [Tree-sitter](https://tree-sitter.github.io/tree-sitter/), [Docling](https://github.com/docling-project/docling), [scikit-learn](https://scikit-learn.org/), [PyTorch](https://pytorch.org/), [MLflow](https://mlflow.org/), [Model Context Protocol](https://modelcontextprotocol.io/).

Original technical guide, especially sections 5–22 and 25–30. It contains reference product research and the earlier proposed pgvector/ADK architecture; use this revision for our selected stack. The original guide's company research is not re-audited here.

---

**Final recommendation:** Build the smallest reliable CPU-first research loop, with dynamic agents as a first-class feature and independent evaluation as a non-negotiable boundary. Keep OpenSearch, PostgreSQL, LangGraph and LangSmith responsibilities distinct. Add distributed infrastructure only when validated product and operational requirements justify it. The next formal activity is product discovery/PRD and feasibility validation, not deployment of the entire target architecture.
