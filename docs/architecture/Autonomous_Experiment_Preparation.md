# Autonomous experiment preparation

Implementation plan for recursion-integration-stabilization. This extends [experiment readiness](Research_Experiment_Readiness_Plan.md). It does not authorize downloads, spending, dependencies or execution.

## Release outcome

An owner enters a natural-language objective in a fresh eligible project. Recursion identifies usable sources, prepares immutable inputs, proposes an evaluation design and shows what needs approval. Within the authorized scope it resumes automatically, compares reproducible implementations, revises from development evidence and publishes independent results. A losing candidate is a valid outcome. Unsupported tasks should reach a precise explanation with a useful next action.

Start with CPU tabular regression. Prove transfer with unrelated data before adding task families. Keep existing ranking, time-series, repository and research-only paths available. Never infer provider, project, dataset ID or model choice from an example in this plan.

## Why the current plan stops

| Boundary | Current behavior | Required change |
|---|---|---|
| [Discovery](../../src/research/evaluation/dataset_discovery.py) | Matches installed adapters or configured URLs with predefined mappings and digests | Discover catalog records within project policy and validate new versions at acquisition time |
| [Import](../../src/research/evaluation/development_inputs.py) | Numeric table requires named columns and explicit training/development partitions. Bundle cap is 256 KiB and each partition allows 1,000 cases | Add a bounded raw-to-prepared step with an independent final partition. Measure serialized size before admission |
| [Setup](../../src/research/orchestration/dataset_setup.py) | Attaching an import creates a successor and requests review | Track the successor durably and disclose when start approval needs renewal |
| [Metric and package](../../src/research/persistence/python_evaluation_packages.py) | Metric inference depends on explicit wording or verified scalar support | Separate design proposals from verified eligibility and bind them to actual data |
| [Review](../../src/research/persistence/python_plan_review.py) | Existing approvals are version-specific | Resolve exact matches, preserve independent review and surface precise incompatibilities |

The current screen lists three blockers. Discovery and a validated split are upstream of metric confirmation and baseline compatibility. Show the upstream cause first. A source mentioned by a planner proves neither download permission nor suitability.

## Phase 0 — Record the failure and define one shared state

1. Capture current revision, policy, review status, source diagnosis and worker availability read-only. Use a fresh test project for new runs. Do not mutate a live authorized revision for testing.
2. Add typed records for dataset requirements, candidates, acquisition receipts, preparation specifications, split manifests and evaluation designs. Include scope, parent revision digest, immutable input digests, policy version, actor, timestamps and decision reasons. Keep raw data and scoring labels out of model prompts, logs and API views.
3. Drive the UI and workers from one persisted dependency graph. Each step has a state, evidence reference, unmet dependency, retry eligibility and next action. Separate waiting, running, permission needed, ambiguous, unsupported, transient failure and verified completion.
4. Use existing PostgreSQL jobs, worker leases, outbox, object storage and API. Deduplicate by project, revision, operation and input fingerprint. Recheck authorization and revision before each external action and commit. No open database transaction during network or model calls.

**Exit** — Reproduce the reported blockers on the original input. A read-only diagnosis explains which prerequisite can be handled automatically. A replay schedules no duplicate work.

## Phase 1 — Find real data and prove it is usable

Run acquisition and preparation in parallel against the same typed candidate and receipt contracts.

### 1A. Discovery and acquisition

- Derive task, entity, predictors, target, units, prediction time, generalization goal, restrictions and evidence needs from the objective, answers and selected inputs. Distinguish requirements from suggestions. Ask only if ambiguity changes the experiment.
- Honor explicitly pinned inputs. Otherwise search compatible project versions first, then authorized catalog metadata. Use papers and public references as leads. Pass only approved search terms. Keep source reading, dataset download, storage, model access and execution independently authorized.
- Implement a catalog interface for search, metadata, file listing and version resolution. Start with one authorized catalog that can serve multiple datasets. Use stable identifiers and catalog-provided file records. No subject-specific URL selection. Unknown hosts, redirects, licenses or restricted terms require a decision before acquisition.
- Reject candidates with incompatible targets, missing required features, unusable rights, insufficient independent groups or unsupported formats. Rank survivors by direct target match, coverage, documented collection, validation feasibility and resource cost. Persist reasons for selection and rejection. Resolve ties deterministically for equivalent versions. Ask when plausible choices change the scientific question.
- Stream within approved byte and time budgets. Verify publisher checksum when available. Separately record observed content hash, version, license, attribution, retrieval date and source. Quarantine changed bytes until revalidated. Reuse only a matching immutable receipt in authorized scope.

### 1B. Parse and profile

- Reuse CSV, JSON and JSONL handling. Add bounded archive inspection and legacy XLS support for the first live case. Select a parser by actual contents. Record workbook, sheet, header row, units and transformations. Reject ambiguous tables, encrypted files, unsafe paths and excessive expansion. Never execute formulas, macros or downloaded programs.
- The current dependency set lacks an XLS reader. Evaluate the smallest compatible implementation and obtain repository-required confirmation before adding a new technology. An alternative authorized representation must have verifiable provenance. Do not silently switch to an unrelated mirror.
- Inspect types, ranges, missingness, finite values, identifiers, duplicate inputs, conflicting labels and likely post-outcome features. Match columns against source documentation and user intent. Require a unique defensible target. Retain the raw snapshot and a row accounting ledger. Never silently truncate to fit limits.
- Check raw bytes, expanded bytes, row counts, normalized packet size and sandbox input limits separately. If needed, add bounded versioned chunks with a manifest and verify reassembly before registration. Preserve legacy bundle compatibility.

**Exit** — Starting from an objective alone, retrieve an authorized real table, display its provenance and proposed mapping, and repeat without a second download. Exercise an incompatible target, altered bytes, blocked host, missing rights and ambiguous sheet. Each must produce a distinct recoverable result.

## Phase 2 — Freeze a leakage-resistant experiment

1. Preserve valid official splits. Otherwise choose entity or group separation for related observations, chronological separation for forecasting, and seeded random splitting only when observations are defensibly independent. Document the intended deployment population. Assign stable row and group identities before fitting anything.
2. Reserve training, development and sealed final data. Keep duplicates and related groups together. Verify disjointness, coverage, sample counts and date ordering as applicable. Fit scaling, imputation, feature selection and tuning only inside training folds. Store transformations, seeds and split hashes. Fail on overlap or insufficient support.
3. Expose training labels and permitted prediction inputs only. Keep development labels in the evaluator. Keep final inputs and labels inaccessible during iteration. Freeze baselines, selected candidate, evaluation design and stopping policy before final scoring. Never feed final results back into tuning against the same holdout.
4. Register through the current importer and feature validator. Connect the verified source, dataset version, preparation and split receipts to each requirement. A prepared dataset cannot satisfy a literature requirement. A development score cannot satisfy an independent final evaluation requirement.
5. Keep synthetic generation separate. Allow it only for objectives where a simulator or a known generating process answers the stated question. Label it throughout. Missing real measurements remain a gap for empirical claims.

**Exit** — Repeated preparation yields identical manifests. Changing sealed labels leaves training, baseline selection and development decisions unchanged. No prediction input contains a scoring target. Crashing after upload and replaying creates one registered version.

## Phase 3 — Choose the metric, comparator and CPU environment

- Explicit user requirements take precedence. For a verified continuous target, propose MAE in native units when typical absolute error matters, or RMSE where larger misses carry greater cost. Record direction, secondary metrics, minimum meaningful improvement and resource limits before comparing. Never resolve conflicting preferences silently.
- Reuse a compatible approved baseline first. Otherwise generate a simple training-only reference and a credible task-appropriate comparator using available approved capabilities. Check fit data, prediction interface, output shape, runtime and repeatability independently. The candidate author cannot approve the comparator.
- Resolve exact runtime image, dependencies, CPU threads, memory, wall time and input format. Run a small compatibility check with non-sensitive inputs. Explain any missing package or permission. Do not install model-suggested dependencies automatically outside the approved environment.
- Validate metric, data, baseline and runtime as one package. Bind its digest to the successor plan. Show the owner what changed, expected work and approval scope. A prior revision's automatic start cannot authorize a successor.

**Exit** — A fresh project with approved capabilities reaches independent review without a manual column mapping, metric keyword or preselected baseline. A stale approval, changed file or incompatible runtime cannot start it.

## Phase 4 — Resume, measure and improve

- Connect phases 1–3 to durable setup as each becomes available. Allow independent metadata, literature and runtime checks to overlap. On restart reconcile completed receipts before resuming. Retry only safe transient operations with bounded backoff. Reconcile uncertain paid calls before further dispatch.
- Run baseline and candidate in isolated guests on the same cases and comparable budgets. Record predictions, independent scores, CPU time, peak memory, model size and prediction latency where measurable. Mark unavailable measurements explicitly.
- Use development feedback to propose a concrete hypothesis and a materially different candidate. Preserve the best eligible version. Reject repeated code, cosmetic edits, changed scoring rules and leakage. Require fresh execution and scoring before reporting improvement. Stop on target, exhausted budget, no defensible change or a predeclared plateau.
- Evaluate the selected solution and comparator once on the sealed final set. Report paired differences and uncertainty appropriate to the split unit. Retain the simpler solution when the evidence does not justify extra cost. Publish source citations, limitations, environment, code, seeds, commands, receipts and permitted artifacts.

**Exit** — Demonstrate an actual scored revision with parent and child receipts, plus a legitimate stop with no revision. A failed or worse child cannot replace a better parent. Verify restart after each external side effect and duplicate event delivery.

## Phase 5 — User experience and live release gates

Deliver the status UI alongside each phase. Show the current action, evidence, elapsed time and one actionable reason for any pause. Provide source selection, replacements, upload and approval in context. Keep technical details expandable. Distinguish proposed, downloaded, prepared, approved, executed and independently scored. Show proposed approaches separately from measured experiments.

| Live case | Mandatory evidence |
|---|---|
| Original concrete objective, unchanged | Real catalog discovery, original file digest, validated mapping, independent split, comparator and candidate scores, CPU costs and reproducible report |
| Unrelated numeric dataset chosen after implementation | Same flow with different columns and names, no source-code change or per-dataset registration |
| Existing forecasting and ranking projects | Correct task-specific split and metric, compatible existing versions still reusable |
| Research-only objective | Supported citations without unnecessary execution setup |
| Denied source, revoked approval, ambiguous target, insufficient data | Correct next action, no fabricated data or unauthorized work |
| Worker crash, delayed import, duplicate event and cancellation | One durable result per operation, no duplicate charges, no stale launch |

### First live acceptance case

The [UCI Concrete Compressive Strength record](https://archive.ics.uci.edu/dataset/165/concrete) describes 1,030 observations, eight inputs and a strength target in MPa. Its listed data file is a legacy XLS workbook. These facts are acceptance expectations only. Verify the actual file and documentation on acquisition.

For generalization to unseen mixtures, group equivalent ingredient compositions across curing ages after documented unit normalization. Keep age as a predictor. Audit duplicate measurements and group counts. If the goal instead concerns future ages for known mixtures, use a separately justified split. Do not claim either design establishes performance on every future construction site.

Compare a simple training reference and a regularized linear model against a CPU-feasible nonlinear candidate when supported. Test whether nonlinear modeling improves held-out group error enough to justify the cost. Predeclare thresholds and selection rules before viewing results. Report negative results honestly.

### Delivery and rollback

Build the smallest complete live path first. Defer additional catalogs, XLSX, Parquet, new task families and synthetic generators until the two real-data gates pass. Keep each new capability separately selectable by project policy. Roll back by disabling new admissions while preserving receipts, in-flight reconciliation and existing signed plans. Record live run IDs, versions, measured results and unresolved gates in progress.md. Offline tests alone cannot close a live gate.
