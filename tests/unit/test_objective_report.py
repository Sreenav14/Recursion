import unittest

from research.api.objective_report import objective_summary


class ObjectiveReportTests(unittest.TestCase):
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
        study = {"specialists": [{"evidence": [{"id": "verified"}]}], "citation_audit": [{"claims": [
            {"quote_matched": True, "evidence_id": "verified"},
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
                     "direction": direction, "labels": "private"}
            if metric == "recall_at_k":
                score["k"] = 4
            row = {"iteration": 1, "candidate_version_sha256": "a"*64, "status": "completed",
                   "numeric_result": score}
            summary = objective_summary({}, {"iterations": [row]})
            self.assertEqual(summary["status"], status)
            self.assertIn(metric, summary["conclusion"])
            self.assertIn("40 development samples", summary["conclusion"])
            self.assertNotIn("private", str(summary))
            self.assertIn("holdout" if status == "improved" else "baseline", summary["next_step"])

    def test_newer_attempt_supersedes_earlier_development_score(self):
        first = {"iteration": 1, "candidate_version_sha256": "a"*64, "status": "completed",
                 "result": {"baseline_correct": 1, "candidate_correct": 2, "cases": 2}}
        self.assertEqual(objective_summary({}, {"iterations": [first]})["status"], "improved")
        for status in ("failed", "scoring", "cancelled"):
            last = {"iteration": 2, "candidate_version_sha256": "b"*64, "status": status}
            summary = objective_summary({}, {"iterations": [last, first]})
            self.assertEqual(summary["status"], status)
            self.assertEqual(summary["iteration"], 2)
            self.assertIn("no independent score", summary["conclusion"])

    def test_decision_needs_both_checks_on_same_candidate(self):
        score = {"status": "development_gain", "candidate_sha256": "a"*64,
                 "baseline_correct": 2, "candidate_correct": 4, "case_count": 5}
        selection = {"status": "confirmed_decision_improvement", "candidate_sha256": "a"*64,
                     "validation": score, "holdout": dict(score)}
        study = {"experiment_selection": selection}
        self.assertIn("4 of 5", objective_summary(study, None)["conclusion"])
        selection["holdout"]["candidate_sha256"] = "b"*64
        self.assertEqual(objective_summary(study, None)["status"], "unverified")
        del selection["holdout"]
        self.assertEqual(objective_summary(study, None)["status"], "unverified")
