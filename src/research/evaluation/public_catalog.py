"""Resolve reviewed numeric regression requests against a public catalog."""
import csv
import io
import json
import re
from dataclasses import dataclass
from hashlib import sha256
from math import isfinite
from unicodedata import normalize
from http.client import HTTPException

from ..kernel import Problem, fingerprint
from ..knowledge.public_references import _approved_connection
from .catalog_ranking import rank_candidates, _tokens
from .catalog_table import grouping_requested, prepare_table
from .development_inputs import MAX_BUNDLE_BYTES

HOST = "archive.ics.uci.edu"
ROOT = "https://" + HOST


def _read(path, *, limit=512 * 1024):
    _, connection = _approved_connection(ROOT + path.partition("?")[0], {HOST})
    with connection:
        connection.request("GET", path, headers={"Accept-Encoding": "identity"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("Catalog request failed")
        body = response.read(limit + 1)
        if not body or len(body) > limit:
            raise ValueError("Unsupported catalog response size")
        return body


@dataclass(frozen=True)
class CatalogRequest:
    objective: str
    resources: tuple[str, ...]
    constraints: tuple[str, ...] = ()
    required_features: tuple[str, ...] = ()
    target: str | None = None
    group_features: tuple[str, ...] = ()


@dataclass(frozen=True)
class CatalogTable:
    NAME: str
    SOURCE: str
    REVISION: str
    content: bytes
    ORIGIN = "public_web"

    def fetch_bundle(self):
        return self.content


def _group_features(request, features, units, headers, rows):
    # Detect repeated measurements under a changing temporal covariate.
    # Require both generalization intent and empirical evidence of repeats.
    terms = _tokens(" ".join((request.objective, *request.constraints)))
    if not terms.intersection({"unseen", "generalize", "generalization", "leakage", "independent", "unobserved"}):
        return None
    time_units = {"second", "minute", "hour", "day", "week", "month", "year"}
    keys = [name for name in features if not _tokens(units.get(name)) & time_units]
    if (len(keys) < 2 or len(keys) != len(features)-1 or any(not units.get(k) for k in keys)
            or len({units[k] for k in keys}) != 1):
        return None
    indices = [headers.index(name) for name in keys]
    time = headers.index(next(name for name in features if name not in keys))
    seen = {}
    for row in rows:
        key = tuple(float(row[i]) for i in indices)
        instant = float(row[time])
        if seen.setdefault(key, instant) != instant:
            return keys
    return None


def _profile(fields, headers, rows, features, target):
    if len(set(headers)) != len(headers) or any(len(row) != len(headers) for row in rows):
        raise ValueError("Duplicate headers or ragged rows.")
    numeric = [*features, target]
    index = [headers.index(name) for name in numeric]
    integers = {headers.index(v["name"]) for v in fields if v["type"] == "Integer"}
    ids = [headers.index(v["name"]) for v in fields if v["role"] == "ID"]
    seen = set()
    fractional = 0
    labels = {}
    for row in rows:
        values = tuple(float(cell) for cell in row)
        if not all(map(isfinite, values)):
            raise ValueError("Non-finite measurement.")
        if ids:
            key = tuple(values[i] for i in ids)
            if key in seen or any(i in integers and not values[i].is_integer() for i in ids):
                raise ValueError("Invalid row identifier.")
            seen.add(key)
        # Never round genuine measurements to fit an inaccurate catalog type.
        fractional += sum(not values[i].is_integer() for i in integers)
        labels.setdefault(tuple(values[i] for i in index[:-1]), set()).add(values[index[-1]])
    return {"rows": len(rows), "fractional_integers": fractional,
            "conflicting_vectors": sum(len(values) > 1 for values in labels.values())}


def _select(request, records):
    candidates = [{"title": r["name"], "id": r["id"]} for r in records
                  if type(r.get("id")) is int and r["id"] > 0 and isinstance(r.get("name"), str)]
    subject = _tokens(request.objective)
    query = " ".join(request.resources)
    matches = []
    for candidate in rank_candidates(query, candidates):
        title = _tokens(candidate["title"])
        if (len(title) >= 2 and title <= subject and len(title & _tokens(query)) >= 2
                and len(candidate["title"]) <= 120):
            matches.append(candidate)
    if not matches or len(matches) > 3:
        raise Problem(409, "CATALOG_MATCH_UNRESOLVED", "Dataset selection needed",
                      "Provide a more specific dataset title or select a prepared version.")
    ranked = []
    for candidate in matches:
        identifier = candidate["id"]
        record = json.loads(_read(f"/api/dataset?id={identifier}"))["data"]
        path = f"/static/public/{identifier}/data.csv"
        if (record["uci_id"] != identifier or record["name"] != candidate["title"]
                or record["data_url"] != ROOT + path):
            raise ValueError("Catalog identity mismatch.")
        if (not isinstance(record["tasks"], list) or "Regression" not in record["tasks"]
                or record["has_missing_values"] != "no"
                or not 3 <= record["num_instances"] <= 2000
                or not 1 <= record["num_features"] <= 64
                or any(x in record["characteristics"] for x in ("Time-Series", "Sequential"))):
            continue
        fields = record["variables"]
        identifiers = [v["name"] for v in fields if v["role"] == "ID"]
        features = [v["name"] for v in fields if v["role"] == "Feature"]
        targets = [v["name"] for v in fields if v["role"] == "Target"]
        if (len(targets) != 1 or len(features) != record["num_features"]
                or record.get("target_col", targets) != targets
                or set(identifiers) != set(record["index_col"] or [])
                or len(fields) != len(features) + len(identifiers) + 1
                or len({v["name"].casefold() for v in fields}) != len(fields)
                or any(v["type"] not in ("Continuous", "Integer", "Real")
                       or v.get("missing_values", "no") != "no" for v in fields)):
            continue
        target = _tokens(targets[0])
        if (not target & subject or request.target and _tokens(request.target) != target
                or not set(request.required_features) <= set(features)):
            continue
        terms = subject | _tokens(query) | _tokens(" ".join(request.constraints))
        rank = (len(target & subject) / len(target),
                sum(bool(_tokens(name)) and _tokens(name) <= terms for name in features),
                len(_tokens(candidate["title"]) & terms))
        ranked.append((rank, record, path, features, targets, identifiers))
    ranked.sort(key=lambda entry: entry[0], reverse=True)
    if not ranked or len(ranked) > 1 and ranked[0][0] == ranked[1][0]:
        raise Problem(409, "CATALOG_MATCH_UNRESOLVED", "Dataset selection needed",
                      "No unique compatible regression table matches the reviewed variables and target. "
                      "Specify the dataset, target and required predictors.")
    return ranked[0][1:]


def resolve_catalog(request):
    from .dataset_discovery import _allowed_hosts

    if HOST not in _allowed_hosts():
        raise Problem(403, "DATASET_SOURCE_DISABLED", "Forbidden", "Public catalog access is disabled.")
    if not request.group_features and grouping_requested(request.objective, *request.constraints):
        raise Problem(409, "DATASET_GROUPING_UNRESOLVED", "Dataset grouping needs review",
                      "Confirm the exact predictor headers to use for the requested grouped split before preparing data.")
    try:
        record, path, features, targets, identifiers = _select(request, json.loads(_read("/api/datasets/list"))["data"])
        if request.group_features and not set(request.group_features) <= set(features):
            raise Problem(409, "DATASET_GROUPING_INCOMPATIBLE", "Dataset grouping incompatible",
                          "The selected table does not contain the exact predictor headers required for grouping.")
        identifier = record["uci_id"]
        units = {v["name"]: normalize("NFKC", v["units"]).strip().replace("^", "")
                 for v in record["variables"] if v["role"] != "ID" and v.get("units")}
        if any(not unit or not unit.isprintable() for unit in units.values()):
            raise ValueError("Invalid unit.")
        page = record["repository_url"]
        if not re.fullmatch(re.escape(ROOT) + f"/dataset/{identifier}/[A-Za-z0-9+_.%~-]+", page):
            raise ValueError("Unexpected attribution URL")
        if b'https://creativecommons.org/licenses/by/4.0/legalcode' not in _read(page[len(ROOT):]):
            raise Problem(409, "CATALOG_LICENSE_UNVERIFIED", "License review needed",
                          "The catalog entry does not confirm the supported CC BY 4.0 license.")
        raw = _read(path, limit=MAX_BUNDLE_BYTES)
        if record.get("sha256") and record["sha256"] != sha256(raw).hexdigest():
            raise Problem(409, "CATALOG_CHECKSUM_MISMATCH", "Source changed",
                          "Downloaded bytes differ from the catalog checksum. Review the source version.")
        reader = csv.reader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
        headers = next(reader)
        rows = list(reader)
        if len(rows) != record["num_instances"] or set(headers) != set(features + targets + identifiers):
            raise ValueError("Metadata mismatch")
        source = {"origin": "public_web", "reference": page, "license": "CC BY 4.0",
                  "source_sha256": sha256(raw).hexdigest()}
        source["coverage"] = _profile(record["variables"], headers, rows, features, targets[0])
        group_features = list(request.group_features) if request.group_features else _group_features(request, features, units, headers, rows)
        content = prepare_table(headers, rows, target=targets[0], features=features, source=source,
                                group_features=group_features, reserve_final=True, units=units)
        source = json.loads(content)["source"]
        revision = fingerprint(["catalog-numeric-v1", source, record["name"]])
        return CatalogTable(record["name"], page, revision, content)
    except (OSError, HTTPException) as error:
        raise Problem(503, "CATALOG_UNAVAILABLE", "Catalog unavailable",
                      "The catalog did not respond. Retry dataset preparation later.") from error
    except (AttributeError, KeyError, IndexError, ValueError, TypeError, StopIteration, csv.Error) as error:
        raise Problem(422, "CATALOG_TABLE_UNSUPPORTED", "Dataset validation failed",
                      "Check the catalog metadata, target, numeric columns and importer size limits. "
                      "Select a prepared version if the public table is incompatible.") from error
