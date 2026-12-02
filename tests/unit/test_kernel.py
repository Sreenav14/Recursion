"""Kernel v1: one fingerprint, one Contract base, one Scope, one Problem.

The fingerprint goldens below were captured from the pre-kernel
implementations (evaluation smoke/records, experiments config,
knowledge ingestion/retrieval/findings, execution smoke) — the kernel
must reproduce them byte-for-byte, because fingerprints are recorded
in reports and fixtures.
"""

import unittest
from uuid import UUID

from pydantic import ValidationError

from research.agents.contracts import ResearchScope
from research.evaluation.metrics import Metrics
from research.evaluation.records import (
    EVALUATOR_ROLE,
    AttemptRecord,
    InMemoryEvaluationWriter,
)
from research.evaluation.smoke import run_smoke
from research.experiments.config import CandidateConfig
from research.kernel import Contract, Problem, Scope, fingerprint
from research.knowledge import Finding, FindingOutbox, FindingSource, KnowledgeIndex, KnowledgeRetrievalSettings


class FingerprintGoldenTests(unittest.TestCase):
    def test_representative_values_from_each_package(self):
        # evaluation/smoke shape
        self.assertEqual(
            fingerprint({"b": [1, 2.5, "x", None, True], "a": {"z": 1}}),
            "71a593dc86f38127d816e8d4ae7c622be43255f45a4c86aa8691da1aec0d7e5b")
        # evaluation/records content shape
        self.assertEqual(
            fingerprint({"k": "v", "n": 3,
                         "nested": {"u": "00000000-0000-0000-0000-000000000001"}}),
            "b028bf464c6e15f564605c6df9a98072e3e98cd617a18cfd4de067b66447f865")
        # experiments/execution_smoke public-inputs shape
        self.assertEqual(
            fingerprint({"documents": {"d1": "text one", "d2": "text two"},
                         "questions": {"q1": "query?"}}),
            "bdb80f5d1fb5f375dcef9867d3e3b4b1ebd4e52228860ae58ef66e6b2cb9dea2")

    def test_smoke_report_fingerprints_unchanged(self):
        report = run_smoke()
        self.assertEqual(report["fixture_sha256"],
                         "dd0ec9507abc37d105e96120a4b3739f6851928f54b5323067ee4744d5fa5139")
        self.assertEqual(report["baseline"]["fingerprint"],
                         "3f584b52dd0682c734c6a76a88e617923c9269bada9a0e702d89b0c05ae6a5ae")
        self.assertEqual(report["candidate"]["fingerprint"],
                         "0e780a1a46c3796ff9f2a6212608fded27a817f4fd1fea382831f9a00fab28f7")

    def test_recorded_evaluation_fingerprint_unchanged(self):
        writer = InMemoryEvaluationWriter()
        ids = [UUID(int=i) for i in (11, 12, 13, 14, 15, 16)]
        writer.register_attempt(AttemptRecord(*ids[:5], "validation", "succeeded"))
        writer.register_split(ids[0], ids[1], ids[5], "validation")
        evaluation = writer.record_evaluation(
            role=EVALUATOR_ROLE, workspace_id=ids[0], project_id=ids[1],
            campaign_id=ids[2], experiment_id=ids[3], attempt_id=ids[4],
            split_id=ids[5], stage="validation", evaluation_key="key-1",
            evaluator_build="eval-v1", input_sha256="a" * 64, passed=True,
            metrics=Metrics(recall_at_10=1.0, mrr_at_10=0.5, question_count=3))
        self.assertEqual(evaluation.fingerprint,
                         "ce4251ad1e799043be9ec4015713fb412c6170b6717413ec61348013b5c3b54b")

    def test_candidate_and_knowledge_fingerprints_unchanged(self):
        self.assertEqual(CandidateConfig().fingerprint(),
                         "eb464e49239a5f6c184e01700a8b951224f9b9f28dcf8081b068e3e8f444cbcc")
        self.assertEqual(
            CandidateConfig(retrieval_mode="hybrid", rrf_k=60, chunk_size=256,
                            chunk_overlap=32, bm25_b=0.0).fingerprint(),
            "a0b3a51c54823dbeeeed8206c394bba59f7569d89895d704a09df267165cac45")
        self.assertEqual(KnowledgeRetrievalSettings().fingerprint(),
                         "c2fafe9957a906aba74362ba8805cbdf0506615f94dc2ae6ec260fef1058e5a0")
        self.assertEqual(
            KnowledgeRetrievalSettings(retrieval_mode="bm25", top_k=5, rrf_k=None).fingerprint(),
            "06c836a43bfd0e186bce7c775ebb9a7339d7189b023394553d8fd59637a5abb6")

    def test_knowledge_ids_unchanged_under_uuid_scope(self):
        scope = Scope.parse("00000000-0000-0000-0000-0000000000aa",
                            "00000000-0000-0000-0000-0000000000bb")
        index = KnowledgeIndex()
        result = index.ingest(scope, "doc-1",
                              "Alpha paragraph about retrieval.\n\nBeta paragraph about ranking.")
        self.assertEqual(result.version_id,
                         "sv-ff4d24f7bed54dd501b647733caf4dabdd95297418a2cfe90673201dc1e2c68f")
        self.assertEqual(list(result.chunk_ids),
                         ["d722f07f38107e084b4dbfe85667763c03d17e771b6316a9ec49c4fd19f2af26"])
        self.assertEqual(index.fingerprint(scope),
                         "d20c2836af8fdd15f90472dd5f16670bd4b6038ceaf50e3b154ab38c2117e818")
        event = FindingOutbox(index).record(
            scope, Finding(finding_id="f-1", run_ref="run-1",
                           summary="Length normalization helped.", kind="observation",
                           sources=(FindingSource(source_id="doc-1"),), revision=1))
        self.assertEqual(event.event_id,
                         "9d42a30a4fd19af1e1b161bd2dedb0a8c85dd94797f03e70f72dcd120a275313")

    def test_strict_by_default_and_explicit_str_coercion(self):
        with self.assertRaises(TypeError):
            fingerprint(UUID(int=1))
        self.assertEqual(fingerprint(UUID(int=1), default=str),
                         fingerprint("00000000-0000-0000-0000-000000000001"))
        self.assertEqual(fingerprint({"a": 1}), fingerprint({"a": 1}))


class _Probe(Contract):
    count: int
    ratio: float


class ContractTests(unittest.TestCase):
    def test_strict_frozen_forbid_extra_no_nan(self):
        probe = _Probe(count=1, ratio=0.5)
        with self.assertRaises(ValidationError):
            _Probe(count="1", ratio=0.5)          # strict: no string coercion
        with self.assertRaises(ValidationError):
            _Probe(count=1, ratio=0.5, extra=2)   # extra=forbid
        with self.assertRaises(ValidationError):
            _Probe(count=1, ratio=float("nan"))   # allow_inf_nan=False
        with self.assertRaises(ValidationError):
            probe.count = 2                        # frozen

    def test_agents_contracts_stay_strict_through_kernel_base(self):
        scope = ResearchScope(workspace_id=UUID(int=1), project_id=UUID(int=2),
                              campaign_id=UUID(int=3))
        self.assertEqual(scope.workspace_id, UUID(int=1))
        with self.assertRaises(ValidationError):
            ResearchScope(workspace_id="00000000-0000-0000-0000-000000000001",
                          project_id=UUID(int=2), campaign_id=UUID(int=3))


class ScopeTests(unittest.TestCase):
    def test_uuid_fields_equality_and_hash(self):
        first = Scope(workspace_id=UUID(int=1), project_id=UUID(int=2))
        self.assertEqual(first, Scope(workspace_id=UUID(int=1), project_id=UUID(int=2)))
        self.assertEqual(hash(first), hash(Scope(workspace_id=UUID(int=1), project_id=UUID(int=2))))
        self.assertNotEqual(first, Scope(workspace_id=UUID(int=1), project_id=UUID(int=3)))

    def test_parse_validates_uuid_form(self):
        parsed = Scope.parse("00000000-0000-0000-0000-000000000001",
                             UUID(int=2))
        self.assertEqual(parsed, Scope(workspace_id=UUID(int=1), project_id=UUID(int=2)))
        with self.assertRaises(ValueError):
            Scope.parse("ws-1", UUID(int=2))
        with self.assertRaises(ValidationError):
            Scope(workspace_id="00000000-0000-0000-0000-000000000001", project_id=UUID(int=2))


class ProblemTests(unittest.TestCase):
    def test_body_shape_matches_the_apis_existing_problem_json(self):
        problem = Problem(404, "RESOURCE_NOT_FOUND", "Not Found", "Campaign not found.")
        self.assertEqual(problem.to_dict(), {
            "type": "about:blank", "title": "Not Found", "status": 404,
            "detail": "Campaign not found.", "code": "RESOURCE_NOT_FOUND",
            "request_id": "unknown",
        })
        self.assertEqual(str(problem), "Campaign not found.")
        self.assertEqual((problem.status, problem.code), (404, "RESOURCE_NOT_FOUND"))

    def test_request_id_and_errors_rendering(self):
        problem = Problem(422, "VALIDATION", "Invalid", "Bad fields.",
                          errors=[{"field": "top_k"}])
        body = problem.to_dict(request_id="req-9")
        self.assertEqual(body["request_id"], "req-9")
        self.assertEqual(body["errors"], [{"field": "top_k"}])
        self.assertNotIn("errors", Problem(500, "X", "T", "D.").to_dict())


if __name__ == "__main__":
    unittest.main()
