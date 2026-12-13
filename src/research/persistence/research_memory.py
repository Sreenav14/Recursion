"""Read scoped, terminal research outcomes without exposing raw evaluator inputs."""

from ..kernel import fingerprint
from ..kernel.research_contracts import ResearchMemory


def prior_research_findings(receipts):
    """Project only safe textual leads from a retained study, never raw artifacts."""
    if not isinstance(receipts, list) or not receipts or not isinstance(receipts[0], dict):
        return None
    study = receipts[0]
    if study.get("review_kind") != "live_objective_study":
        return None
    candidates = []
    synthesis = study.get("synthesis")
    if isinstance(synthesis, dict) and synthesis.get("assessment") == "model_self_check":
        candidates.append(synthesis.get("answer"))
        for field in ("reasoning", "limitations"):
            if isinstance(synthesis.get(field), list):
                candidates.extend(synthesis[field])
    if isinstance(study.get("hypotheses"), list):
        candidates.extend(item.get("hypothesis") for item in study["hypotheses"] if isinstance(item, dict))
    # Match the existing bounded Insight contract; preserve whole statements.
    # The original receipt remains the authority and is never rewritten.
    leads = list(dict.fromkeys(value.strip() for value in candidates
                               if isinstance(value, str) and 0 < len(value.strip()) <= 600))
    return leads[:6] or None


def research_memory(cursor, scope, *, plan_id=None):
    cursor.execute("""
        SELECT i.id, i.plan_sha256, i.plan->>'objective', i.plan->>'domain',
            CASE WHEN r.plan_id IS NOT NULL THEN
                CASE WHEN r.control_state = 'cancelled' THEN 'cancelled'
                     WHEN 'wall_time_limit' IN (e.last_error_code, c.last_error_code, a.last_error_code,
                                                f.last_error_code, j.last_error_code) THEN 'wall_time_limit'
                     WHEN r.admission_stop IS NOT NULL THEN r.admission_stop
                     WHEN 'failed' IN (e.status, c.status, a.status, f.status, j.status) THEN 'failed'
                     WHEN r.objective_review THEN coalesce(
                          r.investigation_evidence#>>'{experiment_selection,status}',
                          CASE r.investigation_evidence->>'research_status'
                            WHEN 'awaiting_guidance' THEN 'awaiting_guidance'
                            WHEN 'partial' THEN 'partial_research' END,
                          CASE r.investigation_evidence->>'execution_status'
                            WHEN 'blocked' THEN 'execution_blocked'
                            WHEN 'unverified' THEN 'investigation_unverified'
                            ELSE 'objective_review_completed' END)
                     WHEN r.analysis_sha256 IS NOT NULL THEN 'static_review_completed'
                     WHEN c.status = 'succeeded' THEN r.confirmation_evidence->>'status'
                     ELSE coalesce(r.adaptive_evidence, r.experiment_evidence)->>'status' END
                 ELSE coalesce(report.result, draft.stop_reason) END,
            CASE WHEN r.control_state = 'cancelled' OR r.admission_stop IS NOT NULL
                      OR 'failed' IN (e.status, c.status, a.status, f.status, j.status) THEN 'run_status'
                 WHEN r.objective_review AND r.investigation_evidence#>>'{experiment_selection,status}' = 'confirmed_decision_improvement'
                      THEN 'independent'
                 WHEN r.objective_review AND r.investigation_evidence#>>'{experiment_selection,status}' IS NOT NULL
                      THEN 'development'
                 WHEN r.analysis_sha256 IS NOT NULL OR r.objective_review THEN 'static'
                 WHEN c.status = 'succeeded' OR report.result IS NOT NULL THEN 'independent'
                 ELSE 'development' END,
            CASE WHEN r.plan_id IS NOT NULL THEN
                jsonb_build_array(r.investigation_evidence, r.experiment_evidence, r.adaptive_evidence,
                                  r.specialist_evidence, r.confirmation_evidence)
                 WHEN report.result IS NOT NULL THEN jsonb_build_array(report.report_fingerprint)
                 ELSE jsonb_build_array(draft.control_version, draft.status, draft.results) END
        FROM ar.research_intakes i
        LEFT JOIN ar.research_runs r ON (r.workspace_id, r.project_id, r.plan_id) = (i.workspace_id, i.project_id, i.id)
        LEFT JOIN ar.jobs e ON (e.workspace_id, e.project_id, e.id) = (r.workspace_id, r.project_id, r.experiment_job_id)
        LEFT JOIN ar.jobs j ON (j.workspace_id, j.project_id, j.id) = (r.workspace_id, r.project_id, r.investigation_job_id)
        LEFT JOIN ar.jobs c ON (c.workspace_id, c.project_id, c.id) = (r.workspace_id, r.project_id, r.confirmation_job_id)
        LEFT JOIN ar.jobs a ON (a.workspace_id, a.project_id, a.id) = (r.workspace_id, r.project_id, r.adaptive_job_id)
        LEFT JOIN ar.jobs f ON (f.workspace_id, f.project_id, f.id) = (r.workspace_id, r.project_id, r.specialist_job_id)
        LEFT JOIN ar.research_campaign_links l ON (l.workspace_id, l.project_id, l.plan_id) = (i.workspace_id, i.project_id, i.id)
        LEFT JOIN ar.draft_research draft ON (draft.workspace_id, draft.project_id, draft.campaign_id) =
            (l.workspace_id, l.project_id, l.campaign_id) AND draft.status IN ('completed', 'failed', 'cancelled')
        LEFT JOIN LATERAL (
            SELECT p.outcome AS result, p.published_summary->>'fingerprint' AS report_fingerprint
            FROM ar.reports p
            WHERE (p.workspace_id, p.project_id, p.campaign_id) = (l.workspace_id, l.project_id, l.campaign_id)
                AND p.published_summary->>'verification_status' = 'independently_evaluated'
            ORDER BY p.revision DESC LIMIT 1
        ) report ON true
        WHERE (i.workspace_id, i.project_id) = (%s, %s)
            AND (%s::uuid IS NULL OR i.id = %s)
            AND (report.result IS NOT NULL OR draft.campaign_id IS NOT NULL OR (r.plan_id IS NOT NULL AND NOT EXISTS (
                SELECT FROM ar.jobs active WHERE (active.workspace_id, active.project_id) = (r.workspace_id, r.project_id)
                    AND active.id IN (r.investigation_job_id, r.experiment_job_id, r.confirmation_job_id,
                                      r.specialist_job_id, r.adaptive_job_id)
                    AND active.status IN ('queued', 'running', 'reconciling')
            )))
        ORDER BY i.created_at DESC, i.id DESC LIMIT 20
    """, (scope.workspace_id, scope.project_id, plan_id, plan_id))
    outcomes = {"cancelled", "wall_time_limit", "stage_limit", "failed", "static_review_completed", "objective_review_completed",
                "execution_blocked", "investigation_unverified", "awaiting_guidance", "partial_research",
                "confirmed_improvement", "keep_baseline", "baseline_mismatch", "no_qualifying_candidate",
                "verified_improvement", "no_verified_improvement", "inconclusive",
                "development_gain", "confirmed_decision_improvement", "development_target_met", "development_review_failed", "round_limit", "candidate_limit",
                "no_new_candidates", "campaign_resource_limit"}
    return [ResearchMemory(plan_id=identity, plan_sha256=digest, objective=goal, domain=method,
                           outcome=("confirmed_improvement" if outcome == "confirmed_reduction_in_fixture_calls"
                                    else outcome if outcome in outcomes else "inconclusive"),
                           evidence=level, receipt_sha256=fingerprint([digest, outcome, level, receipts]),
                           findings=(prior_research_findings(receipts)
                                     if plan_id is not None and level != "run_status" else None))
            for identity, digest, goal, method, outcome, level, receipts in cursor.fetchall()]
