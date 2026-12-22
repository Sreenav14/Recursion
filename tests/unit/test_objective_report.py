import unittest

from research.api.objective_report import objective_summary


def _conceptual_study(verdict):
    return {"synthesis": {"answer": "Prefer an append-only log when replay matters.",
                          "reasoning": ["The log records changes in order."], "limitations": [],
                          "assessment": "model_self_check", "criterion_verdicts": [
                              {"criterion_index": 0, "criterion": "Explain recovery", "verdict": verdict,
                               "reason": "The answer describes ordered changes."}]}}


class ObjectiveReportTests(unittest.TestCase):
    def test_malformed_saved_citation_records_do_not_hide_the_report(self):
        from research.api.objective_report import objective_summary

        for audit in (None, [None, {"claims": None}, {"claims": ["truncated", {"quote_matched": False}]}]):
            with self.subTest(audit=audit):
                study = {"citation_audit": audit}
                summary = objective_summary(study, [])
                self.assertEqual(summary["quotation_checks"]["matched"], 0)
                self.assertTrue(any("malformed" in item for item in summary["limitations"]))
                self.assertIs(study["citation_audit"], audit)

    def test_report_leads_with_conceptual_answer_and_identifies_self_check(self):
        for verdict, status in (("met", "answer_produced"), ("uncertain", "answer_needs_review")):
            with self.subTest(verdict=verdict):
                study = _conceptual_study(verdict)
                summary = objective_summary(study, None)
                self.assertEqual(summary["status"], status)
                self.assertEqual(summary["conclusion"], study["synthesis"]["answer"])
                self.assertEqual(summary["reasoning"], study["synthesis"]["reasoning"])
                self.assertEqual(summary["assessment"], "model_self_check")
                self.assertNotIn("comparison", summary)

    def test_synthesis_reopens_when_source_receipts_are_missing(self):
        study = _conceptual_study("met")
        study["resource_matches"] = [{"resource": "Required evidence", "required": True, "source_ids": []}]
        self.assertEqual(objective_summary(study, None)["status"], "answer_needs_review")
        study["resource_matches"] = []
        study["citation_audit"] = [{"claims": [{"quote_matched": False, "evidence_id": "missing"}]}]
        self.assertEqual(objective_summary(study, None)["status"], "answer_needs_review")

    def test_changed_required_receipt_reopens_synthesis_without_a_citation(self):
        from hashlib import sha256

        excerpt = "Measurements supported the finding only for one cohort."
        source = {"id": "primary", "excerpt": excerpt, "excerpt_sha256": sha256(excerpt.encode()).hexdigest()}
        study = _conceptual_study("met")
        study["resource_matches"] = [
            {"resource": "Required evidence", "required": True, "source_ids": ["primary"], "reviewed_by": ["agent"]},
        ]
        study["collected_public_sources"] = [source]
        self.assertEqual(objective_summary(study, None)["status"], "answer_produced")
        study["collected_public_sources"] = [source | {"excerpt": excerpt + " Changed text."}]
        projected = objective_summary(study, None)
        self.assertEqual(projected["status"], "answer_needs_review")
        self.assertEqual(projected["missing_required_sources"], ["Required evidence"])
        self.assertEqual(projected["quotation_checks"], {"matched": 0, "unverified": 0})

    def test_two_verified_quotes_do_not_resolve_recorded_contradictory_evidence(self):
        passages = {"first": "The full cohort showed a measurable difference.",
                    "second": "The replication cohort did not show a measurable difference."}
        study = _conceptual_study("met")
        study["collected_public_sources"] = [{"id": identifier, "excerpt": excerpt}
                                             for identifier, excerpt in passages.items()]
        study["citation_audit"] = [{"claims": [{"evidence_id": identifier, "quote": excerpt, "quote_matched": True}
                                               for identifier, excerpt in passages.items()]}]
        study["resource_matches"] = [
            {"resource": "Comparison studies", "required": True,
             "source_ids": list(passages), "reviewed_by": ["agent"]},
        ]
        study["shared_memory"] = {"conflicts": [{"status": "unresolved", "entry_ids": list(passages)}]}
        projected = objective_summary(study, None)
        self.assertEqual(projected["status"], "answer_needs_review")
        self.assertEqual(projected["unresolved_disagreements"], 1)
        self.assertFalse(projected["missing_required_sources"])
        self.assertEqual(projected["quotation_checks"], {"matched": 2, "unverified": 0})
        self.assertNotIn("comparison", projected)

    def test_pdf_excerpt_qualification_does_not_claim_full_review_or_downgrade_answer(self):
        from hashlib import sha256

        study = _conceptual_study("met")
        quote = "The observed result applies to the sampled cohort."
        study["collected_public_sources"] = [{
            "id": "pdf-page", "excerpt": quote, "excerpt_sha256": sha256(quote.encode()).hexdigest(),
            "source_kind": "pdf_extracted_passage", "page_number": 2, "extracted_pages": 15,
            "document_sha256": "a" * 64,
        }]
        study["citation_audit"] = [{"claims": [
            {"evidence_id": "pdf-page", "quote": quote, "quote_matched": True},
        ]}]
        projected = objective_summary(study, None)
        self.assertEqual(projected["status"], "answer_produced")
        self.assertEqual(projected["assessment"], "model_self_check")
        self.assertEqual(projected["quotation_checks"], {"matched": 1, "unverified": 0})
        self.assertIn(
            "A matching quotation from a retained PDF excerpt verifies wording on its identified page, "
            "not full-document review or independent validation.",
            projected["limitations"],
        )
        self.assertNotIn("comparison", projected)

    def test_unmeasured_conceptual_research_does_not_imply_experiment(self):
        summary = objective_summary({"execution_status": "unverified"}, None)
        self.assertEqual(summary["status"], "unverified")
        self.assertNotIn("improvement", summary["conclusion"])
        self.assertNotIn("comparison", summary)

    def test_symbolic_receipts_are_reproduced_and_failed_checks_reopen_review(self):
        from research.evaluation.symbolic_identity import verify_polynomial_identity

        study = _conceptual_study("met")
        verified = verify_polynomial_identity("(x+1)**2", "x*x+2*x+1")
        study["citation_audit"] = [{"symbolic_identity": verified}]
        summary = objective_summary(study, None)
        self.assertEqual(summary["symbolic_checks"], [verified])
        self.assertEqual(summary["status"], "answer_produced")
        failed = verify_polynomial_identity("(x+1)**2", "x*x+1")
        study["citation_audit"] = [{"symbolic_identity": failed}]
        self.assertEqual(objective_summary(study, None)["status"], "answer_needs_review")
        study["citation_audit"] = [{"symbolic_identity": failed | {"status": "verified_identity"}}]
        summary = objective_summary(study, None)
        self.assertEqual(summary["symbolic_checks"][0]["status"], "unverified_receipt")
        self.assertEqual(summary["status"], "answer_needs_review")

    def test_incomplete_synthesis_falls_back_to_unverified_report(self):
        for extra in ({"reasoning": None}, {"criterion_verdicts": []}, {"criterion_verdicts": [None]},
                      {"criterion_verdicts": [{"criterion_index": 2, "criterion": "Explain recovery",
                                             "verdict": "met", "reason": "Covered"}]}):
            with self.subTest(extra=extra):
                study = _conceptual_study("met")
                study["synthesis"].update(extra)
                summary = objective_summary(study, None)
                self.assertEqual(summary["status"], "unverified")
                self.assertNotIn("assessment", summary)

    def test_distinguish_unsent_passage_from_missing_and_delivered(self):
        summary = objective_summary({
            "collected_project_sources": [{"id": "a"}, {"id": "b"}],
            "resource_matches": [
                {"required": True, "resource": "Cost", "source_ids": ["a"], "reviewed_by": []},
                {"required": True, "resource": "Power", "source_ids": ["b"], "reviewed_by": ["agent"]},
                {"required": True, "resource": "Time", "source_ids": [], "reviewed_by": []},
            ],
        }, None)
        self.assertEqual(summary["undelivered_required_sources"], ["Cost"])
        self.assertEqual(summary["missing_required_sources"], ["Time"])
        self.assertIn("completed assignment", summary["next_step"])

    def test_quotes_and_proposed_results_cannot_prove_improvement(self):
        study = {"specialists": [{"evidence": [{"id": "verified", "excerpt": "A retained source passage."}]}], "citation_audit": [{"claims": [
            {"quote_matched": True, "evidence_id": "verified", "quote": "A retained source passage."},
            {"quote_matched": False, "evidence_id": "missing"},
        ]}], "resource_matches": [{"resource": "Coastal data", "required": True, "source_ids": []},
                                  {"resource": "Optional", "required": False}],
            "hypotheses": [{"title": "Claimed improvement"}]}
        summary = objective_summary(study, None)
        self.assertEqual(summary["status"], "unverified")
        self.assertEqual(summary["quotation_checks"], {"matched": 1, "unverified": 1})
        self.assertEqual(summary["unverified_source_ids"], ["missing"])
        self.assertEqual(summary["missing_required_sources"], ["Coastal data"])
        self.assertIn("Supply", summary["next_step"])

    def test_public_source_quotation_requires_current_retained_excerpt(self):
        quote = "Transactions can read a snapshot."
        for excerpt, recorded, matched in (
            ("Transactions  can read a snapshot.", True, 1),
            ("The content was replaced.", True, 0),
            (None, True, 0),
            (quote, False, 0),
        ):
            with self.subTest(excerpt=excerpt, recorded=recorded):
                study = _conceptual_study("met")
                source = {"id": "public", "url": "https://example.org/docs", "content_type": "text/html"}
                if excerpt is not None:
                    source["excerpt"] = excerpt
                study["collected_public_sources"] = [source]
                study["citation_audit"] = [{"claims": [
                    {"evidence_id": "public", "quote": quote, "quote_matched": recorded},
                ]}]
                summary = objective_summary(study, None)
                self.assertEqual(summary["quotation_checks"], {"matched": matched, "unverified": 1 - matched})
                self.assertEqual(summary["status"], "answer_produced" if matched else "answer_needs_review")

    def test_missing_source_receipt_invalidates_previous_match(self):
        study = {"citation_audit": [{"claims": [{"quote_matched": True, "evidence_id": "removed"}]}],
                 "resource_matches": [{"resource": "Inventory", "required": True, "source_ids": ["removed"]}]}
        summary = objective_summary(study, None)
        self.assertEqual(summary["missing_required_sources"], ["Inventory"])
        self.assertEqual(summary["unverified_source_ids"], ["removed"])
        self.assertEqual(summary["quotation_checks"]["matched"], 0)

    def test_development_metric_direction_ties_and_private_fields(self):
        for metric, direction, value, status in [
            ("mae", "minimize", 0.1, "improved"),
            ("recall_at_k", "maximize", 0.1, "regressed"),
            ("rmse", "minimize", 0.5, "tied"),
        ]:
            score = {"metric": metric, "samples": 40, "baseline_score": 0.5, "candidate_score": value,
                     "baseline_receipt_sha256": "b"*64, "candidate_receipt_sha256": "c"*64,
                     "candidate_minus_baseline": value - 0.5,
                     "direction": direction, "labels": "private"}
            if metric == "recall_at_k":
                score["k"] = 4
            row = {"iteration": 1, "candidate_version_sha256": "a"*64, "status": "completed",
                   "numeric_result": score}
            summary = objective_summary({}, {"iterations": [row]})
            self.assertEqual(summary["status"], status)
            self.assertIn(metric, summary["conclusion"])
            self.assertIn("40 development samples", summary["conclusion"])
            self.assertEqual(summary["comparison"]["direction"], direction)
            gain = (0.5 - value) if direction == "minimize" else (value - 0.5)
            self.assertAlmostEqual(summary["comparison"]["absolute_improvement"], gain)
            self.assertAlmostEqual(summary["comparison"]["relative_improvement"], gain / 0.5)
            self.assertIn("development samples only", summary["limitations"][0])
            self.assertNotIn("private", str(summary))
            self.assertIn("holdout" if status == "improved" else "baseline", summary["next_step"])

    def test_small_measured_gain_does_not_override_the_independent_stop_decision(self):
        row = {"iteration": 2, "candidate_version_sha256": "a"*64,
               "baseline_version_sha256": "d"*64, "status": "completed",
               "stopping_reason": "iteration_limit_without_threshold_improvement",
               "numeric_result": {"metric": "rmse", "samples": 20, "direction": "minimize",
                   "baseline_score": 10.0, "candidate_score": 9.9, "candidate_minus_baseline": -0.1,
                   "baseline_receipt_sha256": "b"*64, "candidate_receipt_sha256": "c"*64}}
        summary = objective_summary({}, {"iterations": [row]})
        self.assertEqual(summary["status"], "improved")
        self.assertEqual(summary["selection"], "baseline")
        self.assertIn("baseline was retained", summary["conclusion"])
        self.assertNotIn("adopting", summary["next_step"])
        for invalid in (None, "not-a-digest"):
            missing_baseline = dict(row, baseline_version_sha256=invalid)
            unpinned = objective_summary({}, {"iterations": [missing_baseline]})
            self.assertEqual(unpinned["status"], "improved")
            self.assertNotIn("selection", unpinned)

    def test_newer_attempt_supersedes_earlier_development_score(self):
        first = {"iteration": 1, "candidate_version_sha256": "a"*64, "status": "completed",
                 "result": {"baseline_correct": 1, "candidate_correct": 2, "cases": 2,
                            "baseline_receipt_sha256": "b"*64, "candidate_receipt_sha256": "c"*64}}
        self.assertEqual(objective_summary({}, {"iterations": [first]})["status"], "improved")
        for status in ("failed", "scoring", "cancelled"):
            last = {"iteration": 2, "candidate_version_sha256": "b"*64, "status": status}
            summary = objective_summary({}, {"iterations": [last, first]})
            self.assertEqual(summary["status"], status)
            self.assertEqual(summary["iteration"], 2)
            self.assertIn("no independent score", summary["conclusion"])

    def test_failed_revision_keeps_prior_measured_candidate_without_claiming_confirmation(self):
        first = {"iteration": 1, "candidate_version_sha256": "a"*64,
                 "baseline_version_sha256": "d"*64, "status": "completed",
                 "numeric_result": {"metric": "mae", "samples": 20, "direction": "minimize",
                     "baseline_score": 10.0, "candidate_score": 7.0, "candidate_minus_baseline": -3.0,
                     "baseline_receipt_sha256": "b"*64, "candidate_receipt_sha256": "c"*64}}
        latest = {"iteration": 2, "candidate_version_sha256": "e"*64,
                  "baseline_version_sha256": "d"*64, "status": "failed"}
        summary = objective_summary({}, {"iterations": [latest, first]})
        self.assertEqual(summary["status"], "failed")
        prior = summary["previous_development_result"]
        self.assertEqual(prior["candidate_version_sha256"], first["candidate_version_sha256"])
        self.assertEqual(prior["comparison"]["candidate"], 7.0)
        self.assertNotIn("retained_development_result", summary)
        self.assertIn("No final selection", " ".join(summary["limitations"]))
        different = dict(latest, baseline_version_sha256="f"*64)
        self.assertNotIn("retained_development_result",
                         objective_summary({}, {"iterations": [first, different]}))
        inconsistent = first | {"iteration": 2, "candidate_version_sha256": "e"*64,
            "numeric_result": first["numeric_result"] | {"samples": 30}}
        self.assertNotIn("retained_development_result",
                         objective_summary({}, {"iterations": [first, inconsistent]}))

    def test_matching_score_shape_does_not_establish_cross_round_cohort_or_winner(self):
        first = {"iteration": 1, "candidate_version_sha256": "a"*64,
                 "baseline_version_sha256": "d"*64, "status": "completed", "cohort_sha256": "1"*64,
                 "numeric_result": {"metric": "mae", "samples": 20, "direction": "minimize",
                     "baseline_score": 10.0, "candidate_score": 4.0, "candidate_minus_baseline": -6.0,
                     "baseline_receipt_sha256": "b"*64, "candidate_receipt_sha256": "c"*64}}
        second = first | {"iteration": 2, "candidate_version_sha256": "e"*64, "cohort_sha256": "2"*64,
                          "numeric_result": first["numeric_result"] | {
                              "candidate_score": 6.0, "candidate_minus_baseline": -4.0,
                              "baseline_receipt_sha256": "f"*64, "candidate_receipt_sha256": "3"*64}}
        summary = objective_summary({}, {"iterations": [second, first]})
        self.assertEqual(summary["comparison"]["candidate"], 6.0)
        self.assertEqual(summary["previous_development_result"]["comparison"]["candidate"], 4.0)
        self.assertNotIn("retained_development_result", summary)
        self.assertNotIn("selection", summary)
        self.assertIn("The report does not verify a common cohort across iterations.", summary["limitations"])
        reason = "development_improvement_threshold_met"
        second.update(stopping_reason=reason, revision_decision={"action": "stop", "reason": reason})
        selected = objective_summary({}, {"iterations": [second, first]})
        self.assertEqual(selected["selection"], "candidate")
        self.assertEqual(selected["retained_development_result"]["candidate_version_sha256"], second["candidate_version_sha256"])

    def test_report_does_not_turn_failed_revision_into_a_retained_selection(self):
        reason = "revision_request_not_completed"
        first = {"iteration": 1, "candidate_version_sha256": "a"*64,
                 "baseline_version_sha256": "d"*64, "status": "completed",
                 "stopping_reason": reason, "revision_decision": {"action": "stop", "reason": reason},
                 "numeric_result": {"metric": "mae", "samples": 82, "direction": "minimize",
                     "baseline_score": 6.0, "candidate_score": 6.5, "candidate_minus_baseline": .5,
                     "baseline_receipt_sha256": "b"*64, "candidate_receipt_sha256": "c"*64}}
        summary = objective_summary({}, {"iterations": [first]})
        self.assertEqual(summary["status"], "regressed")
        self.assertNotIn("selection", summary)
        child = {"iteration": 2, "candidate_version_sha256": "e"*64,
                 "baseline_version_sha256": "d"*64, "status": "failed", "stopping_reason": reason}
        summary = objective_summary({}, {"iterations": [first, child]})
        self.assertEqual(summary["status"], "failed")
        self.assertIn("no independent score", summary["conclusion"])
        self.assertNotIn("selection", summary)
        self.assertEqual(summary["previous_development_result"]["comparison"]["candidate"], 6.5)
        self.assertIn("No final selection", " ".join(summary["limitations"]))

        for specific_reason in ("revision_diagnostics_arrived_after_queue", "revision_authorization_unavailable",
                                "revision_request_changed"):
            with self.subTest(reason=specific_reason):
                scored_parent = first | {"stopping_reason": specific_reason,
                                         "revision_decision": {"action": "stop", "reason": specific_reason}}
                summary = objective_summary({}, {"iterations": [scored_parent]})
                self.assertEqual(summary["comparison"]["candidate"], 6.5)
                self.assertIn("The revision did not complete. No final selection was verified.", summary["limitations"])
                self.assertNotIn("selection", summary)
                summary = objective_summary({}, {"iterations": [scored_parent, child | {"stopping_reason": specific_reason}]})
                self.assertEqual(summary["status"], "failed")
                self.assertNotIn("comparison", summary)
                self.assertEqual(summary["previous_development_result"]["comparison"]["candidate"], 6.5)

    def test_report_selection_requires_a_verified_score_and_explicit_candidate_stop(self):
        reason = "development_improvement_threshold_met"
        measured = {"iteration": 1, "candidate_version_sha256": "a"*64,
                    "baseline_version_sha256": "d"*64, "status": "completed",
                    "stopping_reason": reason,
                    "numeric_result": {"metric": "mae", "samples": 82, "direction": "minimize",
                        "baseline_score": 6.0, "candidate_score": 5.0, "candidate_minus_baseline": -1.0,
                        "baseline_receipt_sha256": "b"*64, "candidate_receipt_sha256": "c"*64}}
        self.assertNotIn("selection", objective_summary({}, {"iterations": [measured]}))
        measured["revision_decision"] = {"action": "stop", "reason": reason}
        self.assertEqual(objective_summary({}, {"iterations": [measured]})["selection"], "candidate")
        for invalid in (None, "not-a-digest"):
            missing_baseline = dict(measured, baseline_version_sha256=invalid)
            unpinned = objective_summary({}, {"iterations": [missing_baseline]})
            self.assertEqual(unpinned["status"], "improved")
            self.assertNotIn("selection", unpinned)

    def test_decision_needs_both_checks_on_same_candidate(self):
        score = {"status": "development_gain", "candidate_sha256": "a"*64,
                 "baseline_correct": 2, "candidate_correct": 4, "case_count": 5}
        selection = {"status": "confirmed_decision_improvement", "candidate_sha256": "a"*64,
                     "cohort_sha256": "b"*64, "validation": dict(score, cohort_sha256="c"*64),
                     "holdout": dict(score, cohort_sha256="d"*64)}
        study = {"experiment_selection": selection}
        self.assertIn("4 of 5", objective_summary(study, None)["conclusion"])
        for cohort in (None, "b"*64, "c"*64):
            selection["holdout"]["cohort_sha256"] = cohort
            self.assertEqual(objective_summary(study, None)["status"], "unverified")
        selection["holdout"]["cohort_sha256"] = "d"*64
        selection["holdout"]["candidate_sha256"] = "b"*64
        self.assertEqual(objective_summary(study, None)["status"], "unverified")
        del selection["holdout"]
        self.assertEqual(objective_summary(study, None)["status"], "unverified")

    def test_no_comparison_from_inconsistent_scores_and_receipts(self):
        numeric = {"metric": "ndcg_at_k", "samples": 30, "k": 5, "direction": "maximize",
                   "candidate_minus_baseline": 0.1, "baseline_score": 0.7, "candidate_score": 0.8,
                   "baseline_receipt_sha256": "b"*64, "candidate_receipt_sha256": "c"*64}
        row = {"iteration": 3, "candidate_version_sha256": "a"*64, "status": "completed"}
        for change in ({"candidate_receipt_sha256": None}, {"candidate_receipt_sha256": "b"*64},
                       {"direction": "minimize"}, {"samples": 0}, {"k": None},
                       {"candidate_minus_baseline": -0.1}, {"candidate_score": float("nan")},
                       {"candidate_score": 1.2, "candidate_minus_baseline": 0.5}):
            with self.subTest(change=change):
                summary = objective_summary({}, {"iterations": [dict(row, numeric_result=numeric | change)]})
                self.assertEqual(summary["status"], "unverified")
                self.assertNotIn("comparison", summary)
                self.assertIn("receipts", summary["next_step"])
        for invalid in (row, dict(row, numeric_result=numeric, result={}),
                        dict(row, numeric_result=numeric, baseline_version_sha256="a"*64)):
            self.assertEqual(objective_summary({}, {"iterations": [invalid]})["status"], "unverified")

    def test_scored_result_keeps_research_gaps_and_recommendations(self):
        study = {"resource_matches": [{"resource": "Target observations", "required": True, "source_ids": []}],
                 "citation_audit": [{"claims": [{"quote_matched": False, "evidence_id": "missing"}]}]}
        row = {"iteration": 1, "candidate_version_sha256": "a"*64, "status": "completed",
               "result": {"baseline_correct": 2, "candidate_correct": 3, "cases": 3,
                          "baseline_receipt_sha256": "b"*64, "candidate_receipt_sha256": "c"*64}}
        summary = objective_summary(study, {"iterations": [row]})
        self.assertEqual(summary["status"], "improved")
        self.assertIn("Supply", summary["next_step"])
        self.assertIn("holdout", summary["next_step"])
        self.assertIn("unmatched quotations", summary["next_step"])
        self.assertEqual(summary["missing_required_sources"], ["Target observations"])
