from unittest import TestCase

from research.orchestration.study_memory import recall
from research.persistence.research_memory import prior_research_findings


class ResearchMemoryProjectionTests(TestCase):
    def test_prior_findings_use_only_retained_textual_leads(self):
        study = {"review_kind": "live_objective_study",
                 "synthesis": {"assessment": "model_self_check", "answer": "Use a shared store.",
                               "reasoning": ["Record immutable versions.", "Record immutable versions."],
                               "limitations": ["Latency was not measured."]},
                 "hypotheses": [{"hypothesis": "Compare recovery after a restart.",
                                 "prototype": "SECRET_SOURCE", "labels": "SECRET_LABELS"}],
                 "experimental_workspaces": [{"files": ["SECRET_FILE"]}]}
        result = prior_research_findings([study, {"labels": "SECRET_OTHER"}])
        self.assertEqual(result, ["Use a shared store.", "Record immutable versions.",
                                 "Latency was not measured.", "Compare recovery after a restart."])
        self.assertNotIn("SECRET", str(result))
        self.assertIsNone(prior_research_findings([{"review_kind": "static_review", "hypotheses": study["hypotheses"]}]))

    def test_criteria_prioritization_preserves_original_records_and_conflicts(self):
        def entry(key, hypothesis, test):
            return {"id": key, "specialist_id": key, "role": key, "title": "Finding",
                    "hypothesis": hypothesis, "proposed_test": test, "open_questions": [],
                    "matched_sources": [], "unverified_citations": 0}
        a = entry("a", "Shared persistence helps recovery.", "Inspect recovery.")
        b = entry("b", "Shared persistence helps recovery.", "Inspect recovery.")
        c = entry("c", "Consider cost.", "Inspect cost.")
        d = entry("d", "Latency remains unknown.", "Measure latency.")
        memory = {"entries": [a, b, c, d], "conflicts": [{"entry_ids": ["d"], "status": "unresolved"}]}
        leads = recall(memory, None, "Assess recovery", criteria=["Recovery", "Cost"])
        self.assertEqual([item["id"] for item in leads], ["d", "a", "c", "b"])
        self.assertEqual([item["id"] for item in memory["entries"]], ["a", "b", "c", "d"])
        self.assertTrue(leads[0]["disputed"])
