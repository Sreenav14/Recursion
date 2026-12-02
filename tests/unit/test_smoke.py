import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from research.evaluation.metrics import score_rankings
from research.evaluation.smoke import run_smoke
from research.experiments.retrieval import LexicalOperator, RetrievalConfig


class EvaluationTests(unittest.TestCase):
    def test_macro_scores_and_fixed_cutoff(self):
        documents = {str(i) for i in range(11)}
        metrics = score_rankings(
            {"one": {"1", "10"}, "two": {"9"}},
            {"one": [str(i) for i in range(11)], "two": []},
            document_ids=documents,
        )
        self.assertEqual(metrics.recall_at_10, 0.25)
        self.assertEqual(metrics.mrr_at_10, 0.25)
        self.assertEqual(metrics.question_count, 2)

    def test_rejects_invalid_rankings_and_labels(self):
        for labels, rankings in (
            ({"q": {"a"}}, {}),
            ({"q": {"a"}}, {"q": ["a", "a"]}),
            ({"q": {"a"}}, {"q": ["unknown"]}),
            ({"q": {"a"}}, {"q": "a"}),
            ({"q": set()}, {"q": ["a"]}),
            ({"q": {"unknown"}}, {"q": ["a"]}),
        ):
            with self.subTest(labels=labels, rankings=rankings), self.assertRaises(ValueError):
                score_rankings(labels, rankings, document_ids={"a"})


class SmokeTests(unittest.TestCase):
    def test_ties_use_document_id_and_zero_matches_are_omitted(self):
        operator = LexicalOperator({"z": "alpha", "a": "ALPHA", "b": "beta"}, RetrievalConfig(False))
        self.assertEqual(operator.retrieve("alpha alpha", limit=10), ["a", "z"])
        self.assertEqual(operator.retrieve("", limit=10), [])
        with self.assertRaises(ValueError):
            RetrievalConfig("false")

    def test_fixture_comparison_and_fingerprints(self):
        report = run_smoke()
        self.assertEqual(report, run_smoke())
        self.assertAlmostEqual(report["baseline"]["metrics"]["recall_at_10"], 2 / 3)
        self.assertEqual(report["candidate"]["metrics"]["recall_at_10"], 1.0)
        self.assertNotEqual(report["baseline"]["fingerprint"], report["candidate"]["fingerprint"])
        self.assertEqual(report["verification_status"], "development_only")

    def test_cli_repeated_writes_match_stdout(self):
        command = [sys.executable, "-m", "research.cli", "smoke"]
        stdout = subprocess.check_output(command, text=True)
        self.assertEqual(json.loads(stdout), run_smoke())
        with tempfile.NamedTemporaryFile(delete=False) as stream:
            destination = Path(stream.name)
            stream.write(b"old report")
        self.addCleanup(destination.unlink, missing_ok=True)
        for _ in range(2):
            subprocess.run([*command, "--output", str(destination)], check=True)
            self.assertEqual(destination.read_text(encoding="utf-8"), stdout)
