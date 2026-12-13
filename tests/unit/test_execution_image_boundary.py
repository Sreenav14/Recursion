"""Offline checks of the checked-in smoke execution image and index selectors."""

import re
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = ROOT / "infrastructure/docker/Dockerfile"
OPENSEARCH_BOOTSTRAP = ROOT / "infrastructure/opensearch/bootstrap-benchmark.sh"
COMPOSE = ROOT / "compose.yaml"
PUBLIC_FIXTURE = "benchmarks/synthetic/recursion_benchmarks/smoke_fixture.json"
PROJECT_PUBLIC_INPUTS = (
    """RUN python -c 'import json; f = json.load(open("/tmp/smoke_fixture.json")); """
    """json.dump({k: f[k] for k in ("documents", "questions")}, open("/tmp/public_inputs.json", "w"))'"""
)
EXECUTION_INSTRUCTIONS = {
    "base": (
        "WORKDIR /app",
        "ENV PYTHONPATH=/app/src PYTHONDONTWRITEBYTECODE=1",
    ),
    "fixture-export": (
        f"COPY {PUBLIC_FIXTURE} /tmp/smoke_fixture.json",
        PROJECT_PUBLIC_INPUTS,
    ),
    "core-runtime": (
        "COPY workers/execution/requirements.txt /tmp/requirements.txt",
        "RUN python -m pip install --no-cache-dir --only-binary=:all: -r /tmp/requirements.txt",
    ),
    "execution": (
        "COPY src/research/__init__.py /app/src/research/__init__.py",
        "COPY src/research/kernel /app/src/research/kernel",
        "COPY src/research/experiments /app/src/research/experiments",
        "COPY workers/execution/main.py /app/workers/execution/main.py",
        "COPY --from=fixture-export /tmp/public_inputs.json /app/workers/execution/public_inputs.json",
        "USER 10001:10001",
        'ENTRYPOINT ["python", "/app/workers/execution/main.py"]',
    ),
}
PARENTS = {"fixture-export": "base", "core-runtime": "base", "execution": "core-runtime"}
INDEX_PATTERNS = {
    ("benchmark", "recursion_benchmark"): '"ar-cand-smoke-*"',
    ("campaign", "recursion_campaign"): '"ar-cand-campaign-*"',
    ("development-review", "recursion_development_review"): '"ar-cand-development-*"',
}


class ExecutionImageBoundaryTests(unittest.TestCase):
    def _assert_image(self, dockerfile):
        parent = {}
        instructions = {}
        stage = None
        # The targeted stages deliberately use single-line instructions. Do
        # not silently ignore Dockerfile directives, continuations, or RUN.
        for line in map(str.strip, dockerfile.splitlines()):
            if not line:
                continue
            if line.startswith("#"):
                self.assertIsNone(re.match(r"#\s*(escape|syntax)\s*=", line, re.I))
                continue
            if re.match(r"FROM(?:\s|$)", line, re.I):
                match = re.fullmatch(r"FROM (\S+) AS ([a-z][a-z0-9-]*)", line, re.I)
                self.assertIsNotNone(match, "Review changed Dockerfile stage declarations")
                image, stage = match.groups()
                stage = stage.lower()
                self.assertNotIn(stage, instructions)
                parent[stage] = image
                instructions[stage] = []
            elif stage is None:
                self.fail("Review global build directives before the first stage")
            else:
                instructions[stage].append(line)

        self.assertRegex(parent["base"], r"^python:\d+\.\d+\.\d+-slim(?:@sha256:[0-9a-f]{64})?$")
        for child, expected_parent in PARENTS.items():
            self.assertEqual(parent.get(child), expected_parent, f"Unexpected source stage for {child}")
        for stage, approved in EXECUTION_INSTRUCTIONS.items():
            self.assertEqual(tuple(instructions.get(stage, ())), approved, f"Unexpected executable build input in {stage}")

    def _assert_index_scope(self, bootstrap):
        for (mode, role), patterns in INDEX_PATTERNS.items():
            definitions = re.findall(rf"^\s*{mode}\)[^\n]+$", bootstrap, re.MULTILINE)
            self.assertEqual(len(definitions), 1, f"Expected one {mode} index grant")
            self.assertEqual(definitions[0].strip(), f"{mode}) role={role}; patterns='{patterns}' ;;")
        self.assertEqual(len(re.findall(r"index_patterns.+?\[\$patterns\]", bootstrap)), 1)

    def test_worker_image_only_includes_the_public_fixture_projection(self):
        self._assert_image(DOCKERFILE.read_text(encoding="utf-8"))

    def test_build_guard_rejects_new_raw_copy_mount_or_fixture_fields(self):
        text = DOCKERFILE.read_text(encoding="utf-8")
        for bad in (
            text.replace("FROM core-runtime AS execution", "FROM cli-runtime AS execution"),
            text.replace("FROM core-runtime AS execution",
                         "FROM core-runtime AS execution\nCOPY benchmarks/ /app/benchmarks/"),
            text.replace("FROM base AS core-runtime",
                         "FROM base AS core-runtime\nRUN --mount=type=bind,target=/private cat /private/data"),
            text.replace('("documents", "questions")', '("documents", "questions", "labels")'),
        ):
            with self.assertRaises(AssertionError):
                self._assert_image(bad)

    def test_candidate_index_roles_only_receive_their_own_index_family(self):
        text = OPENSEARCH_BOOTSTRAP.read_text(encoding="utf-8")
        self._assert_index_scope(text)
        with self.assertRaises(AssertionError):
            self._assert_index_scope(text.replace("ar-cand-campaign-*", "ar-*"))

    def _assert_smoke_mounts(self, compose):
        service = re.search(r"^  opensearch-benchmark:\s*\n((?:^    [^\n]*\n|^\n)+)", compose, re.MULTILINE)
        self.assertIsNotNone(service, "Review changed benchmark service declaration in base Compose")
        body = service.group(1)
        self.assertRegex(body, r"(?m)^      target: execution$")
        self.assertNotRegex(body, r"(?m)^    (configs|secrets|env_file|volumes_from|extends):")
        mounts = re.search(r"^    volumes:\s*\n((?:^      [^\n]*\n)+)", body, re.MULTILINE)
        self.assertIsNotNone(mounts, "Review changed benchmark volume structure in base Compose")
        self.assertEqual(mounts.group(1).splitlines(), [
            "      - type: bind",
            "        source: ${RECURSION_BENCHMARK_CA_PATH:-./.local/opensearch-ca.pem}",
            "        target: /run/recursion/opensearch-ca.pem",
            "        read_only: true",
            "        bind:",
            "          create_host_path: false",
        ])

    def test_base_compose_smoke_target_mounts_only_the_read_only_ca(self):
        text = COMPOSE.read_text(encoding="utf-8")
        self._assert_smoke_mounts(text)
        unsafe = text.replace("          create_host_path: false\n\n  evaluator:",
                              "          create_host_path: false\n      - ./private:/app/private:ro\n\n  evaluator:")
        self.assertNotEqual(text, unsafe)
        with self.assertRaises(AssertionError):
            self._assert_smoke_mounts(unsafe)
