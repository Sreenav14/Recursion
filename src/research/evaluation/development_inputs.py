"""One private upload envelope for object-backed development evaluation.

It carries already separated inputs. Method-specific preparation happens
before this boundary; the independent evaluator owns target/metric validity.
"""
import csv
import io
from dataclasses import dataclass, field
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit

from ..experiments.research_environment import _DATASET_TYPES
from ..kernel import fingerprint
from .research_metrics import MAX_RELEVANCE, _id, _number, _strict_json

MAX_BUNDLE_BYTES = 256 * 1024
MAX_DEVELOPMENT_CASES = 1000


@dataclass(frozen=True, slots=True)
class PreparedDevelopmentInputs:
    features: bytes = field(repr=False)
    development_cases: bytes = field(repr=False)
    schema_sha256: str
    sample_count: int
    manifest_sha256: str
    features_sha256: str
    cases_sha256: str
    media_type: str
    source_declaration: bytes = field(repr=False)
    scalar_reference_attestation: bytes | None = field(default=None, repr=False)


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _validate_case_sequence(cases):
    """Reject cohorts that cannot satisfy any supported evaluator contract.

    This is a transport check. Metric, resource limits and scoring remain
    independent evaluator decisions. Errors must not disclose protected values.
    """
    if type(cases) is not list or not 1 <= len(cases) <= MAX_DEVELOPMENT_CASES:
        raise ValueError("Provide a bounded set of separate development cases.")
    ranking = type(cases[0]) is dict and "candidate_ids" in cases[0]
    fields = {"sample_id", "target"} | ({"candidate_ids"} if ranking else set())
    ids = []
    for row in cases:
        if type(row) is not dict or row.keys() != fields or not _id(row["sample_id"]):
            raise ValueError("Invalid or inconsistent development case shape.")
        ids.append(row["sample_id"])
        target = row["target"]
        if not ranking:
            if not _number(target):
                raise ValueError("Scalar cases require finite numeric targets within evaluator bounds.")
            continue
        items = row["candidate_ids"]
        if type(items) is not list or not items or not all(_id(item) for item in items):
            raise ValueError("Ranking cases require a nonempty list of candidate IDs.")
        candidates = set(items)
        if len(candidates) != len(items):
            raise ValueError("Ranking candidate IDs must be unique within each sample.")
        if (type(target) is not dict or not target or not target.keys() <= candidates
                or not all(type(grade) is int and 0 <= grade <= MAX_RELEVANCE for grade in target.values())
                or not any(target.values())):
            raise ValueError("Ranking targets require valid relevance grades for listed candidates.")
    if len(set(ids)) != len(ids):
        raise ValueError("Development case IDs must be unique.")
    return ids


def _validate_ranking_features(features, cases):
    """When an adapter supplies explicit candidate pools, align them before publishing either channel."""
    rows = features.get("development") if type(features) is dict else None
    if type(rows) is not list or not any(type(row) is dict and "candidate_ids" in row for row in rows):
        return
    if len(rows) != len(cases):
        raise ValueError("Ranking features and cases must have the same sample count.")
    for row, case in zip(rows, cases, strict=True):
        if (type(row) is not dict or "target" in row or row.get("sample_id") != case["sample_id"]
                or "candidate_ids" not in case or row.get("candidate_ids") != case["candidate_ids"]):
            raise ValueError("Ranking features must match the case order and candidate IDs without targets.")


def detect_tabular_encoding(raw, columns):
    """Detect supported numerical record encodings without inferring columns.

    JSON-like inputs must parse as JSON or JSONL, never fall through to CSV.
    Delimited inputs need exactly one separator matching the declared columns.
    This is a format proposal only; the existing importer validates every row.
    """
    if type(raw) is not str or not raw.strip() or len(raw.encode("utf-8")) > MAX_BUNDLE_BYTES:
        raise ValueError("A bounded nonempty text table is required.")
    stripped = raw.lstrip()
    if stripped.startswith("["):
        return {"records": raw, "format": "json"}
    if stripped.startswith("{"):
        return {"records": raw, "format": "ndjson"}
    matches = []
    for delimiter in (",", "\t", ";", " "):
        try:
            reader = csv.reader(io.StringIO(raw, newline=""), delimiter=delimiter, strict=True)
            header = next(reader, None)
            if (header and len(set(header)) == len(header)
                    and all(name.strip() for name in header) and set(columns) <= set(header)):
                matches.append(delimiter)
        except csv.Error:
            continue
    if len(matches) != 1:
        raise ValueError("The numerical table encoding is unknown or ambiguous.")
    return {"csv": raw, "delimiter": matches[0]}


def _tabular_rows(table, raw, columns):
    """Read compatible text formats through one projection boundary."""
    if "csv" in table:
        reader = csv.reader(io.StringIO(raw, newline=""), delimiter=table["delimiter"], strict=True)
        header = next(reader, None)
        if (not header or len(set(header)) != len(header) or any(not name.strip() for name in header)
                or not set(columns) <= set(header)):
            raise ValueError("The declared columns must match a unique CSV header.")
        indices = [header.index(name) for name in columns]
        for row in reader:
            if len(row) != len(header):
                raise ValueError("Every table row must match the header width.")
            yield [row[index] for index in indices]
    else:
        if table["format"] == "json":
            records = _strict_json(raw)
            if type(records) is not list:
                raise ValueError("A JSON table must be an array of objects.")
        else:
            records = (_strict_json(line) for line in raw.splitlines() if line.strip())
        for record in records:
            if type(record) is not dict or not set(columns) <= record.keys():
                raise ValueError("Every record must contain the explicitly declared columns.")
            values = [record[name] for name in columns]
            if any(type(value) not in (int, float) for value in values[:-1]):
                raise ValueError("JSON feature and target fields must be numerical.")
            yield values


def _tabular_upload(data):
    """Normalize an explicitly partitioned numerical table into the existing envelope.

    No target or partition is inferred, no rows are silently sampled, and the
    original table bytes never enter the candidate feature channel.
    """
    from .scalar_reference_proposal import scalar_reference_feature_schema

    if set(data) != {"source", "tabular"}:
        raise ValueError("Provide a source declaration and one tabular specification.")
    source, table = data["source"], data["tabular"]
    columns = {"feature_columns", "target_column", "partition_column"}
    if (type(source) is not dict or source.get("origin") != "upload" or type(table) is not dict
            or set(table) not in (columns | {"csv", "delimiter"}, columns | {"records", "format"})):
        raise ValueError("Tabular preparation requires a declared upload and explicit columns.")
    if "csv" in table:
        raw = table["csv"]
        if type(table["delimiter"]) is not str or table["delimiter"] not in (",", "\t", ";", " "):
            raise ValueError("An exact supported delimiter is required.")
    else:
        raw = table["records"]
        if table["format"] not in ("json", "ndjson"):
            raise ValueError("An exact supported record format is required.")
    features, target, partition = table["feature_columns"], table["target_column"], table["partition_column"]
    if (type(raw) is not str or not raw or "\x00" in raw
            or len(raw.encode("utf-8")) > MAX_BUNDLE_BYTES
            or sha256(raw.encode("utf-8")).hexdigest() != source.get("source_sha256")
            or type(features) is not list or not features
            or not all(type(name) is str and name.strip() for name in [*features, target, partition])
            or len(set([*features, target, partition])) != len(features) + 2):
        raise ValueError("The exact table checksum, format and distinct numerical columns are required.")
    training, development, cases = [], [], []
    try:
        for ordinal, row in enumerate(_tabular_rows(table, raw, [*features, target, partition])):
            group = row[-1]
            if group not in ("training", "development"):
                raise ValueError("Every row needs an explicit training or development partition.")
            values = [float(value) for value in row[:-2]]
            label = float(row[-2])
            if not all(_number(value) for value in [*values, label]):
                raise ValueError("Tabular values must be finite and within evaluator bounds.")
            sample = {"sample_id": f"row-{ordinal}", "features": values}
            if group == "training":
                training.append(sample | {"target": label})
                if len(training) > MAX_DEVELOPMENT_CASES:
                    raise ValueError("Training partition exceeds the supported limit.")
            else:
                development.append(sample)
                cases.append({"sample_id": sample["sample_id"], "target": label})
                if len(development) > MAX_DEVELOPMENT_CASES:
                    raise ValueError("Development partition exceeds the supported limit.")
    except (csv.Error, OverflowError, ValueError, TypeError, RecursionError):
        raise ValueError("Invalid or unsupported numerical table.") from None
    return {"source": source,
            "feature_schema": scalar_reference_feature_schema(fingerprint(training)),
            "features": {"training": training, "development": development},
            "development_cases": cases}


def prepare_development_inputs(content, *, source_sha256):
    """Validate transport, source declaration and distinct candidate/evaluator inputs."""
    if (type(content) is not bytes or not 1 <= len(content) <= MAX_BUNDLE_BYTES
            or sha256(content).hexdigest() != source_sha256):
        raise ValueError("Dataset bundle did not match its bounded upload checksum.")
    try:
        data = _strict_json(content.decode("utf-8"))
    except (UnicodeError, ValueError) as error:
        raise ValueError("Invalid UTF-8 dataset bundle.") from error
    if type(data) is dict and "tabular" in data:
        data = _tabular_upload(data)
    fields = {"source", "feature_schema", "features", "development_cases"}
    if type(data) is not dict or not fields <= data.keys() <= fields | {"feature_media_type"}:
        raise ValueError("Provide source, feature_schema, features and development_cases.")
    source = data["source"]
    source_fields = {"origin", "reference", "license", "source_sha256"}
    if type(source) is not dict or not source_fields <= source.keys() <= source_fields | {"coverage", "split"}:
        raise ValueError("Provide a source declaration and checksum.")
    if (source["origin"] not in ("upload", "public_web", "existing", "synthetic")
            or type(source["reference"]) is not str or not 1 <= len(source["reference"].strip()) <= 500
            or not source["reference"].isprintable()
            or type(source["license"]) is not str or not 1 <= len(source["license"].strip()) <= 120
            or not source["license"].isprintable()
            or type(source["source_sha256"]) is not str
            or re.fullmatch(r"[0-9a-f]{64}", source["source_sha256"]) is None):
        raise ValueError("Invalid dataset origin, licensing declaration or checksum.")
    if "split" in source and (source["origin"] != "public_web"
                              or len(json.dumps(source, ensure_ascii=False).encode("utf-8")) > 1100):
        raise ValueError("Catalog split declaration exceeds source limits.")
    if "coverage" in source:
        coverage = source["coverage"]
        # Counts are declarative provenance. They never establish eligibility
        # or substitute for verification of the separated evaluator cases.
        if (type(coverage) is not dict or not 1 <= len(coverage) <= 24
                or any(re.fullmatch(r"[a-z][a-z0-9_]{0,31}", key) is None
                       or type(count) is not int or not 0 <= count <= 2**31 - 1
                       for key, count in coverage.items())
                or len(json.dumps(source, ensure_ascii=False).encode("utf-8")) > 1100):
            raise ValueError("Provide bounded, aggregate-only source coverage counts.")
    if source["origin"] == "public_web":
        parsed = urlsplit(source["reference"])
        if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.fragment:
            raise ValueError("A public dataset source must name its HTTPS reference.")
    schema, features, cases = data["feature_schema"], data["features"], data["development_cases"]
    if type(schema) is not dict or not schema or len(_json(schema)) > 4096:
        raise ValueError("Provide a bounded feature schema.")
    media_type = data.get("feature_media_type", "application/json")
    if type(media_type) is not str or media_type not in _DATASET_TYPES or not features:
        raise ValueError("Candidate features must identify a supported runtime media type.")
    if media_type == "application/json" and type(features) not in (dict, list):
        raise ValueError("JSON features must contain an object or array.")
    if media_type != "application/json" and (type(features) is not str or not features.strip() or "\x00" in features):
        raise ValueError("Text features must contain nonempty UTF-8 data.")
    ids = _validate_case_sequence(cases)
    _validate_ranking_features(features, cases)
    feature_bytes = _json(features) if media_type == 'application/json' else features.encode('utf-8')
    # The explicit scalar shape can be assessed without seeing target values
    # during proposal. Verify the training/development boundary while the
    # authorized importer has the two channels and exact case order.
    from .scalar_reference_proposal import (
        SCALAR_REFERENCE_FORMAT, scalar_reference_attestation_from_pins,
        scalar_reference_feature_schema, validate_scalar_reference_features,
    )
    attestation = None
    if schema.get("format") == SCALAR_REFERENCE_FORMAT:
        training_sha = schema.get("training_sha256")
        if media_type != "application/json" or schema != scalar_reference_feature_schema(training_sha):
            raise ValueError("The supervised scalar schema requires one exact training partition pin.")
        if any(set(row) != {"sample_id", "target"} or not _number(row["target"]) for row in cases):
            raise ValueError("The supervised scalar development evaluator requires numeric targets.")
        training, development = validate_scalar_reference_features(feature_bytes, training_sha, expected_development_ids=ids)
        attestation = _json(scalar_reference_attestation_from_pins(
            feature_sha256=sha256(feature_bytes).hexdigest(), training_sha256=training_sha,
            training_count=len(training), development_count=len(development),
        ).model_dump(mode='json'))
    if "split" in source:
        if attestation is None:
            raise ValueError("A grouped split requires scalar reference inputs.")
        _validate_group_split(source, features, cases)
    case_bytes = _json(cases)
    schema_sha = fingerprint(schema)
    features_sha, cases_sha = sha256(feature_bytes).hexdigest(), sha256(case_bytes).hexdigest()
    manifest = fingerprint({"schema": "development-inputs-v1", "upload_sha256": source_sha256,
                            "declared_source": source, "feature_schema_sha256": schema_sha, "feature_media_type": media_type,
                            "features_sha256": features_sha, "cases_sha256": cases_sha})
    return PreparedDevelopmentInputs(feature_bytes, case_bytes, schema_sha, len(cases), manifest, features_sha,
                                     cases_sha, media_type, _json(source), attestation)


def _validate_group_split(source, features, cases):
    """Check released groups; a final digest is a commitment, never a scoring grant."""
    split = source["split"]
    if type(split) is not dict or set(split) != {
        "policy", "features", "target", "units", "group_indices", "counts", "group_counts",
        "duplicate_rows", "final_sha256", "sha256",
    } or split["policy"] != "group-hash-v1":
        raise ValueError("Invalid group split policy.")
    names, units, keys = split["features"], split["units"], split["group_indices"]
    if (type(names) is not list or not names or type(units) is not list or len(units) != len(names)+1
            or any(type(s) is not str or not s.isprintable() for s in [*names, split["target"], *units])
            or any(not s.strip() for s in [*names, split["target"]])
            or len(set(names + [split["target"]])) != len(names)+1
            or type(keys) is not list or not keys
            or any(type(i) is not int or not 0 <= i < len(names) for i in keys) or keys != sorted(set(keys))):
        raise ValueError("Invalid group columns.")
    train, dev = features["training"], features["development"]
    groups = []
    for rows in (train, dev):
        if any(type(r["features"]) is not list or len(r["features"]) != len(names) for r in rows):
            raise ValueError("Split schema does not match predictors.")
        groups.append({tuple(row["features"][i] for i in keys) for row in rows})
    counts, sizes = split["counts"], split["group_counts"]
    if (groups[0] & groups[1] or any(type(v) is not list or len(v) != 3
            or any(type(i) is not int or i < 1 for i in v) for v in (counts, sizes))
            or sum(counts) > 2 * MAX_DEVELOPMENT_CASES or counts[:2] != [len(train), len(dev)]
            or sizes[:2] != list(map(len, groups)) or sizes[2] > counts[2]
            or sizes[1:] != [max(1, round(sum(sizes)*.2))]*2
            or type(split["duplicate_rows"]) is not int or not 0 <= split["duplicate_rows"] < sum(counts)
            or type(split["final_sha256"]) is not str or not re.fullmatch("[a-f0-9]{64}", split["final_sha256"])
            or split["sha256"] != fingerprint([source["source_sha256"],
                {k:v for k,v in split.items() if k != "sha256"}, train, dev, cases])):
        raise ValueError("Overlapping groups or incompatible partition receipt.")
