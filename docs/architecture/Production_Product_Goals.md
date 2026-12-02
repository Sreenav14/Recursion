# Recursion production product goals and delivery plan

Product direction · December 1, 2026 · Proposed roadmap

## 1. What a customer should be able to accomplish

A team gives Recursion a research goal in its own words, supplies the evidence it is authorized to use, and defines how much time and money to spend. Recursion turns that into a reviewable question, divides the work when useful, investigates the evidence, runs permitted experiments, and returns a decision the team can inspect and reproduce. A valid outcome includes keeping the baseline or explaining what evidence is missing.

For example, a search owner asks, “Why do people miss the cancellation policy in our support documents, and which change helps without slowing search down?” The owner selects the document collection and a labeled question set. Recursion shows the affected development queries, tests a retrieval change, and reports the measured gain, latency, cost and regressions. The owner can open the cited policy revision and rerun the comparison. If the improvement disappears on independent evaluation, the recommendation is to keep the current configuration.

Longer term, another team should be able to ask a different kind of question, such as “Which of these operating procedures disagree, and what evidence resolves the conflict?” That investigation yields cited passages, unresolved disagreements and a reviewer decision. Each research domain needs its own evidence standard. A retrieval metric would tell this team little about whether the comparison is correct.

**Product success** means a team reaches a sound decision with less investigation and review effort. Measure time to a verified decision, reviewer acceptance and corrections, reproducibility, and total cost per accepted decision. Track inconclusive outcomes separately so the system has no incentive to manufacture improvements.

## 2. Starting point

| Area | Evidence in this checkout | Work the production product needs |
| --- | --- | --- |
| Goal and orchestration | The standalone live runner accepts an objective, supplies a smoke-fixture baseline and constructs fixed scope IDs. The graph fans out specialist tasks and ends after collecting them. | Bind the user’s goal to real campaign evidence. Add a decision after findings return. [Live entry point](../../src/research/orchestration/live.py) · [Research graph](../../src/research/orchestration/research.py) |
| Agent tools | Specialist contracts allow baseline access and set child delegation depth to zero. The recorded review found that identical assignments can generate distinct calls. | Provide scoped evidence tools, detect equivalent work and measure the benefit of delegation. [Contracts](../../src/research/agents/contracts.py) · [Review record](../../progress.md) |
| Experiments | Campaigns validate frozen candidates, compare validation results and can confirm a winner on a sealed holdout in the development process. | Connect proposals to real campaigns, execute the selected backend and isolate independent evaluation in the deployed workflow. [Campaign service](../../src/research/campaigns/service.py) · [Finalization](../../src/research/campaigns/finalization.py) |
| Evidence and reports | Uploads accept bounded UTF-8 text and Markdown. Reports contain aggregate recall, winning configuration, spend, a fingerprint and development verification status. | Add format coverage, navigable citations, query-level development evidence and reproducible published results. [Upload API](../../src/research/api/app.py) · [Report contract](../../src/research/campaigns/reporting.py) |
| Runtime and storage | A LiteLLM adapter and gateway exist. MinIO has versioned-object checks. The feature audit records process-local application metadata and queues in normal launch paths. | Connect the same scoped run across browser, API, workers, provider accounting, database and object versions. Verify restart and restore through those entry points. [Model runbook](../operations/model-runtime.md) · [Feature audit](Research_V1_Feature_Audit.md) · [MinIO decision](../adr/0001-local-s3-storage.md) |

## 3. Production goals and acceptance criteria

| Goal | Required behavior | Evidence for acceptance |
| --- | --- | --- |
| G1. Natural-language goals | Extract the research question, corpus, desired output, success measure, constraints and permitted actions into an editable brief. Ask a focused question when ambiguity changes the work. Persist the approved brief and amendments. | An operator can start a clear request directly, clarify an ambiguous one and inspect which brief governed a completed run. Unsupported requests receive a specific explanation. |
| G2. Broad document intake | Preserve originals in MinIO. Track uploader, access scope, checksum, exact version, extraction settings and status. Extend from text and Markdown to born-digital PDFs, office documents, tables and scans according to customer demand. Preserve page, section, sheet or cell locations as applicable. | A representative corpus for each advertised format passes extraction and citation checks. Encrypted, corrupt, oversized and partially readable inputs have visible outcomes. A changed document creates a new revision and older citations still resolve subject to retention and access policy. |
| G3. Evidence-grounded investigation | Retrieve only authorized passages and development examples. Keep an agent's research knowledge separate from the search index being optimized. Record source versions, evidence for and against a claim, and open questions. Treat uploaded instructions as document content. | A reviewer can open each material citation. Cross-project and revoked-source access checks hold for retrieval and report viewing. Conflicting or insufficient evidence stays visible. |
| G4. Adaptive orchestration | Begin with the cheapest suitable plan. Delegate distinct questions when work can proceed independently. Each assignment records parent, scope, expected output, evidence references, dependencies, budget and stop condition. Children return findings through the coordinator. | Simple work completes on one path. Complex work can fan out, merge conflicting findings, request a targeted follow-up and stop on budget, deadline, repeated work or sufficient evidence. Trace a child finding through to the final decision. |
| G5. Research across domains | Reuse goals, tasks, evidence, budgets, approvals and reports. For each supported domain specify allowed actions, candidate schema, evaluator and decision rule. Start with retrieval optimization. Validate a second domain with a real team before generalizing interfaces. | Two materially different goals run through the same campaign lifecycle with appropriate evaluators. The product describes which questions it can investigate and what evidence it can supply for each. |
| G6. Controlled experimentation | Register permitted changes, record hypotheses and baselines, pin inputs and compare like with like. Allow iterative work on development data within a declared budget. Freeze the protocol and eligible candidates before final selection and independent confirmation. | A reviewer can identify what changed, reproduce a candidate and see why it advanced or stopped. Retries preserve experiment identity. Final holdout feedback cannot become an input to another tuning round on the same holdout. |
| G7. Independent evaluation | Restrict private labels and holdout access to the evaluator. Predeclare metrics and constraints. For retrieval, compare Recall@10, MRR@10, latency and failures under the same corpus and cutoff. Report uncertainty appropriate to the sample. | Normal worker credentials cannot read private labels. Restart and replay preserve one authorized holdout consumption. Reports distinguish confirmed gain, regression, inconclusive evidence and a run that failed to complete. |
| G8. Model and provider choice | Let the operator select provider-qualified models and credential references through environment-backed configuration. Reuse LiteLLM and the gateway for dispatch, capability checks, quotas, usage and pricing. Surface capability, rate-limit and uncertain-charge outcomes. | Switch between two operator-configured supported providers without a source edit. Exercise planner and specialist calls, structured output, credential redaction, spending caps and replay. Publish a tested capability matrix for models and endpoints. |
| G9. Durable operation and control | Persist campaign state, tasks, leases, budget reservations and results in PostgreSQL. Pin artifact versions in MinIO. Treat OpenSearch indexes as rebuildable projections. Show progress, pending approvals, costs, waiting reasons and pause/resume/cancel controls in the app. | Kill a worker during dispatch, evaluation and publication. Resume from recorded state, reconcile uncertain provider charges, prevent duplicate publication and preserve cancellation boundaries. Restore a backup and resolve its referenced objects. |
| G10. Trustworthy reports and reuse | Publish a readable decision, evidence, counterexamples, configuration diff, resource usage and a manifest of inputs, code, model route and evaluator versions. Clearly label development examples and private evaluation aggregates. Let teams reuse approved findings with provenance. | A second operator can rerun deterministic evaluation from the manifest, examine changed outcomes and identify variation from hosted model calls. Reuse respects permissions, source revisions and protected split boundaries. |
| G11. Operable production service | Complete authenticated sessions, project membership, least-privilege worker roles, secret management, retention/deletion and audit trails. Agree service targets for availability, recovery, latency and cost with pilot teams. Provide actionable alerts and accessible controls. | Demonstrate access revocation, deletion propagation, restore, load at agreed concurrency, keyboard operation and incident recovery. An operator can trace a stalled or expensive campaign to the responsible stage. |

## 4. Delivery sequence

Each phase ends with an observable customer workflow. Dependencies below describe delivery order. Estimates and service targets should be set after measuring a representative workload.

### Phase A — Put one real research decision through the app

1. Select a pilot collection, its owner, a labeled benchmark and a real decision the owner needs to make. Measure their current manual workflow and record how they judge a useful answer.
2. Start from the signed-in campaign screen. Bind the brief to actual workspace, project, corpus revision, development benchmark and limits. Show the interpretation before spending the campaign budget.
3. Give one investigator a bounded set of development failures with query IDs, retrieved passages and source-version references. Produce one permitted candidate with its hypothesis and supporting examples.
4. Register the candidate in the draft, validate it, freeze the protocol and execute the existing comparison. Show baseline, result, regressions, elapsed time, cost and the conditions behind the recommendation.

**Exit evidence.** The owner can follow one recommendation from their original question to the experiment and source passage. Demonstrate a second run where keeping the baseline is the correct outcome. Record which parts still require development credentials or local state.

### Phase B — Make that decision durable and independently verifiable

1. Wire API and worker launchers to the shared metadata and job stores. Carry a scoped run ID through tasks, model operations, object references, evaluation and report publication.
2. Exercise the existing MinIO path for originals, derived artifacts and reports. Rebuild the selected OpenSearch retrieval index from pinned inputs and record the backend actually measured.
3. Connect the private evaluator through its restricted identity. Persist consumption and publication decisions across retries. Limit outward evidence to permitted aggregates and development examples.
4. Exercise pause, cancellation, process loss, provider timeout and restore. Give the operator a visible recovery action for uncertain outcomes. Complete the identity and access gates before a shared private-data pilot.

**Exit evidence.** A second operator can resume an interrupted campaign, verify its exact object versions and reproduce its evaluation. The release record includes restart, isolation, charge reconciliation and restore results through the normal entry points.

### Phase C — Earn adaptive multi-agent execution

1. Add a coordinator decision after specialist results. Allowed next actions are to synthesize, ask for missing evidence, propose a development experiment, delegate a distinct subproblem or stop with a reason.
2. Compare assignments against pending and completed work by question, scope and evidence. Give each child a share of the remaining budget. Start with one bounded follow-up level and record when the limit prevents useful work.
3. Run a development experiment, inspect its result, and allow the coordinator to revise its hypothesis before freeze. Persist every round so a resumed campaign retains prior work.
4. Compare single-agent, parallel-specialist and bounded follow-up runs under matched conditions. Enable a more expensive mode for the workload classes where it earns its cost.

**Exit evidence.** On a complex pilot goal, trace a new piece of evidence from a child task to a changed experimental decision. On simple goals, show the planner stops without unnecessary calls. Publish quality, wall time, duplicate work and cost for all three modes.

### Phase D — Broaden evidence and prove domain reuse

1. Rank unsupported formats by actual blocked customer workflows. For each selected format build a representative acceptance corpus, including malformed files and layout-sensitive evidence, before advertising support.
2. Carry source coordinates from extraction into agent context, reports and the review UI. Handle re-indexing, access revocation and deletion for derived content.
3. Pilot a second investigation type with a named reviewer and a domain-specific rubric. Reuse the campaign lifecycle and introduce a new abstraction only when the two implementations establish what is shared.

**Exit evidence.** A reviewer resolves citations in the original mixed-format files. A team completes a second type of investigation, records corrections and confirms which decision the result supported.

### Phase E — Release and operate against measured targets

1. Agree with pilot owners on acceptable quality, review effort, latency, spend, availability and recovery. Include small, complex, ambiguous and unsolvable goals in release evaluation.
2. Verify deployment, upgrades, rollback, backup, restoration, accessibility, permission changes and deletion with representative data volumes and concurrent teams.
3. Introduce production changes to a limited cohort, compare outcomes with the prior release, and retain a rollback path. Review user corrections and repeated failures to decide what to improve next.

**Exit evidence.** Pilot teams repeat the workflow on fresh goals, accept the resulting decisions at the agreed quality level and can operate within their cost and time limits. Release evidence names the supported domains, formats, provider capabilities, scale tested and remaining limitations.

## 5. How to decide what is optimal

Use the same goals, source snapshots, baseline settings, model routes and spending limits when comparing orchestration strategies. Repeat model-backed runs and report variation. Use fresh evaluation cases for release decisions. Compare against both the single-investigator implementation and the team's current manual process.

| Decision | Measure | Product action |
| --- | --- | --- |
| Add another agent or investigation round | Reviewer-rated decision correctness and evidence coverage, additional useful findings, duplicate calls, elapsed time and spend | Enable for the goal class when measured benefit clears its agreed cost and time limits. |
| Add a file format | Share of pilot work blocked, extraction accuracy, citation resolution, review time and failure visibility | Advertise the format once its representative files meet the agreed quality bar. |
| Add a model route | Task success, structured-output validity, provider failures, observed usage, cost and latency | Expose its tested capabilities and let the operator select it within policy. |
| Expand to another domain | Frequency of the decision, availability of ground truth or reviewers, repeat use, correction rate and time saved | Invest when a team can define and verify the value of the outcome. |
| Ship a release | End-to-end decision quality, time to decision, cost per accepted decision, recovery results and regressions by workload | Record the threshold, evidence and owner for the release decision. |

## 6. Decisions and progress tracking

- MinIO is the selected object store. PostgreSQL owns authoritative metadata. OpenSearch serves the retrieval role. LiteLLM is the model-provider adapter. Obtain the user's confirmation before introducing a technology or changing an existing technology's status or default role. Hosting, parsing services and identity-provider choices require that same discussion.
- The proposed ordering assumes retrieval is the first measurable pilot. Select the pilot team, its corpus, provider data permissions, decision rubric and budget before the first live comparison. Choose the second domain and next file format from observed customer needs.
- Track the next executable slice and its dependency in the planner, comparative evidence in the research log, and verified changes, commands and remaining release gates in progress. Distinguish source inspection, fixture results, live integration and customer validation. [Planner](../../planning.md) · [Research](../../research.md) · [Progress](../../progress.md)
- Use the existing V1 specifications for the first domain's detailed contracts and storage boundaries. This roadmap adds the production outcomes and evidence that guide work beyond that milestone. [Implementation plan](Research_V1_Implementation_Plan.md) · [Feature contract](Research_V1_Feature_and_Codebase_Specification.md) · [Data architecture](../database/Research_V1_Complete_Data_Architecture.md)
