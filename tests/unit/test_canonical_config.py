"""WO-2: one canonical candidate configuration, converters at the boundaries."""

import unittest

from pydantic import ValidationError

import research.knowledge as knowledge
import research.knowledge.retrieval as knowledge_retrieval
from research.agents.contracts import SpecialistFinding
from research.evaluation.smoke import run_smoke
from research.experiments.config import (
    CandidateConfig,
    CanonicalConfig,
    to_knowledge,
    to_lexical,
    to_opensearch,
    validate_candidate,
)
from research.experiments.opensearch import BM25Config
from research.experiments.retrieval import LexicalOperator, RetrievalConfig
from research.knowledge import KnowledgeRetrievalSettings

DOCUMENTS = {"a": "alpha alpha beta", "b": "alpha", "c": "beta beta beta gamma"}


class CanonicalConfigTests(unittest.TestCase):
    def test_defaults_match_the_spec_shape(self):
        config = CandidateConfig()
        self.assertEqual(config.schema_version, 1)
        self.assertEqual(config.chunk_size, 512)
        self.assertEqual(config.chunk_overlap, 64)
        self.assertEqual(config.retrieval_mode, "bm25")
        self.assertEqual(config.top_k, 10)
        self.assertIsNone(config.rrf_k)
        self.assertEqual(config.bm25_b, 0.75)
        self.assertIs(CanonicalConfig, CandidateConfig)

    def test_fingerprint_is_stable_and_sensitive(self):
        config = CandidateConfig(bm25_b=0.75)
        self.assertEqual(config.fingerprint(), CandidateConfig(bm25_b=0.75).fingerprint())
        self.assertEqual(len(config.fingerprint()), 64)
        self.assertNotEqual(config.fingerprint(), CandidateConfig(bm25_b=0.0).fingerprint())
        self.assertNotEqual(config.fingerprint(), CandidateConfig(chunk_size=256).fingerprint())

    def test_validation_bounds(self):
        bad = [
            {"chunk_size": 127}, {"chunk_size": 2049},
            {"chunk_overlap": -1}, {"chunk_overlap": 257},
            {"chunk_size": 256, "chunk_overlap": 256},
            {"chunk_size": 128, "chunk_overlap": 128},
            {"retrieval_mode": "hybrid"},                    # hybrid without rrf_k
            {"retrieval_mode": "bm25", "rrf_k": 60},         # rrf_k only for hybrid
            {"retrieval_mode": "hybrid", "rrf_k": 9},
            {"retrieval_mode": "hybrid", "rrf_k": 101},
            {"retrieval_mode": "lexical"}, {"retrieval_mode": "semantic"},
            {"top_k": 5},                                    # fixed ranking cutoff
            {"bm25_b": -0.1}, {"bm25_b": 1.1},
            {"schema_version": 2},
            {"chunk_szie": 512},                             # typo'd key: extra=forbid
        ]
        for kwargs in bad:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValidationError):
                CandidateConfig(**kwargs)
        good = [
            {"chunk_size": 128, "chunk_overlap": 0},
            {"chunk_size": 2048, "chunk_overlap": 256},
            {"retrieval_mode": "hybrid", "rrf_k": 10},
            {"retrieval_mode": "hybrid", "rrf_k": 100},
            {"retrieval_mode": "vector"},
            {"bm25_b": 0.0}, {"bm25_b": 1.0},
        ]
        for kwargs in good:
            with self.subTest(kwargs=kwargs):
                CandidateConfig(**kwargs)

    def test_config_is_frozen(self):
        config = CandidateConfig()
        with self.assertRaises(ValidationError):
            config.chunk_size = 256


class ConverterTests(unittest.TestCase):
    def test_to_lexical_derives_the_legacy_bool_from_b(self):
        self.assertEqual(to_lexical(CandidateConfig(bm25_b=0.0)), RetrievalConfig(False))
        self.assertEqual(to_lexical(CandidateConfig(bm25_b=0.75)), RetrievalConfig(True))
        self.assertEqual(to_lexical(CandidateConfig(bm25_b=0.3)), RetrievalConfig(True))

    def test_to_opensearch_uses_the_registered_configs(self):
        self.assertEqual(to_opensearch(CandidateConfig(bm25_b=0.0)), BM25Config(b=0.0))
        self.assertEqual(to_opensearch(CandidateConfig(bm25_b=0.75)), BM25Config(b=0.75))
        with self.assertRaises(ValueError):  # not a registered smoke configuration
            to_opensearch(CandidateConfig(bm25_b=0.3))

    def test_to_knowledge_maps_the_search_fields(self):
        hybrid = to_knowledge(CandidateConfig(retrieval_mode="hybrid", rrf_k=30, chunk_size=256))
        self.assertIsInstance(hybrid, KnowledgeRetrievalSettings)
        self.assertEqual((hybrid.retrieval_mode, hybrid.top_k, hybrid.rrf_k), ("hybrid", 10, 30))
        lexical = to_knowledge(CandidateConfig())
        self.assertEqual((lexical.retrieval_mode, lexical.rrf_k), ("bm25", None))

    def test_lexical_round_trip_preserves_smoke_behaviour(self):
        for b, legacy in ((0.0, RetrievalConfig(False)), (0.75, RetrievalConfig(True))):
            with self.subTest(b=b):
                converted = LexicalOperator(DOCUMENTS, to_lexical(CandidateConfig(bm25_b=b)))
                reference = LexicalOperator(DOCUMENTS, legacy)
                for query in ("alpha", "beta", "gamma", "alpha beta"):
                    self.assertEqual(converted.retrieve(query, limit=10),
                                     reference.retrieve(query, limit=10))

    def test_smoke_report_is_unchanged(self):
        report = run_smoke()
        self.assertAlmostEqual(report["baseline"]["metrics"]["recall_at_10"], 0.667, places=3)
        self.assertAlmostEqual(report["candidate"]["metrics"]["recall_at_10"], 1.000, places=3)
        self.assertEqual(report["baseline"]["config"], {"normalize_length": False})
        self.assertEqual(report["candidate"]["config"], {"normalize_length": True})
        self.assertEqual(report, run_smoke())


class KnowledgeRenameTests(unittest.TestCase):
    def test_old_name_is_gone_from_knowledge(self):
        self.assertFalse(hasattr(knowledge, "RetrievalConfig"))
        self.assertFalse(hasattr(knowledge_retrieval, "RetrievalConfig"))
        self.assertIs(knowledge.KnowledgeRetrievalSettings, KnowledgeRetrievalSettings)

    def test_settings_still_validate_and_fingerprint(self):
        settings = KnowledgeRetrievalSettings()
        self.assertEqual(settings.fingerprint(), KnowledgeRetrievalSettings().fingerprint())
        with self.assertRaises(ValueError):
            KnowledgeRetrievalSettings(retrieval_mode="hybrid", rrf_k=None)


class ProposedConfigTests(unittest.TestCase):
    def test_specialist_can_propose_the_canonical_config(self):
        config = CandidateConfig(retrieval_mode="hybrid", rrf_k=60, bm25_b=0.75)
        finding = SpecialistFinding(summary="Try hybrid.", proposed_config=config)
        self.assertEqual(finding.proposed_config, config)

    def test_specialist_proposal_dict_parses_to_the_canonical_config(self):
        finding = SpecialistFinding.model_validate(
            {"summary": "Try it.", "proposed_config": {"bm25_b": 0.0, "chunk_size": 256}})
        self.assertIsInstance(finding.proposed_config, CandidateConfig)
        self.assertEqual(finding.proposed_config.bm25_b, 0.0)

    def test_unknown_proposal_is_rejected_not_repaired(self):
        with self.assertRaises(ValidationError):
            SpecialistFinding(summary="Bad.", proposed_config="shell")
        with self.assertRaises(ValidationError):
            SpecialistFinding.model_validate(
                {"summary": "Bad.", "proposed_config": {"chunk_szie": 512}})

    def test_legacy_literal_remains_a_valid_alias(self):
        finding = SpecialistFinding(summary="Legacy.", proposed_config="bm25_length_normalization")
        self.assertEqual(finding.proposed_config, "bm25_length_normalization")
        self.assertIsNone(SpecialistFinding(summary="None.").proposed_config)


class ValidateCandidateTests(unittest.TestCase):
    def test_valid_candidate_dict(self):
        config = validate_candidate({"chunk_size": 256, "retrieval_mode": "hybrid", "rrf_k": 60})
        self.assertIsInstance(config, CandidateConfig)
        self.assertEqual(config.chunk_size, 256)

    def test_typod_key_fails_loudly_instead_of_running_baseline(self):
        with self.assertRaises(ValidationError):
            validate_candidate({"chunk_szie": 512})
        with self.assertRaises(ValidationError):
            validate_candidate({"normalize_length": True})  # legacy key is not canonical
        with self.assertRaises(ValidationError):
            validate_candidate({"retrieval_mode": "hybrid"})  # missing rrf_k

    def test_non_dict_candidate_fails(self):
        with self.assertRaises(ValidationError):
            validate_candidate("bm25_length_normalization")


if __name__ == "__main__":
    unittest.main()
