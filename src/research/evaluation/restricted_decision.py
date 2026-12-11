"""Score a restricted decision receipt against evaluator-owned cases."""

import json

from ..experiments.restricted_decision import (
    compile_guest_decision, decision_packet, decision_provenance, restricted_workspace_source,
)
from ..experiments.sandbox import Output
from ..kernel import fingerprint


def score_guest_decisions(receipt, *, source, feature_names, cases, workspace_version=None):
    packet = decision_packet(feature_names, [case.features for case in cases])
    program = compile_guest_decision(source, feature_names)
    if receipt.exit_code or receipt.stderr.text:
        raise ValueError("Candidate did not finish cleanly")
    if any(Output.capture(item.text.encode()) != item for item in (receipt.stdout, receipt.stderr, receipt.artifact)):
        raise ValueError("Candidate receipt checksum or size does not match")
    proof = decision_provenance(source, program, packet)
    if workspace_version is not None:
        proof["workspace_version_sha256"] = workspace_version
    if json.loads(receipt.artifact.text) != proof:
        raise ValueError("Candidate receipt does not match the evaluator's pinned inputs")
    output = receipt.stdout.text.splitlines()
    if len(output) != len(cases) or any(value not in ("0", "1") for value in output):
        raise ValueError("Candidate must return one boolean per case")
    return sum((actual == "1") == case.expected for actual, case in zip(output, cases, strict=True))


def score_restricted_workspace(receipt, *, manifest, expected_version, feature_names, cases):
    source = restricted_workspace_source(manifest, expected_version=expected_version)
    return score_guest_decisions(receipt, source=source, feature_names=feature_names, cases=cases,
                                workspace_version=expected_version)


def compare_restricted_workspaces(*, baseline, candidate, feature_names, cases, runtime_version, image_digest):
    """Compute a comparison from evaluator-owned cases and the approved runtime pin."""
    scores = {}
    for name, (receipt, manifest, version) in (("baseline", baseline), ("candidate", candidate)):
        if (receipt.runtime_version, receipt.image_digest) != (runtime_version, image_digest):
            raise ValueError("Candidate receipt was produced by an unapproved runtime or image")
        scores[name] = {
            "workspace_version_sha256": version,
            "receipt_sha256": fingerprint(receipt.serialize()),
            "correct": score_restricted_workspace(receipt, manifest=manifest, expected_version=version,
                                                    feature_names=feature_names, cases=cases),
        }
    return {**scores, "cases": len(cases), "correct_delta": scores["candidate"]["correct"] - scores["baseline"]["correct"]}
