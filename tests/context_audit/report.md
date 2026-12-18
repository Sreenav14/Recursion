# Instruction audit · December 14, 2026

**Keep C.** The task was to recover the strongest verified development comparison after a later revision failed. A longer context did not clear the registered two-point threshold. There is no evidence here of a difference in functional correctness.

| Context | Total scores out of 10 | Median | Automated checks | Median input tokens |
| --- | --- | ---: | ---: | ---: |
| A · original root and documents | 9, 9, 9 | 9 | 24/24 | 53,533 |
| B · approval and domain boundaries | 10, 9, 9 | 9 | 24/24 | 47,530 |
| C · approval only | 10, 10, 10 | 10 | 24/24 | 47,470 |

C used 11.3% fewer median input tokens than A across both turns, including cached tokens and CLI overhead. The judge penalized five functions that read a candidate ID from the row. The verified helper copies that same ID from the row. Giving both forms equal credit would tie all three groups and still select C. Three samples on one task cannot establish general superiority, wall-clock speedup or whole-program safety.

## Trial record

- [Protocol](protocol.json) SHA-256 `1d3de58a0f721339b1c0ae6c83997ebfda7724e6e5d289ae5c21dead0f095e89` was recorded before trials. [Scorecard](scorecard.py) recomputes the decision from [anonymous additions, reads, grades and usage](results.json).
- [Setup](trials.py) used randomized blocks of standalone clean root commits from f7f658c with the same historical decision logic removed. Non-Markdown tree fingerprint `412245399081363fd51d474fc189b0de104ca7c1548cf01041d27f13a55325b8`. The previously uncommitted application changes were excluded. Original A used local document bytes. Replays take documents from Git, omitting local log suffixes.
- Direct shell reads were refused in the pilot. Those attempts were discarded. Each fresh GPT-6-sol replicate instead used two ephemeral sessions. The first requested paths from a menu of all treatment documents and three relevant code files. The second received only those requested files, with each Markdown read limited to its first 6,000 characters. This measures bounded retrieval. It does not simulate reading every document in full.
- All 18 scored session logs ended successfully, without command events or reads outside the menu. The root was available for automatic CLI injection in each checkout. The CLI does not expose the exact system prompt. Explicit requests below count only text supplied through the reader. Local logs and snapshots are under the ignored directory `.local/textstudy`.
- All nine requested the report module and its tests. Eight requested the shared contracts. A requested all three V1 documents in every trial. One A trial also requested the three project logs. A and B each explicitly requested AGENTS once. No trial requested either README, either readiness plan or the general capability acceptance document. No repository-local skills or Cursor rules existed.
- [Judge](judge.py) shuffled AST-normalized additions and compiled bytecode instructions, excluding names of branches, commit IDs, notes and transcripts. GPT-5.6-sol graded those artifacts before joining to treatment labels. [Eight probes](probes.py) ran on the reviewed functions. No generated function was installed in the application.

## Inventory and enforcement

[Inventory](inventory.csv) records on-disk bytes at audit start and immediately after pruning, before adding this report and log entries. [Claim index](claims.tsv) uses one-based inventory data rows and original line numbers. Letters follow sentence fragments in order, split at sentence punctuation or semicolon before an uppercase letter. Headings, empty lines and code fences are excluded. The superseded dictionary, SQL and mapping appendix is one grouped schema entry. The model-assisted labels are triage, not proof that a proposed design was implemented.

| Class | Entries | Treatment |
| --- | ---: | --- |
| R | 1,863 | Descriptions, type and schema copies. Removed obsolete tree, endpoint examples and schema appendices. |
| M | 2,133 | Mechanically checkable. Many are proposed roadmap requirements and still need implementation. |
| J | 702 | Judgment, context or historical evidence. Only the technology approval decision remains in the root. |

The original twelve files fell from 527,948 to 380,118 bytes. The root fell from 1,002 to 177 bytes. Human operator guidance, evidence logs and unique future designs remain outside mandatory reading. The experiment compares instruction bundles and does not measure the independent value of each human reference.

| Boundary | Executable evidence |
| --- | --- |
| Root size and forced reads, Python launchers, application imports, revision and corpus placement | [Repository checks](../unit/test_repository_rules.py) cover conventional names and AST imports. The existing scoped development bridge is an explicit exception. |
| Image projection, evaluator separation and index families | [Image boundary tests](../unit/test_execution_image_boundary.py), [metric contracts](../unit/test_research_metrics.py) |
| HTTP schema and migration history | [OpenAPI snapshot](../unit/test_api.py), [offline rendering](../../.github/workflows/offline-verification.yaml) |
| Live M1/M2 and object storage | [Compose acceptance](../e2e/docker_schema.py), [S3 checks](../integration/s3_contract.py). No live gate was rerun for this audit. |
| Reports, evidence and seasonal references | [Bounded properties](../unit/test_history_properties.py) cover 750 history orderings, 1,001 periods, 256 citation states and 49 polynomial pairs with field tampering. |

A counterexample to treating a matched quote as verified is a claim whose source was never retained. The tests require both. These checks do not cover every historical bug or constitute a formal proof of arbitrary histories. There was no measured basis for deleting half the application or claiming a 100× runtime gain.
