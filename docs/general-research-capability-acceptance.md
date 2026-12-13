# General research capability acceptance

These changes extend the existing research, ingestion and independent evaluation paths. They do not authorize a new model call, network destination, runtime or experiment.

## Generated reference implementations

1. Use the existing approved research workspace-generation path to request an implementation of a suitable reference method.
2. In a completed run's Outputs view, save an exact generated Python workspace as a reference proposal.
3. Select that immutable artifact in the intended Python experiment plan and request the existing independent review.
4. Run the comparator and candidate under the approved, identical evaluation conditions.

The proposal is inert source until admission and sandbox execution. Publication does not certify scientific appropriateness, approve a comparator, or authorize spending. A fully automatic pre-review reference-generation stage for a plan with no existing comparator is not yet wired.

## Dataset source descriptors

The existing `RECURSION_DATASET_PUBLIC_HOSTS` allowlist governs public data acquisition. The operator can configure `RECURSION_PUBLIC_DATASET_BUNDLES` as a JSON array of descriptors. Each descriptor names an exact HTTPS URL, display name and source SHA-256. A `tabular` object declares the license, ordered feature columns, target column and partition column. The `format` can be `auto`, `csv`, `json` or `ndjson`; explicit CSV also requires a delimiter. Auto supports unambiguous comma, tab, semicolon or space delimiters and JSON array/JSONL records.

Example shape (replace the URL, digest and columns with authorized, verified values):

```json
[
  {
    "url": "https://data.example.org/observations.csv",
    "name": "Experimental observations",
    "sha256": "<exact 64-character lowercase SHA-256>",
    "tabular": {
      "license": "CC BY 4.0",
      "format": "auto",
      "feature_columns": ["feature_a", "feature_b"],
      "target_column": "target",
      "partition_column": "partition"
    }
  }
]
```

Each row must explicitly belong to training or development. The importer checks every row, keeps development labels separate and rejects unsupported or ambiguous formats. It does not infer the target or independently safe split from an arbitrary unknown dataset. Current numerical input and evaluator capacity limits still apply. Binary formats and arbitrary remote schema discovery require a compatible reviewed preparation capability.

## Exact symbolic verification

For reviewed non-experimental work, specialists may propose an identity with left and right expressions. The trusted rational polynomial interpreter verifies equality exactly, without running Python source. It accepts bounded integer constants, ASCII variables, addition, subtraction, multiplication, nonzero constant division and bounded nonnegative integer powers. A receipt includes the input and normalized polynomial hashes.

Try the identity `(x+y)**2 = x*x+2*x*y+y*y`. The identity `(x+y)**2 = x*x+y*y` must be rejected as a nonidentity. An expression such as `sin(x)` must be reported unsupported. A successful identity check does not certify an entire proof, physical assumptions, units or scientific conclusions.

## Scientific papers and PDF extraction

The existing objective public-host allowlist (`RECURSION_OBJECTIVE_PUBLIC_HOSTS`) must include the authorized publication hosts. Including `api.crossref.org` permits the approved reader to search publisher-deposited abstracts for reviewed literature requirements, subject to the existing public retrieval permission.

For text-bearing PDF documents, configure `RECURSION_PDFTOTEXT` with the absolute path to a trusted Poppler pdftotext executable. The setting is passed to the primary research worker. The PDF reader is opt-in; absent this setting, PDF extraction is unavailable. It reads a complete PDF within 8 MiB, extracts all available page text within 2 MiB and the parser timeout, and selects a bounded relevant passage with its document hash and page number. The original run retains the receipt. Approved library registration preserves source provenance.

The extractor runs in a separate ordinary process without application credentials in its environment, but is not a microVM sandbox. Use a maintained parser and least-privileged worker identity. Scanned pages without text, encrypted files, oversized documents and unsupported sources are not silently treated as full-text evidence. The research context and library retain passages, not a complete indexed copy of the PDF. No OCR, paywall bypass or unrestricted network access is provided.

## Acceptance before release

- Run the full offline Python suite, frontend tests and production build on the exact branch head.
- Rehearse and apply the guarded database migration against the intended local environment before live experiments.
- Test the prior conceptual memory objective, an exact algebra identity, an approved PDF, a new compatible public table, and a generated custom comparator through the ordinary UI.
- Verify independent evaluation, source receipts, authorization boundaries and restart recovery. Record the actual results, including unresolved capability gaps. Passing offline tests is not evidence of successful live scientific discovery.
