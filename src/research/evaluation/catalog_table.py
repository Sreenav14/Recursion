"""Prepare a bounded numeric catalog table for scalar reference evaluation."""
import json
import re
from hashlib import sha256
from math import isfinite

from ..kernel import fingerprint
from .development_inputs import MAX_BUNDLE_BYTES, MAX_DEVELOPMENT_CASES, prepare_development_inputs
from .research_metrics import MAX_ABS_NUMERIC_VALUE
from .scalar_reference_proposal import scalar_reference_feature_schema


def grouping_requested(*instructions):
    """Detect a requested split that must not silently use a default grouping key."""
    request = re.compile(
        r"\b(?:group(?:ed|ing)?\s+by|grouped\s+split|split\s+by\s+(?:group|configuration)s?"
        r"|keep\s+(?:all\s+)?(?:repeated\s+|same\s+|matching\s+)?configurations?(?:\s+measurements?)?\s+together)\b",
        re.IGNORECASE,
    )
    for text in instructions:
        for clause in re.split(r"[.!?;\n]", text):
            match = request.search(clause)
            if match and not re.search(r"\b(?:no|not|without|avoid|instead of)\b", clause[:match.start()], re.IGNORECASE):
                return True
    return False


def prepare_table(headers, rows, *, target, features, source, group_features=None,
                  reserve_final=False, units=None) -> bytes:
    """Return validated canonical development inputs from a numeric table.

    Group normalized predictor values before splitting. A reserved final
    partition is committed by digest but never sent to the development importer;
    development labels are placed only in the separate evaluator cases.
    """
    if (type(headers) is not list or not headers or not all(type(h) is str and h.strip() for h in headers)
            or len(set(headers)) != len(headers) or type(target) is not str
            or type(features) is not list or not features or len(set(features)) != len(features)
            or any(type(f) is not str for f in features) or target in features
            or any(name not in headers for name in [*features, target])):
        raise ValueError("Provide distinct exact feature and target headers.")
    source_fields = {"origin", "reference", "license", "source_sha256"}
    if (type(source) is not dict or not source_fields <= source.keys() <= source_fields | {"coverage"}
            or source.get("origin") != "public_web"):
        raise ValueError("Provide a public_web source declaration.")
    index = {name: headers.index(name) for name in [*features, target]}
    if group_features is None:
        group_features = features
    if (type(group_features) is not list or not group_features or type(reserve_final) is not bool
            or any(f not in features for f in group_features) or len(set(group_features)) != len(group_features)):
        raise ValueError("Group keys must be distinct predictors.")
    indices = sorted(features.index(f) for f in group_features)
    if units is None:
        units = {}
    if type(units) is not dict or not units.keys() <= set(index):
        raise ValueError("Units must describe the retained columns.")
    grouped = {}
    for count, row in enumerate(rows, 1):
        if type(row) not in (list, tuple) or len(row) != len(headers):
            raise ValueError("Every row must contain every header; truncation is not supported.")
        try:
            vals = [float(row[index[f]]) for f in features] + [float(row[index[target]])]
        except (TypeError, ValueError, OverflowError):
            raise ValueError("Table values must be finite bounded numbers.") from None
        if any(not isfinite(v) or abs(v) > MAX_ABS_NUMERIC_VALUE for v in vals):
            raise ValueError("Table values must be finite bounded numbers.")
        vector = tuple(v or 0.0 for v in vals[:-1])
        key = tuple(vector[i] for i in indices)
        grouped.setdefault(key, []).append((vector, vals[-1]))
        if count > MAX_DEVELOPMENT_CASES * 2:
            raise ValueError("Table exceeds supported training and development bounds.")
    if len(grouped) < (3 if reserve_final else 2):
        raise ValueError("Insufficient distinct groups for disjoint partitions.")
    # Only group identity affects assignment. Never order or choose a group by response.
    ordered = sorted(grouped, key=fingerprint)
    n = max(1, round(len(ordered) * .2))
    development_keys = set(ordered[:n])
    final_keys = set(ordered[n:2*n]) if reserve_final else set()
    training, development, cases = [], [], []
    withheld = []
    for key in sorted(grouped):
        # Stable ties follow source order, never the hidden label rank.
        for vector, label in sorted(grouped[key], key=lambda item: item[0]):
            if key in final_keys:
                withheld.append((vector, label))
                continue
            sid = f"row-{len(training) + len(development)}"
            sample = {"sample_id": sid, "features": list(vector)}
            if key in development_keys:
                development.append(sample)
                cases.append({"sample_id": sid, "target": label})
            else:
                training.append(sample | {"target": label})
    if reserve_final:
        split = {"policy": "group-hash-v1", "features": features, "target": target,
                 "units": [units.get(name) or "" for name in index], "group_indices": indices,
                 "counts": [len(training), len(development), len(withheld)],
                 "group_counts": [len(grouped) - 2*n, n, n],
                 "duplicate_rows": sum(len(items) - len(set(items)) for items in grouped.values()),
                 "final_sha256": fingerprint(withheld)}
        source = source | {"split": split | {"sha256": fingerprint([source["source_sha256"], split,
                                                                   training, development, cases])}}
    if not (2 <= len(training) <= MAX_DEVELOPMENT_CASES and 1 <= len(development) <= MAX_DEVELOPMENT_CASES):
        raise ValueError("The deterministic split must fit supported partition bounds.")
    payload = {"source": source,
               "feature_schema": scalar_reference_feature_schema(fingerprint(training)),
               "features": {"training": training, "development": development},
               "development_cases": cases}
    content = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    if len(content) > MAX_BUNDLE_BYTES:
        raise ValueError("Prepared table exceeds the bounded input size.")
    prepare_development_inputs(content, source_sha256=sha256(content).hexdigest())
    return content
