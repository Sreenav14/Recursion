"""Pilot-only, value-free replay of rejected structured provider responses.

No raw response, source, prompts, free-text values, unknown keys, or error text
ever leave the adapter callback. Replays preserve the observed parser
disposition, not the exact original response or a candidate implementation.
"""

from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
import json
import re

from pydantic import ValidationError

_MAX_CHARS = 16_384
_MAX_DEPTH = 24
_MAX_NODES = 1_024
_CALLBACK = ContextVar("pilot_rejected_output", default=None)
_SAFE_KEY = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_TYPES = frozenset({"missing", "extra_forbidden", "string_type", "string_too_short",
                    "string_too_long", "list_type", "too_long", "too_short",
                    "literal_error", "value_error", "model_type", "dict_type",
                    "int_type", "float_type", "bool_type", "less_than_equal",
                    "greater_than_equal", "union_tag_invalid"})


def schema_digest(contract):
    return sha256(json.dumps(contract.model_json_schema(), sort_keys=True, separators=(",", ":"),
                             ensure_ascii=True).encode("ascii")).hexdigest()


def diagnostics(error, contract):
    failure = error.__cause__
    if not isinstance(failure, ValidationError):
        return []
    fields = contract.model_fields
    counts = Counter()
    for item in failure.errors(include_url=False, include_context=False, include_input=False):
        loc = item["loc"]
        field = "<root>" if not loc else loc[0] if isinstance(loc[0], str) and loc[0] in fields else "<other>"
        kind = item["type"] if item["type"] in _TYPES else "other"
        counts[(field, kind)] += 1
    return [{"field": field, "kind": kind, "count": count}
            for (field, kind), count in sorted(counts.items())]


def _projection(value, schema):
    known = set()
    safe_literals = set()
    nodes = 0

    def walk(node, depth=0):
        if depth > _MAX_DEPTH:
            raise ValueError("Out of bounds")
        if isinstance(node, list):
            for child in node:
                walk(child, depth+1)
        if isinstance(node, dict):
            for k, child in node.items():
                if k == "properties":
                    known.update(name for name in child if _SAFE_KEY.fullmatch(name))
                if k in {"const", "enum"}:
                    items = child if type(child) is list else [child]
                    safe_literals.update(item for item in items if type(item) is str and _SAFE_KEY.fullmatch(item))
                walk(child, depth+1)

    walk(schema)

    def project(item, depth=0):
        nonlocal nodes
        nodes += 1
        if depth > _MAX_DEPTH or nodes > _MAX_NODES:
            raise ValueError("Out of bounds")
        if type(item) is dict:
            return {(key if key in known else f"<unknown{idx}>"): project(val, depth+1)
                    for idx, (key, val) in enumerate(item.items())}
        if type(item) is list:
            return [project(val, depth+1) for val in item]
        if type(item) is str:
            # Retain only whitespace class and code-point count; never the
            # literal or a provider-generated string. This keeps length errors.
            return item if item in safe_literals else "".join(" " if c.isspace() else "~" for c in item)
        if type(item) is bool:
            return False
        if type(item) is int:
            return 0
        if type(item) is float:
            return 0.0
        return None

    return project(value)


def _candidate(content, contract, reason):
    if type(content) is not str or len(content) > _MAX_CHARS:
        return None
    if reason == "invalid_json":
        try:
            json.loads(content.strip())
        except json.JSONDecodeError as error:
            # Do not retain any input bytes, even if JSON cannot be tokenized.
            # A synthetic marker at the original offset can reproduce some
            # parse errors. Others keep the safe position only.
            return " " * error.pos + "?" if error.msg == "Expecting value" and error.pos == 0 else None
        return None
    if reason == "empty_output":
        return ""
    if reason != "invalid_structure":
        return None
    row = _projection(json.loads(content), contract.model_json_schema())
    output = json.dumps(row, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    return output if len(output) <= _MAX_CHARS else None


def _json_error(content):
    if type(content) is str and len(content) <= _MAX_CHARS:
        try:
            json.loads(content.strip())
        except json.JSONDecodeError as error:
            return {"position": error.pos, "line": error.lineno, "column": error.colno}
        except (ValueError, RecursionError):
            pass
    return None


@contextmanager
def capture_rejected_response(observer):
    token = _CALLBACK.set(observer)
    try:
        yield
    finally:
        _CALLBACK.reset(token)


def record_rejection(content, contract, error, parse):
    observer = _CALLBACK.get()
    if observer is None or error.reason not in ("invalid_structure", "invalid_json", "empty_output"):
        return
    try:
        expected = diagnostics(error, contract)
        position = _json_error(content) if error.reason == "invalid_json" else None
        candidate = _candidate(content, contract, error.reason)
        if candidate is not None:
            try:
                parse(candidate, contract)
            except type(error) as probe:
                if (probe.reason != error.reason or diagnostics(probe, contract) != expected
                        or (position is not None and _json_error(candidate) != position)):
                    candidate = None
            else:
                candidate = None
        observer({"schema_sha256": schema_digest(contract), "reason": error.reason,
                  "diagnostics": expected, "json_position": position, "sanitized_replay": candidate})
    except (ValueError, TypeError, RecursionError, UnicodeError):
        # A hostile or oversized shape must never prevent usage settlement.
        return


def replay_rejection(record, contract, parse):
    """Replay a supported sanitized rejection without calling a model."""
    if record["schema_sha256"] != schema_digest(contract) or type(record["sanitized_replay"]) is not str:
        raise ValueError("No replay under this exact schema")
    try:
        parse(record["sanitized_replay"], contract)
    except RuntimeError as error:
        return (getattr(error, "reason", None) == record["reason"]
                and diagnostics(error, contract) == record["diagnostics"]
                and (record["reason"] != "invalid_json"
                     or _json_error(record["sanitized_replay"]) == record["json_position"]))
    return False
