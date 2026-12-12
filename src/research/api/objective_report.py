"""Derive a decision aid from the same scoped evidence as the objective export."""


def _latest_result(row):
    ref = {"iteration": row["iteration"], "candidate_version_sha256": row["candidate_version_sha256"]}
    if row["status"] != "completed":
        waiting = row["status"] in {"queued", "running", "scoring", "reconciling"}
        return {
            **ref, "status": row["status"],
            "conclusion": "The latest iteration has no independent score.",
            "next_step": ("Wait for independent scoring before comparing this candidate." if waiting else
                          "Review the latest stopping reason before authorizing a new attempt."),
        }
    numeric = row.get("numeric_result")
    if numeric:
        metric = numeric["metric"]
        if numeric.get("k") is not None:
            metric = f"{metric} (k={numeric['k']})"
        count = numeric["samples"]
        baseline, candidate = numeric["baseline_score"], numeric["candidate_score"]
        improved = candidate < baseline if numeric["direction"] == "minimize" else candidate > baseline
    else:
        score = row["result"]
        metric, count = "correct predictions", score["cases"]
        baseline, candidate = score["baseline_correct"], score["candidate_correct"]
        improved = candidate > baseline
    outcome = "improved" if improved else "tied" if candidate == baseline else "regressed"
    return {
        **ref, "status": outcome,
        "conclusion": (f"The candidate {outcome} on {metric} across {count} development samples "
                       f"(baseline {baseline}, candidate {candidate})."),
        "next_step": ("Test this exact candidate on an independent holdout before adopting it." if improved else
                      "Retain the baseline and investigate error patterns before revising the candidate."),
    }


def _decision(study, history, missing):
    iterations = (history or {}).get("iterations", [])
    if iterations:
        # Keep failed or pending revisions visible even after an earlier gain.
        return _latest_result(max(iterations, key=lambda row: row["iteration"]))
    selection = study.get("experiment_selection") or {}
    if selection.get("status") == "confirmed_decision_improvement":
        candidate = selection.get("candidate_sha256")
        checks = [selection.get(stage) or {} for stage in ("validation", "holdout")]
        if candidate and all(check.get("candidate_sha256") == candidate
                             and check.get("status") == "development_gain"
                             and type(check.get("case_count")) is int
                             and type(check.get("baseline_correct")) is int
                             and type(check.get("candidate_correct")) is int
                             and 0 <= check["baseline_correct"] < check["candidate_correct"] <= check["case_count"]
                             for check in checks):
            holdout = checks[-1]
            return {
                "status": "confirmed_decision_improvement", "candidate_sha256": candidate,
                "conclusion": (f"The decision rule improved on the supplied validation and holdout cases. "
                               f"It got {holdout['candidate_correct']} of {holdout['case_count']} holdout cases "
                               f"correct compared with {holdout['baseline_correct']} for the baseline."),
                "next_step": "Check whether the supplied cases represent the project's intended use before adoption.",
            }
    if selection.get("status") == "no_qualifying_candidate":
        return {"status": "no_qualifying_candidate", "conclusion": "No decision rule qualified.",
                "next_step": "Retain the baseline and review the failed benchmark stage before revising the rule."}
    if selection.get("status") == "development_gain":
        return {"status": "development_gain", "conclusion": "A development gain lacks complete confirmation.",
                "next_step": "Complete validation and holdout checks on the same rule before adoption."}
    return {
        "status": "unverified",
        "conclusion": "The available evidence does not establish a measured improvement.",
        "next_step": ("Supply the missing required resources or revise the project scope." if missing else
                      "Review the proposed tests against the success criteria and collect independent evidence."),
    }


def objective_summary(study, history):
    """Treat quotation matches as traceability checks, never as proof of a claim."""
    sources = [*study.get("collected_project_sources", []), *study.get("collected_public_sources", [])]
    for specialist in study.get("specialists", []):
        sources.extend(specialist.get("evidence", []))
    retained = {source["id"] for source in sources if source.get("id")}
    missing = [row["resource"] for row in study.get("resource_matches", [])
               if row.get("required") and retained.isdisjoint(row.get("source_ids") or []) and row.get("resource")]
    claims = [claim for audit in study.get("citation_audit", []) for claim in audit.get("claims", [])]
    unchecked = [claim for claim in claims if claim.get("quote_matched") is not True
                 or claim.get("evidence_id") not in retained]
    decision = _decision(study, history, missing)
    undelivered = [row["resource"] for row in study.get("resource_matches", [])
                   if row.get("required") and row.get("resource") and row.get("reviewed_by") == []
                   and not retained.isdisjoint(row.get("source_ids") or [])]
    if undelivered:
        decision["undelivered_required_sources"] = undelivered
        decision["next_step"] = (
            "Review the collected passages that did not reach a completed assignment. " + decision["next_step"])
    conflicts = (study.get("shared_memory") or {}).get("conflicts", [])
    pending = sum(issue.get("status") == "unresolved" for issue in conflicts)
    if pending:
        decision["unresolved_disagreements"] = pending
        decision["next_step"] = "Review conflicting findings against the original evidence. " + decision["next_step"]
    return {
        **decision,
        "missing_required_sources": missing,
        "quotation_checks": {"matched": len(claims) - len(unchecked), "unverified": len(unchecked)},
        "unverified_source_ids": sorted({claim["evidence_id"] for claim in unchecked if claim.get("evidence_id")}),
    }
