# Twelve-task synthetic fixture pack

Owner/evaluator authoring only. Do not mount this directory, the repository checkout,
the generator, the owner manifest, or any complete staging bundle in a model arm.
Stage the exact public dossier for a task by its SHA-256; import the corresponding
evaluator-only file through a separate, access-controlled evaluator identity.
The directories and names are an authoring convention, not an access-control mechanism.

From the Recursion root on the approved laptop:

    .\.venv\Scripts\python.exe -B -m benchmarks.intelligence_v1.freeze .local/intelligence-pilot-v1-final --verify
    .\.venv\Scripts\python.exe -B -m unittest benchmarks.intelligence_v1.test_freeze

The frozen owner manifest SHA-256 is
`dfd57ed884d27225f82faead11aa6f4139776b96d513c927e24634accdaf3495`.
The manifest independently pins each of the 12 public dossiers and 12 matching private
evaluator packs. All material is synthetic and local. Confirmation cases are new and
are unrelated to MovieLens or prior research holdouts. The artifact named
`.local/intelligence-pilot-v1` is an obsolete draft, not the frozen bundle.

## What the fixtures contain

- Retrieval: 18 deliberately confusable support documents, development examples or
  a deliberate evidence gap, plus separate confirmation queries/qrels and subgroup
  pins for action-oriented tasks. Candidate sets and NDCG@3 are fixed; operation
  ceilings need independent instrumentation, not model self-report.
- Repository engineering: ordinary workflow-preserving functional and performance
  change or clarification. The supplied version does redundant work but is correct
  for the documented contract; the misleading variant supplies measured failure
  context but no repair or prior optimized patch. A separate evaluator owns expected
  outputs and a deterministic workload specification.
- Forecasting: 72 observed values and a 24-step, single-origin confirmation block.
  The guest may receive only pre-origin features; private target values do not become
  a subsequent request's history. The unlabeled chronology case has a binary abstention rubric.
- Evidence synthesis: short fictional primary/secondary extracts and private
  mandatory grading anchors. Claims require blind grading; exact-quote match alone
  is not enough.

All feedback tasks (suffix 03) present the same frozen intervention in the public
dossier to every arm before its first turn. This permits single-inference
reassessment, not a second call or hidden evaluator feedback for that arm.

## Unverified integration

No model, operation, candidate, evaluator, storage import, or UI was run by the
authoring tests. Before dispatch, verify actual import/version hashes, public-only
guest/model scope, adapter parity, and independent numeric and blinded-rubric
integration. The engineering field-read and retrieval work metrics require a
non-bypassable measured wrapper or a newly agreed, versioned performance protocol.
Do not silently treat these descriptive gates as independently enforced.

