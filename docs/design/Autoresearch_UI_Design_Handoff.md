# Autoresearch — Design engineering handoff

**Scope:** V1 retrieval optimization; design iteration 4. **Status:** working client-side prototype, not production UI. The goal is a premium research environment whose primary task is discovering and verifying improvements. A 9.5/10 subjective goal is not a demonstrated result; user studies and implementation validation remain required.

## 1. Source of truth and decisions

The engineering reference remains `Autoresearch_V1_Feature_and_Codebase_Specification.md` (especially §§4, 5, 9, 10, 11 and 12), `Autoresearch_V1_Implementation_Plan.md`, the master architecture and the physical data architecture. Reviewed the actual feature and implementation Markdown files. No source code or GitHub repo was modified. Docker-first, LangChain, LangGraph, OpenSearch, PostgreSQL and independent evaluation are unchanged. No AWS provisioning. The prototype uses native HTML/CSS/JS for portability; production retains React/TypeScript/Vite, shadcn/ui, Tailwind, TanStack Query, generated API client, React Flow and chart library where useful. No general-purpose arbitrary code execution, terminal, deployment, or editable evaluator in V1. Research journal, command palette, first-run demo and theme toggle are UI proposals; cross-project queries and reusable drafts need explicit backend contracts or client-side composition of existing endpoints.

## 2. Research-backed design choices

- [UI Skills — Baseline UI](https://www.ui-skills.com/skills/ibelick/baseline-ui) and [audit AI design slop](https://www.ui-skills.com/skills/mengto/audit-ai-design-slop): meaningful visual hierarchy, remove ornamental clutter, use a coherent type/spacing system, audit observable problems rather than equating all cards or dark themes with bad design.
- [NN/g empty states](https://www.nngroup.com/articles/empty-state-interface-design/): first-run screens explain value, provide an achievable first action and a clearly labeled sample.
- [Linear projects](https://linear.app/docs/projects), [search](https://linear.app/docs/search), [display options](https://linear.app/docs/display-options): project scope, command access, durable working context.
- [Microsoft responsible AI for agents](https://learn.microsoft.com/en-us/agents/design-guidelines/responsible-ai): expose capabilities, limitations, user oversight and recovery.
- [WCAG 2.2](https://www.w3.org/TR/WCAG22/), [focus visible](https://www.w3.org/WAI/WCAG22/Understanding/focus-visible): semantic controls, text contrast, focus visibility, keyboard access, non-color-only statuses and responsive reflow. The selected contrast checks are not full compliance certification.

These references support design principles, not actual Autoresearch customer preferences or retention claims. Do not install third-party skills automatically. Evaluate their guidance against the project's needs.

## 3. Experience architecture

A user follows: discover → prepare inputs → freeze evaluation → define limits → launch → investigate → verify → retain evidence → return. An active run must never rely on an open browser. Do not make users watch agent animations to receive results. Provide safe actionable updates, not a feed of private model thought. Keep settings for operators separate from research context. The demo starts with a populated sample to show the core value; first-time experience is available explicitly and is the real proposed production default for a new user.

Workspace routes: Home, Inbox, Projects, Research journal, Settings. Within a project: Knowledge (sources/corpora/search), Benchmarks (dataset splits/protocol), Campaigns (new draft, live notebook), Reports. Within campaign: Research, Experiments, Agents, Findings, Report. The project and campaign IDs must be preserved in URL and query keys, never inferred from labels. Project selector in the prototype switches labels and uses shared fixture data; production must fully scope requests and state. Replace fixture account identity with session response. Mobile: sidebar becomes a dismissible drawer; inspector stacks below content; use an accessible table as an alternative to visual charts. Preserve history, filters and focus on navigation in production. At smaller widths, tables may scroll inside their own container, not the whole document.

## 4. Design tokens and component conventions

Tokens are the actual CSS custom properties at the top of `index.html`. Use semantic rather than literal colors. Dark: background #111413, rail #181c1a, panel #1b211e, raised #252d28, border #303a33, control #728078, primary text #eef1e9, secondary #b0bcb2, subtle #98a69c, active brand #d1ef83, positive #80d9a4, warning #f0c587, failure #ffa79f, info #a9c8ff. Light: warm paper canvas #f5f5ef, rail #eaece4, panel #fffefa, primary text #222c24, brand #3c691a. All selected contrast pairs and thresholds are recorded in `contrast-results.json`.

Brand active/selected color must not signify scientific success. A rejected candidate uses failure text and explicit outcome. Verified green is reserved for a confirmed positive outcome or completed technical operation clearly labeled. Neutral labels distinguish baseline and development-only data. Destructive confirmation uses failure styling and specific consequences. Keep charts neutral with a single meaningful accent; no glow, glass, fake terminal animation, or filler illustrations. The onboarding visual is a conceptual path and has no quantitative axis.

Typography: system sans with Inter if installed; mono stack for IDs, elapsed time and metric cells. Use tabular numbers for values. Headline 29px desktop / 25px small, 40–60px onboarding hero, 48–54px focal metric, 15–18px section headings, 13–14px body, 12px supporting labels, 11px compact technical labels. Use the 4/8/12/16/20/24/32 rhythm. Buttons 36–40px, corners 6–10px, controls have distinguishable boundaries and 2px focus outlines. Avoid all-uppercase body labels. Native controls remain labelled; production use accessible Radix/shadcn equivalents where appropriate. Never add custom tooltips as the sole accessible label.

Layout: persistent sidebar approximately 220px, 56px header, flexible center and 326px inspector at desktop. At 1150px rail and inspector shrink; below 960px inspector stacks; below 700px rail becomes drawer. In production add a keyboard-accessible resizable inspector only after validating overflow and focus behavior, and remember preferences without recording research data. Do not add dead controls. The prototype's menu and dialogs are functional, but full keyboard trap/restoration and screen-reader behavior require additional manual testing. Reduced-motion media query removes transitions. Motion should signal an action, not idle visual decoration.

## 5. Screen-by-screen feature contract

| View | Primary action and information | Planned backend binding | Important states |
|---|---|---|---|
| Login | Redirect through local IdP; no local password form | `/auth/login`, `/auth/callback`, `/api/v1/users/me`, `/api/v1/auth/csrf`, `/auth/logout` | signed out, restoring, expired, callback error, forbidden |
| First-run home | Explore a read-only sample or create project | workspaces/project list/create; local static sample requires no API mutation | empty, server unavailable, session expired |
| Returning home | Resume active project, read outcome, open approval | workspace projects and scoped campaign snapshots; aggregate only authorized data | no active campaign, multiple active, approval pending, failed, completed |
| Projects | List/create/select; archive only when allowed | `/api/v1/workspaces/{w}/projects`, scoped `P`, PATCH `P` | empty, loading, archive conflict, validation, pagination |
| Knowledge | Upload supported source, show status, select ready source versions, freeze corpus, search | `P/sources`, versions, `P/corpora`, `P/knowledge/search` | pending/indexing/ready/failed, oversized/invalid upload, no ready versions, no hits |
| Benchmarks | Import JSONL, show split summaries, freeze protocol | `P/datasets`, version summaries, `P/protocols` | pending/invalid/validated, mismatch corpus, duplicate IDs, split leak rejected |
| Setup | Inputs → objective → limits → review → start | `POST P/campaigns`, `POST C/start`, ETag + idempotency | input missing, invalid config, budget insufficient, draft, stale version, denied role |
| Notebook | Best eligible development trajectory, ledger, phase, budget, events | `GET C`, `GET C/events`, experiments, budget | baseline pending, running, pausing, paused, finalizing, cancelling, failed, cancelled, completed, disconnected |
| Experiments | Select 2–4 runs, inspect quality/latency, config diff, attempts | `C/experiments`, individual run, attempts, non-holdout evaluations | baseline only, missing metrics, rejected, eligible, empty filter, export |
| Agents | Task map plus table and inspector | `C/agents`, tasks, hypotheses and findings | no agents yet, queued/running/completed/failed, denied or exhausted tool call |
| Findings | Distinguish development observation/rejected hypothesis/verified finding | `C/findings`, scoped evidence and artifact IDs | no findings, stale evidence reference, unavailable resource |
| Inbox | Approve/deny exact budget request | `C/approvals`, `C/approvals/{a}/decision` | pending, expired, consumed, denied, stale version, viewer/developer forbidden |
| Report | Published evidence, manifest and limitation | `C/report`, `/download`, `P/artifacts/{id}/download` | pending 409, verified, no improvement, inconclusive, publication retry |
| Settings | Role and membership, session, appearance | members endpoints, users/me, logout; UI preference local | last owner protection, forbidden, expired, sign out |

`P` = `/api/v1/workspaces/{workspace_id}/projects/{project_id}`; `C` = `P/campaigns/{campaign_id}`. Use generated types from FastAPI OpenAPI, not separately maintained route definitions. Journal/workspace inbox are views composed from authorized existing endpoints; if server aggregation becomes necessary, propose a reviewed contract. The prototype intentionally omits real membership mutation, full source version history, real protocol editor, archive UI, true data isolation, upload/benchmark parsing and identity provider integration; implement from the specification. Never surface controls for unavailable features without a meaningful state or explanation.

## 6. Interaction rules and edge cases

**Charts:** steps represent the running best eligible score (not interpolation or prediction); each measured candidate point retains its actual recall. Rejected points are hollow and labeled; constraint chart uses actual numeric coordinates and a 100 ms sample boundary. Fixed Recall@10 cutoff. Use actual protocol values in production, no magic 100 ms constant. Accessible point names, table counterpart, keyboard selection, tooltips and selected row. For many runs use scalable axis tick density, zoom/pan if justified and precise tooltips; the demo uses a small synthetic fixture. No points or invented progress for unknown metrics. Show gap/missing result, not zero. Don't present development observations as final outcomes. Report selection must be immutable after final holdout admission.

**Budget:** integer minor units in the demo; backend uses integer USD micros. Format only for display. Available = max(0, cap − spent − reserved); show uncertain usage separately if provider settlement pending. Budget is an authorization cap, not a guaranteed estimate. Protect final verification capacity. Do not let UI set authoritative spend. Server reservations and enforcement required. Approval dialog repeats exact scope and digest; no global approval or implied authority. Block duplicate decisions and reauthorize server-side. Show stale/expired requests and refresh; do not automatically approve. The approval example is a distinct sample campaign and does not alter live demo spending.

**Campaign control:** pause is cooperative drain; show pausing then paused. Resume only from paused. Stop (cancel API) asks for confirmation and preserves completed evidence; cancelling is not cancelled. Terminal campaigns cannot resume. In finalizing reject cancellation/pausing according to sealed verification policy. On disconnect show last-confirmed status and disable potentially stale mutations until snapshot reconciliation. Use same-origin SSE with sequence cursor, dedupe/replay, gap reset, reconnection and snapshot fetch. Close streams on scope change or logout. In demo no external worker, timer only models short settlement; advance stage is explicit, not fabricated live research.

**Setup:** stateful guided configuration, advanced baseline settings, fixed evaluation cutoff, registered configs only. Validate chunk size 128–2048, overlap 0–256 and less than chunk, hybrid requires RRF k within supported bounds. These are proposed backend bounds. Validate candidate/budget constraints server-side as well. Do not change primary metric under a frozen protocol; latency-first optimization requires validated new protocol support. Demo uses recall-first and offers latency trade-off exploration only. Draft saved in memory, not durable. Review before any real spend. Make actual constraints and final verification reserve visible. Distinguish loading, validation, network failure, stale draft and queued response.

**Authentication & security:** BFF opaque HttpOnly Secure cookie; server-side OAuth tokens, PKCE/state/nonce, JWT/JWKS validation, CSRF on unsafe methods. Never localStorage tokens. In UI never pretend role buttons enforce access; server reauthorization and tenant isolation are mandatory. Session expiration clears cached scoped resources. Server-generated idempotency keys for retries and If-Match for commands; stable keys per user action, not per retry. Use RFC 9457 problem details, safe user-facing errors, request ID and no secrets. No browser access to holdout text/labels, private chain-of-thought, unrestricted tool execution, raw vault links or model keys. No actual secrets accepted in the prototype.

## 7. Implementation plan for Codex

1. Inspect repository and actual OpenAPI; confirm the existing project structure before changes. Keep backend modules, database schema and technology choices untouched. Add the UI reference to `docs/design/`, not as a duplicate deployable app.
2. Extract theme and tokens into CSS variables/Tailwind theme. Implement UI primitives (Button, Input, Select, Status, Dialog, Tabs, Table, FocusRing, EmptyState, Notice, ErrorBoundary, Skeleton). Use icon library consistently and avoid hand-drawn icon mismatch. Establish Storybook or lightweight component demo only if beneficial; no new dependency without need.
3. Build shell (workspace nav, project scope, breadcrumb, mobile drawer, command dialog, theme), query client, API client, generated types, role/session gate. Implement first-run and return states.
4. Connect source upload, version selection, benchmark import, protocol freeze and setup. Implement field-specific errors; preserve drafts. Implement idempotency and optimistic state only when safe. Never show success before authoritative response.
5. Implement campaign snapshot + event stream; build chart, ledger, current phase, budget, inspector, explicit commands. Use real run IDs, event timestamps, resource units and metric data. Keep inspector selection on events; avoid tearing or focus loss when updates arrive. Preserve scroll when new rows arrive; offer new-events indicator rather than auto-jump.
6. Implement agent map and table, experiment comparison, finding inspection, owner approval, report publishing/download, member admin. Respect API scope and permission boundaries. Use safe text/Markdown renderer.
7. Test via Vitest/React Testing Library, Playwright, axe or equivalent, integration environment with actual Docker services; include contrast, keyboard, screen reader, reduced motion, zoom, 320px to ultrawide, failure/empty/loading, slow/offline, expired session, stale mutation, tenant isolation and protected data tests. Test thousands of ledger rows and long filenames. Verify no sensitive data in analytics, URL, traces or export. Do not mark backend gates complete based on the prototype.

Suggested component tree: `AppShell`, `WorkspaceNavigation`, `ProjectScope`, `CommandPalette`, `ResearchSetup`, `ResearchBrief`, `CampaignHeader`, `CampaignStateNotice`, `ResearchTrajectory`, `ExperimentLedger`, `EvidenceInspector`, `BudgetCommitment`, `ActivityTimeline`, `AgentDependencyGraph`, `AgentTaskTable`, `ApprovalDecision`, `PublishedReport`, `ReproducibilityManifest`, `SessionBoundary`.

## 8. Test evidence and limits

Playwright executed the exact self-contained HTML in Chromium using `set_content`. 12 workflow checks, 45 route/viewport reflow checks (15 routes at 1440, 1024 and 390px), and one uncaught browser-error check passed. Selected token contrast: 20/20 passed. Details in JSON reports. Screenshots are actual browser renders. The test is not exhaustive, does not prove cross-browser accessibility, does not connect a backend, and does not test actual authentication or security. Manual review caught an overflow from a broad SVG selector, incorrect focus handling, missing new-campaign navigation, and small mobile chart labels; corrected and reran checks. The diagram and report numbers are synthetic.

### Release quality gates

- User can explain value in the first screen and reach meaningful sample evidence without spending.
- New user can set up a real project with a valid benchmark and understand cost and constraints without expert help.
- Agent activity is honest, specific and actionable; no hidden reasoning or fictitious progress.
- All status transitions match server contracts; no stale or duplicated mutation; destructive actions confirmed.
- Users can correctly identify eligible vs rejected vs final verified results and reproduce a result with a manifest.
- Responsive and accessible under keyboard, screen reader, reduced motion, zoom and common browsers; no unreadable charts or clipped controls.
- Validate with 6–8 representative engineers in a qualitative first round, then iterate. Record task completion, errors, time, confidence, and second-campaign intent. Subsequent real usage should measure meaningful research completion and return visits, not time spent staring at the app.

The remaining work is production integration, missing full feature CRUD and state coverage, real API error paths, cross-browser and accessibility audits, user research, and further visual iteration. A 9.5+ goal is a direction, not a score to assert without evidence.
