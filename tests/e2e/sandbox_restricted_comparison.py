"""Run a pinned, synthetic baseline/candidate comparison in two isolated guests.

This is a direct acceptance test, not application dispatch or a private holdout.
"""

import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
from uuid import uuid4

from research.evaluation.decision_rules import DecisionCase
from research.evaluation.restricted_feedback import score_restricted_development
from research.experiments.restricted_candidate import RestrictedCandidateApproval, dispatch_restricted_candidate
from research.experiments.restricted_decision import decision_packet
from research.experiments.microsandbox_local import MicrosandboxLocal, _IMAGE_DIGEST, _VERSION
from research.experiments.workspace import ExperimentalWorkspace
from research.kernel import Scope, fingerprint
from workers.execution.sandbox_fixtures import resources_available


FEATURES = ("stock", "pending")
INPUTS = ((0, 0), (2, 0), (2, 6), (5, 0), (0, 4), (7, 0))
EXPECTED = (True, True, False, False, False, False)


def workspace(source, *, parent=None):
    return ExperimentalWorkspace.model_validate({
        "entrypoint": "decision.py",
        "files": [{"path": "decision.py", "kind": "source", "content": source}],
        "metric": "Correct decisions",
        "baseline": "Fixed stock threshold",
        "acceptance_criterion": "More correct decisions on the same six cases",
        "representative_inputs": "Six reviewed synthetic QA cases",
    }).manifest(parent)


class GuardedTrial(MicrosandboxLocal):
    def __init__(self, home):
        super().__init__()
        self.home = home

    async def run_restricted_workspace(self, attempt_id, **request):
        if not resources_available(self.home):
            raise SystemExit("Comparison deferred by the existing host resource guard.")
        return await super().run_restricted_workspace(attempt_id, **request)


async def compare(home):
    rows = [dict(zip(FEATURES, row, strict=True)) for row in INPUTS]
    baseline = workspace("stock < 3")
    candidate = workspace("stock < 3 and pending < 3", parent=baseline["version_sha256"])
    approval = RestrictedCandidateApproval(
        scope=Scope(workspace_id=uuid4(), project_id=uuid4()), plan_id=uuid4(), evaluation_id=uuid4(),
        baseline_version=baseline["version_sha256"], candidate_version=candidate["version_sha256"],
        feature_names=FEATURES, input_sha256=sha256(decision_packet(FEATURES, rows)).hexdigest(),
        runtime_version=_VERSION, image_digest=_IMAGE_DIGEST,
    )
    # Synthetic in-process approval only; this harness does not claim a database lease
    # or start an application run.
    evidence = await dispatch_restricted_candidate(
        approval=approval, baseline=baseline, candidate=candidate, rows=rows,
        provider=GuardedTrial(home), is_active=lambda requested: requested is approval,
    )
    cases = [DecisionCase(features=row, expected=label) for row, label in zip(rows, EXPECTED, strict=True)]
    result = score_restricted_development(
        approval=approval, baseline=baseline, candidate=candidate, receipts=evidence, development_cases=cases,
    )
    if (result.baseline_correct, result.candidate_correct, result.cases) != (4, 6, 6):
        raise RuntimeError("Synthetic comparison did not match its pinned expected result.")
    delta = result.candidate_correct - result.baseline_correct
    return {
        "baseline": {"attempt_id": str(approval.attempt_id("baseline")), "correct": result.baseline_correct,
                     "receipt_sha256": result.baseline_receipt_sha256, "workspace_version_sha256": approval.baseline_version},
        "candidate": {"attempt_id": str(approval.attempt_id("candidate")), "correct": result.candidate_correct,
                      "receipt_sha256": result.candidate_receipt_sha256, "workspace_version_sha256": approval.candidate_version},
        "scope": "synthetic_qa", "cases": result.cases, "correct_delta": delta,
        "runtime_version": _VERSION, "image_digest": _IMAGE_DIGEST,
        "cohort_sha256": fingerprint({"features": FEATURES, "inputs": INPUTS, "expected": EXPECTED}),
        "percentage_point_gain": round(100 * delta / result.cases, 2),
        "next_step": result.next_step(current_iteration=1, iteration_limit=2),
    }

def main():
    home_setting = os.environ.get("MSB_HOME")
    expected_home = (Path.cwd() / ".local" / "microsandbox-0.8.4-trial" / "home").resolve()
    if not home_setting or Path(home_setting).resolve() != expected_home or not expected_home.is_dir():
        raise SystemExit("Run from the repository root with the pinned local Microsandbox trial home.")
    print(json.dumps(asyncio.run(compare(expected_home)), sort_keys=True))


if __name__ == "__main__":
    main()
