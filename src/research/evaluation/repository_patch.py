"""Validate exact patched bytes of the packaged fixture in a separate Python process."""

import hashlib
import inspect
import json
import os
import subprocess
import sys
from difflib import unified_diff

from ..kernel import fingerprint

_INTEGRATION = ((), ("missing",), ("red", "missing", "red"), ("blue", "red", "missing", "blue"))
_CHECK_CALLER = """
import hashlib, json, sys
data = json.load(sys.stdin)
source = data["source"]
if hashlib.sha256(source.encode()).hexdigest() != data["sha256"]:
    raise ValueError("fixture digest mismatch")
module = sys.modules["__main__"]
exec(compile(source, "repository_inventory.py", "exec"), vars(module))
output = []
for case in data["cases"]:
    catalog = module.Catalog(data["labels"])
    value = module.source_path(iter(case), catalog)
    output.append({"value": value, "calls": len(catalog.calls)})
print(json.dumps(output))
"""


def patch_protocol_fingerprint():
    return fingerprint([_CHECK_CALLER, _INTEGRATION, inspect.getsource(validate_inventory_patch)])


def validate_inventory_patch(labels):
    """Build from the bundled module. The caller cannot supply a path or code."""
    from recursion_benchmarks import repository_inventory as original

    source = inspect.getsource(original)
    baseline = inspect.getsource(original.source_path)
    registered = inspect.getsource(original.source_path_candidate)
    candidate = registered.replace("def source_path_candidate(", "def source_path(", 1)
    if source.count(baseline) != 1 or candidate == registered:
        raise ValueError("fixture patch cannot be mapped to its original function")
    patched = source.replace(baseline, candidate, 1)
    base_hash = hashlib.sha256(source.encode()).hexdigest()
    result_hash = hashlib.sha256(patched.encode()).hexdigest()
    diff = "".join(unified_diff(source.splitlines(keepends=True), patched.splitlines(keepends=True),
                                fromfile="a/repository_inventory.py", tofile="b/repository_inventory.py"))
    environment = {"SystemRoot": os.environ["SystemRoot"]} if "SystemRoot" in os.environ else {}
    output = subprocess.run(
        [sys.executable, "-I", "-S", "-c", _CHECK_CALLER], timeout=8, check=True,
        input=json.dumps({"source": patched, "sha256": result_hash, "cases": _INTEGRATION, "labels": labels}),
        capture_output=True, text=True, env=environment,
    )
    observed = json.loads(output.stdout)
    expected = []
    for skus in _INTEGRATION:
        value = original.source_path(iter(skus), original.Catalog(labels))
        expected.append({"value": value, "calls": int(bool(skus))})
    if observed != expected:
        return {"status": "integration_mismatch", "path": "repository_inventory.py"}
    return {
        "status": "verified_fixture_patch",
        "path": "repository_inventory.py",
        "cases": len(observed),
        "base_sha256": base_hash,
        "result_sha256": result_hash,
        "diff_sha256": hashlib.sha256(diff.encode()).hexdigest(),
        "diff": diff,
    }
