"""Check the kernel's direct imports without importing application code."""

import ast
from importlib.util import resolve_name
from pathlib import Path
from sys import stdlib_module_names
from unittest import TestCase


KERNEL = Path(__file__).resolve().parents[2] / "src/research/kernel"

# Existing typed benchmark dependency; all other kernel modules stay independent.
_EXISTING_EDGE = ("research.kernel.research_contracts", "research.evaluation.decision_rules.DecisionBenchmark")


def kernel_import_violations(source: str, module: str, package: str) -> list[tuple[int, str]]:
    violations = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            origin = node.module or ""
            if node.level:
                origin = resolve_name("." * node.level + origin, package)
            imported = [f"{origin}.{alias.name}" for alias in node.names]
        else:
            continue
        for target in imported:
            if (
                target.split(".", 1)[0] not in stdlib_module_names | {"pydantic"}
                and target != "research.kernel"
                and not target.startswith("research.kernel.")
                and (module, target) != _EXISTING_EDGE
            ):
                violations.append((node.lineno, target))
    return violations


class KernelBoundaryTests(TestCase):
    def test_kernel_does_not_depend_on_services_or_adapters(self):
        files = sorted(KERNEL.rglob("*.py"))
        self.assertTrue(files)
        violations = []
        for path in files:
            parts = path.relative_to(KERNEL).with_suffix("").parts
            module = ".".join(("research", "kernel", *parts))
            package = module.rsplit(".", 1)[0]
            for line, target in kernel_import_violations(path.read_text(encoding="utf-8"), module, package):
                violations.append(f"{path.relative_to(KERNEL)}:{line}: {target}")
        self.assertEqual(violations, [], "\n".join(violations))

    def test_checks_relative_absolute_grouped_and_local_imports(self):
        source = (
            "from .contracts import Contract\n"
            "from pydantic import Field\n"
            "from .. import api as web\n"
            "import os, research.persistence as db\n"
            "def run():\n"
            "    from research.orchestration import worker\n"
        )
        self.assertEqual(kernel_import_violations(source, "research.kernel.contracts", "research.kernel"), [
            (3, "research.api"), (4, "research.persistence"), (6, "research.orchestration.worker"),
        ])

