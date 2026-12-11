"""Decide the next bounded, registered experiment stage from committed evidence."""

from ..kernel import fingerprint


def work_stop_reason(*, used, limit, deadline_reached=False, limit_reason="stage_limit"):
    if deadline_reached:
        return "wall_time_limit"
    if limit is not None and used >= limit:
        return limit_reason
    return None


def repository_successor(lane, receipt, policy):
    if lane == "experiment" and receipt["specialists"]:
        return "specialist", {"review_policy_sha256": policy, "dependency_review_sha256": fingerprint(receipt)}
    return None, {}


def experiment_successor(lane, receipt, fixture):
    if lane not in {"experiment", "adaptive"} or (lane == "adaptive" and fixture.followup is None):
        raise ValueError("The experiment stage is outside the registered policy.")
    if "confirmation" in receipt or "patch" in receipt:
        raise ValueError("Development cannot publish an independent assessment.")
    status = receipt["status"]
    if lane == "experiment" and status == "awaiting_followup":
        if fixture.followup is None or not receipt.get("followup_candidate"):
            raise ValueError("The experiment did not nominate a registered follow-up.")
        return "adaptive", {"initial_experiment_sha256": fingerprint(receipt)}
    if status == "awaiting_confirmation":
        if (fixture.confirm is None or not receipt.get("selected_candidate")
                or (lane == "experiment" and fixture.followup is not None)):
            raise ValueError("The experiment has no registered candidate for confirmation.")
        return "confirmation", {}
    if status not in {"baseline_mismatch", "no_qualifying_candidate"}:
        raise ValueError("The experiment returned an invalid development outcome.")
    return None, {}
