"""Registered independent development policy; no protected or confirmation cases."""

from hashlib import sha256

from ..experiments.restricted_decision import decision_packet
from ..experiments.workspace import ExperimentalWorkspace

CONTRACT_ID = "synthetic-queue-priority-v1"
LAB_WORKSPACE_ID = "91cce7eb-ed65-41c3-a476-c4cdc7396ce3"
FEATURE_NAMES = ("queue_length", "wait_minutes")
PROFILE = "integer-decision-v1"

# Independently authored synthetic policy examples, not fit to a model candidate.
# These are evaluator-only inputs and are never projected to model context.
_CASES = (
    (0, 1, False), (2, 4, False), (3, 7, False), (4, 2, True),
    (7, 1, True), (1, 15, True), (2, 19, True), (0, 22, False),
    (8, 5, True), (3, 11, True), (2, 6, False), (7, 0, False),
    (3, 1, False), (4, 0, False), (5, 9, True), (1, 9, False),
)


def development_cohort():
    return FEATURE_NAMES, [dict(zip(FEATURE_NAMES, (q, w), strict=True)) for q, w, _ in _CASES], [
        label for _, _, label in _CASES]


def baseline_manifest():
    return ExperimentalWorkspace.model_validate({
        "entrypoint": "baseline.py",
        "files": [{"path": "baseline.py", "kind": "source", "content": "queue_length >= 4"}],
        "metric": "Exact Boolean priority classification accuracy",
        "baseline": "Registered queue-length-only rule",
        "acceptance_criterion": "Compare correct predictions on the same independently owned development cases.",
        "representative_inputs": "Bounded integer queue length and waiting time",
    }).manifest()


def public_descriptor():
    names, rows, _ = development_cohort()
    inputs = sha256(decision_packet(names, rows)).hexdigest()
    return {
        "id": CONTRACT_ID,
        "title": "Synthetic queue priority (independent development evaluation)",
        "feature_names": list(names),
        "metric": "accuracy",
        "profile": PROFILE,
        "dataset_sha256": inputs,
        "baseline_version_sha256": baseline_manifest()["version_sha256"],
    }


def require_registered_descriptor(value):
    approved = public_descriptor()
    if type(value) is not dict or value != approved:
        raise ValueError("Registered development contract does not match the approved pin.")
    return approved
