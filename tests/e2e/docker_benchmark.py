"""Run the public BM25 benchmark twice using the real Compose services."""

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def compose(*args: str, input_text: str | None = None, capture: bool = False,
            env: dict[str, str]) -> str:
    result = subprocess.run(
        ["docker", "compose", *args], input=input_text, text=True, encoding="utf-8",
        stdout=subprocess.PIPE if capture else None, check=True, env=env,
    )
    return result.stdout if capture else ""


def main() -> None:
    password = os.environ.get("RECURSION_OPENSEARCH_BENCHMARK_PASSWORD")
    if not password:
        raise ValueError("set RECURSION_OPENSEARCH_BENCHMARK_PASSWORD in the local shell")

    scratch = Path(".local").resolve()
    scratch.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="benchmark-ca-", dir=scratch) as directory:
        run_benchmark(password, Path(directory) / "opensearch-ca.pem")


def run_benchmark(password: str, ca_path: Path) -> None:
    env = dict(os.environ, RECURSION_BENCHMARK_CA_PATH=ca_path.as_posix())
    compose("up", "-d", "--wait", "--wait-timeout", "240", "postgres", "opensearch", "object-store", env=env)
    compose("cp", "opensearch:/usr/share/opensearch/config/root-ca.pem", str(ca_path), env=env)
    compose("exec", "-T", "opensearch", "sh", "/run/recursion/bootstrap-benchmark.sh", env=env, input_text=json.dumps({
        "password": password, "opendistro_security_roles": ["recursion_benchmark"],
    }))
    compose("--profile", "tools", "build", "opensearch-benchmark", "evaluator", env=env)

    def run_pair() -> dict:
        rankings = compose("run", "--rm", "-T", "opensearch-benchmark", capture=True, env=env)
        return json.loads(compose("run", "--rm", "-T", "evaluator", input_text=rankings, capture=True, env=env))

    assert_image = """import os; from pathlib import Path
import json
root = Path('/app')
inputs = json.loads((root / 'workers/execution/public_inputs.json').read_text())
assert set(inputs) == {'documents', 'questions'}
assert not list(root.rglob('smoke_fixture.json'))
assert 'RECURSION_OPENSEARCH_PASSWORD' not in os.environ
"""
    compose("run", "--rm", "-T", "--entrypoint", "python", "opensearch-benchmark", "-c", assert_image, env=env)

    first = run_pair()
    compose("restart", "opensearch", env=env)
    compose("up", "-d", "--wait", "--wait-timeout", "240", "opensearch", env=env)
    second = run_pair()
    if first != second:
        raise ValueError("benchmark report changed after OpenSearch restart")
    print(json.dumps(second, indent=2, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Docker benchmark failed: {error}", file=sys.stderr)
        raise SystemExit(1) from None
