"""Offline checks for blinded condition setup without executing repository code."""

from hashlib import sha256
from pathlib import Path
import os
from unittest import TestCase
from unittest.mock import patch

from research.development.context_ablation_setup import _env, _identifier, _safe_parts, treatment_guidance


class ContextAblationSetupTests(TestCase):
    def test_git_environment_drops_caller_index_credentials_and_unrelated_environment(self):
        with patch.dict(os.environ, {"GIT_INDEX_FILE": "not-ours", "GIT_DIR": "not-ours",
                                     "OPENAI_API_KEY": "test-secret", "AWS_SESSION_TOKEN": "test-secret",
                                     "SystemRoot": "C:\\Windows"}, clear=True):
            clean = _env()
        self.assertNotIn("GIT_INDEX_FILE", clean)
        self.assertNotIn("GIT_DIR", clean)
        self.assertNotIn("OPENAI_API_KEY", clean)
        self.assertNotIn("AWS_SESSION_TOKEN", clean)
        self.assertEqual(clean["GIT_TERMINAL_PROMPT"], "0")

    def test_slot_ids_and_git_paths_cannot_escape_or_alias_control_paths(self):
        self.assertEqual(_identifier("slot-01"), "slot-01")
        self.assertEqual(_safe_parts("src/research/knowledge/ingestion.py"),
                         ("src", "research", "knowledge", "ingestion.py"))
        for invalid in ("..", "../shared", "C:\\Windows", "CON"):
            with self.subTest(identifier=invalid), self.assertRaises(ValueError):
                _identifier(invalid)
        for invalid in ("../outside", "src/../outside", "src/./alias", "/tmp/outside", "x/.git/config", "x/CON"):
            with self.subTest(name=invalid), self.assertRaises(PermissionError):
                _safe_parts(invalid)

    def test_exact_frozen_treatment_digests(self):
        expected = (
            ("A", 1002, "011696bc51bb27413c929d9cfaac9abae811544517f0aaa7d05576affe83e503"),
            ("B", 3202, "6f334e00907c6c135bf18446a3df5193717675cfbeea7b97ed8e5c4b5e2e9900"),
            ("C", 515, "6b4e7498359e4e918f2e26deb378cbd20ab6d39bf34653dccb227347cbffb001"),
        )
        for label, size, digest in expected:
            with self.subTest(treatment=label):
                data = treatment_guidance(Path.cwd(), label)
                self.assertEqual((len(data), sha256(data).hexdigest()), (size, digest))
