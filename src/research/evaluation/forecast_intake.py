"""Prepare fixed-origin monthly numeric development inputs without granting access.

A trusted importer normalizes a verified source to JSON rows with month/value.
Only the feature object and baseline workspace may be delivered to a guest.
Development targets belong exclusively in the evaluator's existing store.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import json
import re
from typing import Literal

from ..experiments.workspace import ExperimentalWorkspace, WorkspaceFile
from .research_metrics import _number, _strict_json

MAX_SOURCE_BYTES = 256 * 1024
MAX_TRAINING_MONTHS = 2400
MAX_DEVELOPMENT_MONTHS = 1000
SEASON = 12

_BASELINE = """import json
from pathlib import Path
import sys


def predict(features):
    observed = [row["value"] for row in features["training"][-12:]]
    if len(observed) != 12:
        raise ValueError("A full final training season is required")
    return [observed[index % 12] for index in range(len(features["forecast_months"]))]


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise ValueError("Expected feature, prediction, and artifact paths")
    features = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    Path(sys.argv[2]).write_text(json.dumps(predict(features), allow_nan=False), encoding="utf-8")
"""


def _month(value: str) -> int:
    if type(value) is not str or re.fullmatch(r"[1-9][0-9]{3}-(?:0[1-9]|1[0-2])", value) is None:
        raise ValueError("Expected a canonical YYYY-MM month")
    return int(value[:4]) * SEASON + int(value[5:]) - 1


def _json(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _pin(body: bytes) -> dict:
    return {"size_bytes": len(body), "sha256": sha256(body).hexdigest()}


@dataclass(frozen=True, slots=True)
class PreparedMonthlyForecast:
    """Unregistered assets. This object is not an approval or guest payload."""

    features: bytes = field(repr=False)
    development_cases: bytes = field(repr=False)
    baseline_manifest: bytes = field(repr=False)
    import_receipt: bytes = field(repr=False)
    baseline_version: str


def prepare_monthly_forecast(
    source: bytes, *, source_sha256: str, first_training_month: str,
    forecast_origin: str, last_development_month: str, metric: Literal["mae", "rmse"],
) -> PreparedMonthlyForecast:
    """Split a bounded, checksum-pinned sorted JSON array at the declared origin."""
    first, cutoff, last = map(_month, (first_training_month, forecast_origin, last_development_month))
    n_train, n_dev = cutoff - first + 1, last - cutoff
    if not SEASON <= n_train <= MAX_TRAINING_MONTHS or not 1 <= n_dev <= MAX_DEVELOPMENT_MONTHS:
        raise ValueError("Training or development extent is outside the declared bounds")
    if type(metric) is not str or metric not in ("mae", "rmse"):
        raise ValueError("Monthly numeric intake supports MAE or RMSE")
    if (type(source) is not bytes or not 0 < len(source) <= MAX_SOURCE_BYTES
            or sha256(source).hexdigest() != source_sha256):
        raise ValueError("Normalized source does not match its bounded SHA-256 pin")
    try:
        rows = _strict_json(source.decode("utf-8"))
    except (ValueError, RecursionError):
        raise ValueError("Expected strict UTF-8 JSON monthly data") from None
    if type(rows) is not list or len(rows) != n_train + n_dev:
        raise ValueError("Source row count is not the declared monthly extent")
    for index, row in enumerate(rows):
        if (type(row) is not dict or row.keys() != {"month", "value"}
                or _month(row["month"]) != first + index or not _number(row["value"])):
            raise ValueError("Expected bounded values and one ordered row for each declared month")

    development = rows[n_train:]
    features = _json({"training": rows[:n_train], "forecast_months": [row["month"] for row in development]})
    cases = _json([{"sample_id": row["month"], "target": row["value"]} for row in development])
    workspace = ExperimentalWorkspace(
        entrypoint="baseline.py",
        files=[WorkspaceFile(path="baseline.py", kind="source", content=_BASELINE)],
        metric=metric,
        baseline="Fixed-origin seasonal naive, using only the final 12 training observations.",
        acceptance_criterion="The independent evaluator compares both lanes on the same frozen development months.",
        representative_inputs="Monthly training observations and ordered forecast month IDs; no development targets.",
    )
    baseline = workspace.manifest()
    baseline_bytes = _json(baseline)
    # Do not treat the source or case digests as guest-facing feature data.
    provenance = _json({
        "schema": "fixed-origin-monthly-development-v1",
        "normalized_source": _pin(source),
        "first_training_month": first_training_month,
        "forecast_origin": forecast_origin,
        "last_development_month": last_development_month,
        "training_count": n_train,
        "development_count": n_dev,
        "season_length": SEASON,
        "metric": metric,
        "features": _pin(features),
        "development_cases": _pin(cases),
        "baseline_manifest": _pin(baseline_bytes),
        "baseline_version": baseline["version_sha256"],
    })
    return PreparedMonthlyForecast(features, cases, baseline_bytes, provenance, baseline["version_sha256"])

