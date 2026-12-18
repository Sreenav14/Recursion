"""Derive a decision aid from the same scoped evidence as the objective export."""
from hashlib import sha256
from math import isfinite, ulp
import re

from ..kernel.research_contracts import ObjectExecutionScore, RestrictedExecutionResult


def _digest(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def _measurement(row):
    """Only export a comparison supported by two separate evaluator receipts."""
    numeric = row.get("numeric_result")
    result = row.get("result")
    if (numeric is None) == (result is None):
        return None
    raw = numeric if numeric is not None else result
    if not isinstance(raw, dict):
        return None
    contract = ObjectExecutionScore if numeric is not None else RestrictedExecutionResult
    try:
        score = contract.model_validate({key: raw[key] for key in contract.model_fields if key in raw})
    except ValueError:
        return None
    if score.baseline_receipt_sha256 == score.candidate_receipt_sha256:
        return None
    if isinstance(score, RestrictedExecutionResult):
        return "correct predictions", score.cases, score.baseline_correct, score.candidate_correct, "maximize"
    ranking = score.metric in {"recall_at_k", "ndcg_at_k"}
    baseline, candidate = score.baseline_score, score.candidate_score
    delta = score.candidate_minus_baseline
    if (ranking != (score.k is not None) or score.direction != ("maximize" if ranking else "minimize")
            or min(baseline, candidate) < 0 or max(baseline, candidate) > (1 if ranking else 2e12)
            or (delta > 0) != (candidate > baseline) or (delta < 0) != (candidate < baseline)
            or abs(delta - (candidate - baseline)) > 8 * ulp(1.0) * max(1, baseline, candidate)):
        return None
    return score.metric, score.samples, baseline, candidate, score.direction


def _latest_result(row):
    ref = {"iteration": row["iteration"]}
    if _digest(row.get("candidate_version_sha256")):
        ref["candidate_version_sha256"] = row["candidate_version_sha256"]
    if row["status"] != "completed":
        waiting = row["status"] in {"queued", "running", "scoring", "reconciling"}
        return {
            **ref, "status": row["status"],
            "conclusion": "The latest iteration has no independent score.",
            "next_step": ("Wait for independent scoring before comparing this candidate." if waiting else
                          "Review the latest stopping reason before authorizing a new attempt."),
        }
    measurement = _measurement(row)
    if (measurement is None or "candidate_version_sha256" not in ref
            or row.get("baseline_version_sha256") == ref["candidate_version_sha256"]):
        return {
            **ref, "status": "unverified",
            "conclusion": "The latest iteration lacks a consistent independent comparison.",
            "next_step": "Check the candidate version, metric and separate baseline and candidate receipts before drawing conclusions.",
        }
    metric, count, baseline, candidate, direction = measurement
    comparison = {"metric": metric, "direction": direction, "samples": count,
                  "baseline": baseline, "candidate": candidate, "split": "development"}
    if row.get("numeric_result") and row["numeric_result"].get("k") is not None:
        comparison["k"] = row["numeric_result"]["k"]
        metric = f"{metric} (k={comparison['k']})"
    gain = baseline - candidate if direction == "minimize" else candidate - baseline
    comparison["absolute_improvement"] = gain
    if baseline > 0:
        relative = gain / baseline
        if isfinite(relative):
            comparison["relative_improvement"] = relative
    improved = gain > 0
    outcome = "improved" if improved else "tied" if candidate == baseline else "regressed"
    return {
        **ref, "status": outcome,
        "comparison": comparison,
        "limitations": ["This comparison covers the development samples only. It does not demonstrate a gain on unseen data.",
                        "A measured improvement alone does not establish that all objective criteria were met."],
        "conclusion": (f"The candidate {outcome} on {metric} across {count} development samples "
                       f"(baseline {baseline}, candidate {candidate})."),
        "next_step": ("Test this exact candidate on an independent holdout before adopting it." if improved else
                      "Retain the baseline and investigate error patterns before revising the candidate."),
    }


def _decision(study, history):
    iterations = (history or {}).get("iterations", [])
    if iterations:
        numbers = [row.get("iteration") for row in iterations if isinstance(row, dict)]
        if (len(numbers) != len(iterations) or any(type(n) is not int or n < 1 for n in numbers)
                or len(set(numbers)) != len(numbers)):
            return {"status": "unverified", "conclusion": "The experiment history has ambiguous iteration numbers.",
                    "next_step": "Reconcile the iteration records before comparing candidates."}
        # Keep failed or pending revisions visible even after an earlier gain.
        # Preserve the best recorded gain among like-for-like rounds, rather
        # than replacing it with the status of an unmeasured revision.
        latest = max(iterations, key=lambda row: row["iteration"])
        decision = _latest_result(latest)
        # A positive delta and the independently recorded stop decision are
        # different facts. In particular a small gain may miss the frozen bar.
        if ("comparison" in decision
                and _digest(latest.get("baseline_version_sha256"))
                and latest.get("stopping_reason") == "iteration_limit_without_threshold_improvement"):
            decision["conclusion"] += (
                " The approved improvement threshold was not reached before the iteration limit. "
                "The baseline was retained."
            )
            decision["next_step"] = "Keep the baseline. Review development errors before proposing a new experiment."
            decision["selection"] = "baseline"
        elif ("comparison" in decision and decision["status"] == "improved"
              and _digest(latest.get("baseline_version_sha256"))
              and latest.get("stopping_reason") == "development_improvement_threshold_met"
              and latest.get("revision_decision") == {
                  "action": "stop", "reason": "development_improvement_threshold_met",
              }):
            decision["selection"] = "candidate"
            decision["conclusion"] += " The recorded development stopping decision kept this candidate."
        elif latest.get("stopping_reason") == "revision_request_not_completed" and "comparison" in decision:
            decision["limitations"].append("The revision did not complete. No final selection was verified.")
            decision["next_step"] = "Review why the revision did not complete before authorizing another attempt."
        comparable = []
        baseline_version = latest.get("baseline_version_sha256")
        if _digest(baseline_version):
            for row in iterations:
                if row.get("baseline_version_sha256") != baseline_version or row.get("status") != "completed":
                    continue
                outcome = _latest_result(row)
                if "comparison" not in outcome:
                    continue
                comparison = outcome["comparison"]
                signature = (comparison["metric"], comparison.get("k"), comparison["samples"],
                             comparison["direction"], comparison["baseline"])
                comparable.append((signature, outcome))
        if (decision["status"] in {"failed", "cancelled", "blocked"}
                and "selection" not in decision and comparable):
            previous = max((outcome for _, outcome in comparable), key=lambda outcome: outcome["iteration"])
            decision["previous_development_result"] = {
                "iteration": previous["iteration"], "candidate_version_sha256": previous["candidate_version_sha256"],
                "baseline_version_sha256": baseline_version, "comparison": previous["comparison"],
            }
            decision["limitations"] = [*decision.get("limitations", []),
                "The earlier development comparison is still available. "
                "No final selection was verified for the latest attempt."]
        # No common cohort identity is exported here. Restrict the summary to
        # matching recorded comparator versions and scoring shapes, and never
        # claim this ranking constitutes a new independent evaluation.
        if comparable and len({signature for signature, _ in comparable}) == 1:
            # Gains can round to the same float even when candidate scores differ.
            sign = 1 if comparable[0][1]["comparison"]["direction"] == "maximize" else -1
            best = max((outcome for _, outcome in comparable),
                       key=lambda outcome: (sign * outcome["comparison"]["candidate"], -outcome["iteration"]))
            if best["status"] == "improved":
                decision["retained_development_result"] = {
                    "iteration": best["iteration"], "candidate_version_sha256": best["candidate_version_sha256"],
                    "comparison": best["comparison"], "baseline_version_sha256": baseline_version,
                    "assessment": "recorded_development_comparison",
                }
                if best["iteration"] != latest["iteration"]:
                    decision["limitations"] = [*decision.get("limitations", []),
                        "An earlier independently scored candidate improved under the recorded development comparison. "
                        "The latest attempt does not replace that evidence; holdout performance is unverified."]
                    if decision.get("selection") != "baseline":
                        decision["next_step"] += " Review the earlier development comparison before making a new selection."
        return decision
    selection = study.get("experiment_selection") or {}
    if selection.get("status") == "confirmed_decision_improvement":
        candidate = selection.get("candidate_sha256")
        checks = [selection.get(stage) or {} for stage in ("validation", "holdout")]
        cohorts = [selection.get("cohort_sha256"), *(check.get("cohort_sha256") for check in checks)]
        if (_digest(candidate) and all(map(_digest, cohorts)) and len(set(cohorts)) == 3
                and all(check.get("candidate_sha256") == candidate
                             and check.get("status") == "development_gain"
                             and type(check.get("case_count")) is int
                             and type(check.get("baseline_correct")) is int
                             and type(check.get("candidate_correct")) is int
                             and 0 <= check["baseline_correct"] < check["candidate_correct"] <= check["case_count"]
                             for check in checks)):
            holdout = checks[-1]
            return {
                "status": "confirmed_decision_improvement", "candidate_sha256": candidate,
                "limitations": ["The result applies to the supplied validation and holdout cases. Other workloads remain untested."],
                "conclusion": (f"The decision rule improved on the supplied validation and holdout cases. "
                               f"It got {holdout['candidate_correct']} of {holdout['case_count']} holdout cases "
                               f"correct compared with {holdout['baseline_correct']} for the baseline."),
                "next_step": "Check whether the supplied cases represent the project's intended use before adoption.",
            }
    if selection.get("status") == "no_qualifying_candidate":
        return {"status": "no_qualifying_candidate", "conclusion": "No decision rule qualified.",
                "next_step": "Retain the baseline and review the failed benchmark stage before revising the rule."}
    if (selection.get("status") == "development_gain" and _digest(selection.get("candidate_sha256"))
            and _digest(selection.get("cohort_sha256"))):
        return {"status": "development_gain", "conclusion": "A development gain lacks complete confirmation.",
                "next_step": "Complete validation and holdout checks on the same rule before adoption."}
    synthesis = _conceptual_synthesis(study.get("synthesis"))
    if synthesis is not None:
        verdicts = synthesis["criterion_verdicts"]
        review_needed = (study.get("research_status") == "partial"
                         or any(row["verdict"] != "met" for row in verdicts))
        return {
            "status": "answer_needs_review" if review_needed else "answer_produced",
            "conclusion": synthesis["answer"],
            "reasoning": list(synthesis["reasoning"]),
            "limitations": list(synthesis["limitations"]),
            "criterion_verdicts": verdicts,
            "assessment": "model_self_check",
            "next_step": ("Review the unresolved criteria before relying on the answer." if review_needed else
                          "Review the reasoning and assumptions before applying the answer."),
        }
    return {
        "status": "unverified",
        "conclusion": ("The research has no verified experimental result." if study.get("execution_status") == "blocked"
                       else "The available findings have not been consolidated into a supported final answer."),
        "next_step": "Review the available findings, unresolved requirements and requested success criteria.",
    }


def _conceptual_synthesis(value):
    if not isinstance(value, dict) or value.get("assessment") != "model_self_check":
        return None
    verdicts = value.get("criterion_verdicts")
    if not isinstance(verdicts, list) or not 1 <= len(verdicts) <= 6 or any(
        not isinstance(row, dict) or not isinstance(row.get("criterion"), str) or not row["criterion"].strip()
        or len(row["criterion"]) > 1200 for row in verdicts
    ):
        return None
    from pydantic import ValidationError

    from ..orchestration.objective_research import ObjectiveSynthesis

    try:
        parsed = ObjectiveSynthesis.model_validate({
            "answer": value.get("answer"), "reasoning": value.get("reasoning"), "limitations": value.get("limitations"),
            "criterion_verdicts": [{k: v for k, v in row.items() if k != "criterion"} for row in verdicts],
        })
    except ValidationError:
        return None
    if [row.criterion_index for row in parsed.criterion_verdicts] != list(range(len(verdicts))):
        return None
    return parsed.model_dump(exclude={"criterion_verdicts"}) | {"criterion_verdicts": [
        row.model_dump() | {"criterion": stored["criterion"]}
        for row, stored in zip(parsed.criterion_verdicts, verdicts, strict=True)
    ]}


def _retained_sources(study):
    def records(value):
        return (row for row in value if isinstance(row, dict)) if isinstance(value, list) else ()

    sources = [*records(study.get("collected_project_sources")), *records(study.get("collected_public_sources"))]
    for specialist in records(study.get("specialists")):
        sources.extend(records(specialist.get("evidence")))
    for source in sources:
        if not isinstance(source.get("id"), str) or not source["id"]:
            continue
        # Preserve legacy receipts that did not record a digest. A receipt
        # that does claim one must retain the exact bytes to count as a source.
        if "excerpt_sha256" in source:
            excerpt = source.get("excerpt")
            if not isinstance(excerpt, str):
                continue
            try:
                if sha256(excerpt.encode("utf-8")).hexdigest() != source["excerpt_sha256"]:
                    continue
            except UnicodeEncodeError:
                continue
        yield source


def revalidate_citation_audit(study):
    """Project current citation matches without changing the historical audit."""
    if not isinstance(study.get("citation_audit"), list):
        return study
    from ..orchestration.objective_research import matches_evidence_quote

    excerpts_by_id = {}
    for source in _retained_sources(study):
        excerpt = source.get("excerpt")
        if isinstance(excerpt, str):
            excerpts_by_id.setdefault(source["id"], []).append(excerpt)
    audits = []
    for audit in study["citation_audit"]:
        if not isinstance(audit, dict) or not isinstance(audit.get("claims"), list):
            audits.append(audit)
            continue
        claims = []
        for claim in audit["claims"]:
            if isinstance(claim, dict) and claim.get("quote_matched") is True:
                evidence_id = claim.get("evidence_id")
                excerpts = excerpts_by_id.get(evidence_id, []) if isinstance(evidence_id, str) else []
                if not any(matches_evidence_quote(claim.get("quote"), excerpt) for excerpt in excerpts):
                    claim = {**claim, "quote_matched": False}
            claims.append(claim)
        projection = {**audit, "claims": claims}
        matched = sum(isinstance(claim, dict) and claim.get("quote_matched") is True for claim in claims)
        if "matching_quotes" in audit:
            projection["matching_quotes"] = matched
        if "unverified_citations" in audit:
            projection["unverified_citations"] = len(claims) - matched
        audits.append(projection)
    return {**study, "citation_audit": audits}


def objective_summary(study, history):
    """Treat quotation matches as traceability checks, never as proof of a claim."""
    retained_sources = tuple(_retained_sources(study))
    retained = {source["id"] for source in retained_sources}
    missing = [row["resource"] for row in study.get("resource_matches", [])
               if row.get("required") and row.get("status") != "evaluator_input" and retained.isdisjoint(row.get("source_ids") or []) and row.get("resource")]
    projected = revalidate_citation_audit(study)
    claims = [claim for audit in projected.get("citation_audit", []) for claim in audit.get("claims", [])]
    unchecked = [claim for claim in claims if claim.get("quote_matched") is not True]
    decision = _decision(study, history)
    limits = decision.setdefault("limitations", [])
    if not limits and decision.get("assessment") != "model_self_check":
        limits.append("The available evidence is insufficient for a verified conclusion.")
    if missing:
        limits.append("Some required resources lack a retained source. Conclusions depending on them remain open.")
        decision["next_step"] = "Supply the missing required resources or revise the scope. " + decision["next_step"]
    if claims:
        limits.append("A matching quotation establishes the wording of a passage. Its relevance and interpretation still require review.")
    if any(source.get("source_kind") == "pdf_extracted_passage" for source in retained_sources):
        limits.append(
            "A matching quotation from a retained PDF excerpt verifies wording on its identified page, "
            "not full-document review or independent validation."
        )
    if unchecked:
        decision["next_step"] += " Check unmatched quotations against the original sources."
    undelivered = [row["resource"] for row in study.get("resource_matches", [])
                   if row.get("required") and row.get("resource") and row.get("reviewed_by") == []
                   and not retained.isdisjoint(row.get("source_ids") or [])]
    if undelivered:
        limits.append("Some required passages did not reach a specialist who completed the assignment.")
        decision["undelivered_required_sources"] = undelivered
        decision["next_step"] = (
            "Review the collected passages that did not reach a completed assignment. " + decision["next_step"])
    conflicts = (study.get("shared_memory") or {}).get("conflicts", [])
    pending = sum(issue.get("status") == "unresolved" for issue in conflicts)
    if pending:
        limits.append("Specialists reported conflicting findings or changes to the source evidence.")
        decision["unresolved_disagreements"] = pending
        decision["next_step"] = "Review conflicting findings against the original evidence. " + decision["next_step"]
    symbolic = []
    from ..evaluation.symbolic_identity import verify_polynomial_identity

    for audit in study.get("citation_audit", []):
        receipt = audit.get("symbolic_identity")
        if type(receipt) is not dict:
            continue
        checked = verify_polynomial_identity(receipt.get("left"), receipt.get("right"))
        symbolic.append(checked if checked == receipt else {
            "status": "unverified_receipt", "scope": "The stored symbolic receipt could not be reproduced."})
    symbolic_pending = any(check["status"] != "verified_identity" for check in symbolic)
    if symbolic:
        decision["symbolic_checks"] = symbolic
        limits.append("Symbolic checks establish only the submitted rational polynomial equalities, not a complete proof.")
    if symbolic_pending:
        decision["next_step"] += " Resolve failed or unsupported symbolic checks."
    if decision.get("assessment") == "model_self_check" and (missing or unchecked or undelivered or pending or symbolic_pending):
        decision["status"] = "answer_needs_review"
    return {
        **decision,
        "missing_required_sources": missing,
        "quotation_checks": {"matched": len(claims) - len(unchecked), "unverified": len(unchecked)},
        "unverified_source_ids": sorted({claim["evidence_id"] for claim in unchecked if isinstance(claim.get("evidence_id"), str) and claim["evidence_id"]}),
    }
