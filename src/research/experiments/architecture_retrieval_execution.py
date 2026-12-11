"""Exact feature-only RET-03 execution through the native sealed benchmark runner."""

from hashlib import sha256
import hmac
import json
import re

from ..evaluation.architecture_benchmark_inputs import public_model_input
from ..kernel import fingerprint
from .architecture_benchmark_execution import FORECAST_PILOT_BUDGET, _run_feature_pilot

TASK = "RET-03"
PUBLIC_SHA256 = "2a607139fc408a711ebaa1b718938d14b3e4a0feec490f5f89957c602c9c4c41"
QUERY_IDS = tuple(f"C{i:02d}" for i in range(1, 7))
DOCUMENT_IDS = tuple(f"A{i:02d}" for i in range(1, 19))
_TOP_K = 3
_DATA_SCHEMA = fingerprint({"task": TASK, "document_ids": DOCUMENT_IDS, "query_ids": QUERY_IDS, "top_k": _TOP_K})


def retrieval_pilot_guest_input(public_sha256, public_bytes, *, queries):
    """Project only the frozen public documents and separately sealed query text."""
    if public_sha256 != PUBLIC_SHA256:
        raise ValueError("The public pin did not match the preregistered RET-03 dossier")
    dossier = json.loads(public_model_input(TASK, public_sha256, public_bytes).public_bytes)
    documents = dossier.get("documents")
    if (type(documents) is not list or len(documents) != len(DOCUMENT_IDS)
            or dossier.get("candidate_ids") != list(DOCUMENT_IDS)
            or any(type(row) is not dict or row.keys() != {"id", "text"} or row["id"] != doc_id
                   or type(row["text"]) is not str or not 1 <= len(row["text"]) <= 1000 or not row["text"].strip()
                   for doc_id, row in zip(DOCUMENT_IDS, documents, strict=True))):
        raise ValueError("Expected the complete frozen list of public document IDs and text")
    if (type(queries) is not dict or set(queries) != set(QUERY_IDS)
            or any(type(query) is not str or not 1 <= len(query) <= 500 or not query.strip()
                   or any(ord(character) < 32 for character in query)
                   for query in queries.values())):
        raise ValueError("Expected only the six frozen confirmation query feature strings")
    packet = json.dumps({"task": TASK, "documents": documents, "queries": queries},
                        sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")
    if not 1 <= len(packet) <= FORECAST_PILOT_BUDGET.max_dataset_bytes:
        raise ValueError("The public corpus and confirmation features exceeded the unchanged pilot input budget")
    return packet


def decode_retrieval_pilot_predictions(data):
    """Accept exact scoped rankings, never labels, metrics, or candidate self-reports."""
    if type(data) is not bytes or not 1 <= len(data) <= FORECAST_PILOT_BUDGET.max_prediction_bytes:
        raise ValueError("Missing or oversized RET-03 prediction bytes")

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("A prediction query ID is repeated")
            result[key] = value
        return result

    try:
        output = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise ValueError("Invalid sealed RET-03 rank output") from exc
    if type(output) is not dict or set(output) != set(QUERY_IDS):
        raise ValueError("Rank output must report exactly the frozen query IDs")
    allowed = frozenset(DOCUMENT_IDS)
    for ranked in output.values():
        if (type(ranked) is not list or len(ranked) > _TOP_K
                or any(type(doc) is not str or doc not in allowed for doc in ranked)
                or len(set(ranked)) != len(ranked)):
            raise ValueError("Rank output must contain at most three unique frozen document IDs per query")
    return output


async def run_retrieval_pilot(provider, *, scope, attempt_id, manifest, expected_version, public_sha256, public_bytes,
                              queries, query_features_sha256, image_ref, active, approved, host_ready):
    """Stage only independently pinned RET-03 features; execute exactly one native guest."""

    def approved_input():
        if type(query_features_sha256) is not str or not re.fullmatch(r"[a-f0-9]{64}", query_features_sha256):
            raise ValueError("An independently pinned RET-03 features digest is required")
        packet = retrieval_pilot_guest_input(public_sha256, public_bytes, queries=queries)
        if not hmac.compare_digest(sha256(packet).hexdigest(), query_features_sha256):
            raise PermissionError("The projected RET-03 features differ from the independent evaluator pin")
        return packet

    return await _run_feature_pilot(
        provider, scope=scope, attempt_id=attempt_id, manifest=manifest, expected_version=expected_version,
        public_sha256=public_sha256, image_ref=image_ref, active=active, approved=approved, host_ready=host_ready,
        task=TASK, schema=_DATA_SCHEMA, receipt_schema="retrieval-pilot-native-receipt-v1",
        build_input=approved_input, decode_output=decode_retrieval_pilot_predictions,
    )
