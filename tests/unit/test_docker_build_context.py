"""Protect strict Docker context inputs without contacting a Docker daemon."""
from pathlib import Path
import shlex
from unittest import TestCase


ROOT = Path(__file__).resolve().parents[2]


class DockerBuildContextTests(TestCase):
    def test_private_runtime_copies_have_explicit_context_entries(self):
        ignore = set((ROOT / ".dockerignore").read_text().splitlines())
        dockerfile = ROOT / "infrastructure/docker/Dockerfile"
        for line in dockerfile.read_text().splitlines():
            if not line.startswith("COPY ") or line.startswith("COPY --from="):
                continue
            _, name, *_ = shlex.split(line)
            source = ROOT / name
            with self.subTest(source=name):
                self.assertTrue(source.exists(), "Docker COPY source is missing from checkout")
                if source.is_file() and not name.startswith("src/research/"):
                    self.assertIn("!" + name, ignore)
        self.assertIn("**", ignore, "Repository build context must default to denied")
        self.assertNotIn("!benchmarks/**", ignore)
