"""Seal RET-01 pair-score AST as data and run a trusted driver in Microsandbox."""

import ast
from hashlib import sha256
from pathlib import Path
from typing import NamedTuple

from ..evaluation.architecture_ret01_readiness import TASK, PUBLIC, decode_pair_report
from ..kernel import fingerprint
from . import architecture_ret01_pair_guest as guest
from .architecture_benchmark_execution import _run_feature_pilot
from .workspace import ExperimentalWorkspace

_PAIR_SCHEMA = fingerprint({"task": TASK, "protocol": "ret01-pair-score-v1", "features": guest.FEATURES})
_NODES = {ast.Add:"+", ast.Sub:"-", ast.Mult:"*", ast.FloorDiv:"//", ast.Mod:"%",
          ast.Lt:"<", ast.LtE:"<=", ast.Gt:">", ast.GtE:">=", ast.Eq:"==", ast.NotEq:"!="}


def pair_score_ir(source):
    if type(source) is not str or not 1 <= len(source) <= 1200:
        raise ValueError("RET-01 requires one bounded integer score expression")
    root = ast.parse(source.strip(), mode="eval")
    if sum(1 for _ in ast.walk(root)) > 96:
        raise ValueError("RET-01 expression is too large")

    def visit(node):
        if isinstance(node, ast.Constant) and type(node.value) is int and abs(node.value) <= 10**6:
            return node.value
        if isinstance(node, ast.Name) and node.id in guest.FEATURES:
            return node.id
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return ["-", 0, visit(node.operand)]
        if isinstance(node, ast.BinOp) and type(node.op) in _NODES:
            return [_NODES[type(node.op)], visit(node.left), visit(node.right)]
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _NODES:
            return [_NODES[type(node.ops[0])], visit(node.left), visit(node.comparators[0])]
        if isinstance(node, ast.IfExp):
            return ["?", visit(node.test), visit(node.body), visit(node.orelse)]
        raise ValueError("Unsupported expression in RET-01")
    return visit(root.body)


class Ret01NativeResult(NamedTuple):
    prediction_bytes: bytes
    receipt: dict


async def run_ret01_pair_pilot(provider, *, manifest, expected_version, payload, projected_sha256,
                              scope, attempt_id, image_ref, active, approved, host_ready):
    if type(payload) is not bytes or sha256(payload).hexdigest() != projected_sha256:
        raise PermissionError("RET-01 features do not match the scoped evaluator projection")
    candidate = ExperimentalWorkspace.verify_manifest(manifest, expected_version=expected_version)
    if len(candidate.files) != 1 or candidate.entrypoint != "main.py":
        raise ValueError("RET-01 requires exactly one sealed expression")
    expression = candidate.files[0].content
    tree = pair_score_ir(expression)
    driver = Path(guest.__file__).read_text(encoding="utf-8")
    # Only the bounded JSON-like AST is included. Original model text is not
    # inserted into any executable file. All file text is trusted or rendered
    # from typed integers, fixed operator names, and allowlisted feature names.
    main = driver + "\nif __name__ == '__main__':\n    main(" + repr(tree) + ")\n"
    workspace = candidate.model_copy(update={"files": [
        candidate.files[0].model_copy(update={"content": main})
    ]})
    compiled = workspace.manifest(parent_sha256=expected_version)
    result = await _run_feature_pilot(provider, scope=scope, attempt_id=attempt_id,
        manifest=compiled, expected_version=compiled["version_sha256"], public_sha256=PUBLIC,
        image_ref=image_ref, active=active, approved=approved, host_ready=host_ready, task=TASK,
        schema=_PAIR_SCHEMA, receipt_schema="ret01-pair-native-v1", build_input=lambda: payload,
        decode_output=decode_pair_report)
    receipt = dict(result.receipt)
    receipt.pop("receipt_sha256")
    receipt |= {"candidate_version_sha256": expected_version,
                "candidate_source_sha256": sha256(expression.encode("utf-8")).hexdigest(),
                "driver_sha256": sha256(driver.encode("utf-8")).hexdigest(),
                "scoring_calls": result.predictions["scoring_calls"]}
    return Ret01NativeResult(result.prediction_bytes, receipt | {"receipt_sha256": fingerprint(receipt)})
