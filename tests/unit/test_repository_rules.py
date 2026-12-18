"""CI contracts for the Python application, migrations and public benchmark assets."""
import ast
import re
from pathlib import Path
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[2]


def violations(name, body):
    if name.endswith('/main.py') and not name.startswith('workers/'):
        yield 'launcher'
    if name.endswith(('_fixture.json', '_corpus.json', '_corpus.jsonl')) and not name.startswith('benchmarks/'):
        yield 'corpus'
    if not name.endswith('.py'):
        return
    if b'down_revision' in body and not name.startswith('migrations/versions/'):
        for node in ast.parse(body).body:
            if isinstance(node, (ast.AnnAssign, ast.Assign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if any(isinstance(t, ast.Name) and t.id == 'down_revision' for t in targets):
                    yield 'revision'
    if name.startswith('src/research/') and b'workers' in body:
        for node in ast.walk(ast.parse(body)):
            if isinstance(node, ast.ImportFrom):
                modules = [node.module or '']
            elif isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            else:
                continue
            for module in modules:
                if module.split('.')[0] == 'workers' and not (
                    name == 'src/research/development/scoped_lab_execution.py'
                    and module == 'workers.execution.sandbox_fixtures'
                ):
                    yield 'worker dependency'


class RepositoryRules(TestCase):
    def test_layout(self):
        errors = []
        for directory in ('src', 'workers', 'benchmarks', 'migrations', 'infrastructure'):
            for path in (ROOT / directory).rglob('*'):
                if path.suffix not in ('.py', '.json', '.jsonl'):
                    continue
                name = path.relative_to(ROOT).as_posix()
                for rule in violations(name, path.read_bytes() if path.suffix == '.py' else b''):
                    errors.append((name, rule))
        self.assertEqual(errors, [])

    def test_misplaced_assets_are_rejected(self):
        for name, body in (
            ('src/research/main.py', b''),
            ('src/research/tasks.py', b'from workers.execution import main'),
            ('workers/archive.py', b'down_revision: str = "earlier"'),
            ('infrastructure/benchmark_corpus.jsonl', b''),
        ):
            self.assertTrue(list(violations(name, body)), name)

    def test_root_has_no_mandatory_read_chain(self):
        guidance = (ROOT / 'AGENTS.md').read_bytes()
        self.assertLessEqual(len(guidance), 256)
        self.assertIsNone(re.search(rb'\.md\b|https?://', guidance, re.I))

