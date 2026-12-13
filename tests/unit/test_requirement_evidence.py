import unittest
from hashlib import sha256
from unittest.mock import Mock, patch

from langgraph.checkpoint.memory import InMemorySaver

from research.knowledge.project_evidence import ProjectEvidenceUnavailable
from research.knowledge.public_references import collect_public_references
from research.knowledge.requirement_evidence import ApprovedReferenceReader, acquire_evidence
from research.orchestration.objective_research import checkpointed_objective_study


def plan(*resources):
    return {"objective_understanding": {"interpretation": {
        "intent": "Assess durability", "problem": "Recover state", "expected_outcomes": ["Comparison"],
        "deliverables": ["Report"], "success_criteria": ["Explain recovery"],
        "explicit_constraint_quotes": [], "inferred_constraints": [], "assumptions": [],
        "clarifying_questions": [], "unspecified_information": [], "declared_constraints": [],
        "needs": [{"resource": name, "required": required, "purpose": "Check durability"}
                  for name, required in resources],
    }}}


def passage(text):
    return {"id": "chunk", "version_id": "version", "excerpt": text, "name": "notes",
            "excerpt_sha256": sha256(text.encode()).hexdigest()}


class AcquisitionTests(unittest.TestCase):
    def test_public_reference_needs_retrieval_provenance(self):
        study = plan(("Crash recovery", True)) | {"objective": "Compare recovery protocols"}
        study["objective_understanding"]["interpretation"]["needs"][0]["kind"] = "public_reference"
        internal = passage("Crash recovery depends on ordered writes.")
        public = internal | {"id": "public", "url": "https://docs.example/recovery", "retrieved_at": "2026-12-13"}
        gather = Mock(return_value=[internal])
        reader = Mock(return_value=([public], []))
        result = acquire_evidence(study, gather, reader, lambda: True)
        gather.assert_not_called()
        reader.assert_called_once()
        self.assertEqual(result["resource_matches"][0]["source_ids"], ["public"])

    def test_non_document_inputs_are_not_fulfilled_by_descriptive_passages(self):
        study = plan(("Training observations", True), ("Final observations", True), ("Prior results", True))
        for need, kind in zip(study["objective_understanding"]["interpretation"]["needs"],
                              ("development_dataset", "evaluation_data", "project_knowledge"), strict=True):
            need["kind"] = kind
        gather = Mock(return_value=[passage("Training observations and final observations")])
        reader = Mock()
        result = acquire_evidence(study, gather, reader, lambda: True)
        self.assertEqual(gather.call_count, 1)
        reader.assert_not_called()
        self.assertTrue(all(not item["source_ids"] for item in result["resource_matches"]))

    def test_explicit_experiment_requirements_do_not_leak_into_self_contained_reviews(self):
        from research.kernel.research_contracts import ReviewedObjective
        from research.orchestration.resource_routing import plan_requirements
        review = ReviewedObjective.model_validate(plan()["objective_understanding"])
        self.assertEqual(plan_requirements(review), [])
        items = plan_requirements(review, python_draft=True, metric="MAE")
        self.assertEqual({item["kind"] for item in items if item["status"] == "pending"},
                         {"runtime", "development_dataset", "baseline", "evaluation_data"})
        self.assertEqual([item["kind"] for item in items if item["status"] == "available"], ["metric"])


    def test_prepared_reference_is_available_for_review_not_an_evaluation_result(self):
        from types import SimpleNamespace
        from research.kernel.research_contracts import ReviewedObjective
        from research.orchestration.resource_routing import plan_requirements

        review = ReviewedObjective.model_validate(plan()["objective_understanding"])
        rows = plan_requirements(review, python_draft=True, metric="NDCG@5",
                                 prepared_reference=SimpleNamespace(method="training-item-popularity-v1"))
        by_kind = {row["kind"]: row for row in rows}
        self.assertEqual(by_kind["baseline"]["status"], "available")
        self.assertIn("Selected for review", by_kind["baseline"]["detail"])
        self.assertEqual(by_kind["evaluation_data"]["status"], "pending")
        self.assertEqual(by_kind["runtime"]["status"], "pending")
        self.assertEqual(plan_requirements(review), [])

    def test_adaptive_reader_uses_project_subject_for_generic_need_without_new_destinations(self):
        study = plan(("Crash recovery", True)) | {"objective": "Compare recovery protocols"}
        study["objective_understanding"]["clarification_answers"] = [
            {"question": "Which storage engine?", "answer": "Focus on Orchid."}]
        reader = ApprovedReferenceReader(study, frozenset({"orchid.example", "zephyr.example"}), lambda: True)
        with patch("research.knowledge.public_references._fetch", return_value=("Crash recovery", [])) as fetch:
            result = acquire_evidence(study, lambda *_: [], reader, lambda: True, adaptive=True)
        self.assertEqual([c.args[0] for c in fetch.call_args_list], ["https://orchid.example/"])
        self.assertEqual(result["resource_matches"][0]["status"], "candidate_evidence")

    def test_adaptive_reader_respects_user_exclusions_and_offline_clarifications(self):
        for restriction in ("Exclude Orchid", "Use only supplied files", "No outbound requests", "Work   offline"):
            study = plan(("Orchid recovery", True)) | {"objective": "Review systems", "constraints": [restriction]}
            reader = ApprovedReferenceReader(study, frozenset({"orchid.example", "zephyr.example"}), lambda: True)
            with patch("research.knowledge.public_references._fetch") as fetch:
                acquire_evidence(study, lambda *_: [], reader, lambda: True, adaptive=True)
            fetch.assert_not_called()

    def test_adaptive_relevance_does_not_let_a_shared_purpose_override_resource_identity(self):
        study = plan(("Orchid recovery", True))
        gather = lambda *_: [passage("Zephyr recovery and durability")]
        legacy = acquire_evidence(study, gather, None, lambda: True)
        revised = acquire_evidence(study, gather, None, lambda: True, adaptive=True)
        self.assertEqual(legacy["resource_matches"][0]["status"], "candidate_evidence")
        self.assertEqual(revised["resource_matches"][0]["status"], "no_match")

    def test_project_subject_breaks_local_ties_before_public_lookup(self):
        study = plan(("Crash recovery", True)) | {"objective": "Assess Orchid"}
        hits = [passage("Zephyr crash recovery"), passage("Orchid crash recovery") | {"id": "local"}]
        read = Mock()
        result = acquire_evidence(study, lambda *_: hits, read, lambda: True, adaptive=True)
        self.assertEqual(result["resource_matches"][0]["source_ids"], ["local"])
        read.assert_not_called()

    def test_rank_only_unmet_required_needs_within_approved_hosts(self):
        study = plan(("Orchid recovery", True), ("Zephyr durability", True), ("Optional review", False))
        study["objective"] = "Compare Orchid and Zephyr"
        reader = ApprovedReferenceReader(study, frozenset({"orchid.example", "zephyr.example"}), lambda: True)
        gather = Mock(side_effect=[[passage("Orchid recovery")], [], []])
        with patch("research.knowledge.public_references._fetch", return_value=("Zephyr durability", [])) as fetch:
            result = acquire_evidence(study, gather, reader, lambda: True)
        fetch.assert_called_once_with("https://zephyr.example/", {"zephyr.example"},
                                      objective="Zephyr durability Check durability")
        self.assertEqual(result["public_sources"][0]["excerpt"], "Zephyr durability")
        self.assertEqual(result["resource_matches"][2]["status"], "no_match")

    def test_declared_limits_and_answers_override_public_read_even_with_explicit_url(self):
        study = plan(("Durability", True)) | {"external_references": ["https://allowed.example/"]}
        review = study["objective_understanding"]
        read = Mock()
        review["interpretation"]["declared_constraints"] = ["No internet access"]
        result = acquire_evidence(study, lambda *_: [], read, lambda: True)
        self.assertEqual(result["public_lookup"], "not_authorized")
        review["interpretation"]["declared_constraints"] = []
        review["clarification_answers"] = [{"question": "Where to look?", "answer": "Use only project sources"}]
        acquire_evidence(study, lambda *_: [], read, lambda: True)
        read.assert_not_called()

    def test_explicit_url_does_not_whitelist_unrelated_follow_up_passages(self):
        url = "https://allowed.example/"
        study = plan(("Durability", True)) | {"external_references": [url]}
        supplied = passage("Intro") | {"url": url, "retrieved_at": "2026-01-01T00:00:00Z"}
        unrelated = supplied | {"id": "followup", "url": url + "pricing"}
        result = acquire_evidence(study, lambda *_: [], lambda: ([supplied, unrelated], []), lambda: True)
        self.assertEqual(result["public_sources"], [supplied])
        self.assertEqual(result["resource_matches"][0]["status"], "no_match")

    def test_target_hosts_precede_follow_up_links_within_three_reads(self):
        with patch("research.knowledge.public_references._fetch",
                   return_value=("text", [("/memory", "memory")])) as fetch:
            collect_public_references([], {"arxiv.org", "redis.io", "www.postgresql.org"},
                                      objective="Redis and PostgreSQL memory")
        self.assertEqual([call.args[0] for call in fetch.call_args_list],
                         ["https://redis.io/", "https://www.postgresql.org/", "https://www.postgresql.org/memory"])

    def test_required_first_reuses_a_single_passage_and_skips_network(self):
        gather = Mock(return_value=[passage("Redis streams and PostgreSQL recovery")])
        public = Mock()
        snapshot = acquire_evidence(plan(("Redis streams", False), ("PostgreSQL recovery", True)),
                                    gather, public, lambda: True)
        gather.assert_called_once_with("need-1", "PostgreSQL recovery Check durability")
        public.assert_not_called()
        self.assertEqual([row["source_ids"] for row in snapshot["resource_matches"]], [["chunk"], ["chunk"]])
        self.assertEqual(len(snapshot["project_sources"]), 1)

    def test_invalid_or_weak_hits_do_not_suppress_public_fallback(self):
        hits = [passage("PostgreSQL recovery") | {"version_id": None},
                passage("PostgreSQL recovery") | {"excerpt": "PostgreSQL recovery altered"},
                passage("Unrelated recovery notes")]
        public = passage("PostgreSQL recovery") | {"id": "public", "url": "https://www.postgresql.org/",
                                                    "retrieved_at": "2026-01-01T00:00:00Z"}
        result = acquire_evidence(plan(("PostgreSQL recovery", True)), lambda *_: hits,
                                  lambda: ([public, public | {"excerpt": "altered"}], []), lambda: True)
        self.assertEqual(result["project_sources"], [])
        self.assertEqual(result["public_sources"], [public])
        self.assertEqual(result["resource_matches"][0]["source_ids"], ["public"])

    def test_empty_needs_skip_discovery_but_honor_explicit_references(self):
        read = Mock(return_value=([], []))
        acquire_evidence(plan(), None, read, lambda: True)
        read.assert_not_called()
        acquire_evidence(plan() | {"external_references": ["https://arxiv.org/"]}, None, read, lambda: True)
        read.assert_called_once_with()

    def test_need_does_not_authorize_network(self):
        result = acquire_evidence(plan(("https://example.org/", True)), lambda *_: [], None, lambda: True)
        self.assertEqual(result["public_lookup"], "not_authorized")
        self.assertEqual(result["resource_matches"][0]["status"], "no_match")

    def test_lease_loss_stops_next_read(self):
        with patch("research.knowledge.public_references._fetch", return_value=("text", [])) as fetch:
            with self.assertRaisesRegex(RuntimeError, "lease"):
                collect_public_references(["https://arxiv.org/a", "https://arxiv.org/b"], {"arxiv.org"},
                                          alive=Mock(side_effect=[True, False]))
            self.assertEqual(fetch.call_count, 1)

    def test_resume_revalidates_pinned_sources_without_reacquisition(self):
        saver = InMemorySaver()
        lookup = Mock(return_value=[passage("Redis streams")])
        active = Mock(return_value=True)
        args = dict(plan=plan(("Redis streams", True)), gather=lookup, alive=lambda: True,
                    validate_project_evidence=active)
        with patch("research.orchestration.objective_research.conduct_objective_study",
                   side_effect=[RuntimeError("interruption"), {"ok": True}]) as study:
            with self.assertRaisesRegex(RuntimeError, "interruption"):
                checkpointed_objective_study(saver, "test", **args)
            active.return_value = False
            with self.assertRaises(ProjectEvidenceUnavailable):
                checkpointed_objective_study(saver, "test", **args)
            active.return_value = True
            self.assertEqual(checkpointed_objective_study(saver, "test", **args), {"ok": True})
            self.assertEqual(study.call_args.kwargs["acquired"]["project_sources"], lookup.return_value)
        lookup.assert_called_once()
