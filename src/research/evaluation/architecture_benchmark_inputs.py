"""Project exact frozen pilot inputs by role; never expose paths to an arm.

A trusted coordinator passes a public pin and the bytes read using its
public-only identity. The independent evaluator gets a separate pin and
credential. This module is not an ACL and must run before guest or model
dispatch; it does not administer object-store permissions.
"""

import hashlib
import hmac
import json
import re
from dataclasses import dataclass

_VERSION = "recursion-intelligence-pilot-v1"
_KINDS = {
    "RET": "retrieval", "ENG": "repository_engineering",
    "FOR": "forecasting", "EVI": "evidence_synthesis",
}
# All labels, rubric answers, and scored confirmation rows stay evaluator-only.
_PRIVATE_KEYS = frozenset({
    "confirmation", "confirmation_features", "qrels", "mandatory",
    "evaluator_only_path", "evaluator_only_sha256", "holdout", "target_values",
})


class PilotInputDenied(ValueError):
    pass


def _family(task):
    if type(task) is not str or not re.fullmatch(r"(RET|ENG|FOR|EVI)-0[1-3]", task):
        raise PilotInputDenied("Unknown task outside the frozen pilot")
    return task[:3]


def _keys(row):
    if isinstance(row, dict):
        for key, val in row.items():
            yield key
            yield from _keys(val)
    elif isinstance(row, list):
        for val in row:
            yield from _keys(val)


def _read(task, digest, payload, *, max_bytes):
    _family(task)
    if (type(digest) is not str or not re.fullmatch(r"[a-f0-9]{64}", digest)
            or type(payload) is not bytes or not 1 <= len(payload) <= max_bytes):
        raise PilotInputDenied("A scoped digest and bounded immutable bytes are required")
    if not hmac.compare_digest(hashlib.sha256(payload).hexdigest(), digest):
        raise PilotInputDenied("Frozen task bytes do not match the approved digest")
    try:
        row = json.loads(payload)
        canonical = (json.dumps(row, sort_keys=True, separators=(",", ":"),
                                ensure_ascii=True, allow_nan=False) + "\n").encode("ascii")
    except (UnicodeError, ValueError, TypeError, RecursionError) as exc:
        raise PilotInputDenied("Invalid frozen task encoding") from exc
    if (canonical != payload or type(row) is not dict or row.get("version") != _VERSION
            or row.get("task") != task):
        raise PilotInputDenied("Noncanonical data or scope changed")
    return row


@dataclass(frozen=True, slots=True)
class PublicPilotInput:
    task: str
    public_sha256: str
    public_bytes: bytes


def public_model_input(task, public_sha256, payload):
    """Fit one approved dossier, with no manifest, hidden pack, or filesystem path."""
    family = _family(task)
    row = _read(task, public_sha256, payload, max_bytes=24 * 1024)
    if ("role" in row or row.get("kind") != _KINDS[family]
            or type(row.get("objective")) is not str or not row["objective"].strip()
            or _PRIVATE_KEYS.intersection(_keys(row))):
        raise PilotInputDenied("A public dossier cannot contain evaluator fields")
    return PublicPilotInput(task, public_sha256, payload)


def independent_evaluator_input(task, evaluator_sha256, payload):
    """This read belongs in the independent evaluator, not the campaign process."""
    row = _read(task, evaluator_sha256, payload, max_bytes=256 * 1024)
    if row.get("role") != "evaluator_only" or "objective" in row:
        raise PilotInputDenied("The evaluator requires its own frozen case or rubric pack")
    return row
