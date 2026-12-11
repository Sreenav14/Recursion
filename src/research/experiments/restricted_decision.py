"""Compile a closed integer-comparison expression into a fixed guest program."""

import ast
from hashlib import sha256


_COMPARE = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">="}
_LIMIT = 1_000_000


def compile_guest_decision(source: str, feature_names: tuple[str, ...]) -> str:
    """Translate allowed nodes only. Original source never reaches the guest interpreter."""
    if not 1 <= len(source) <= 400 or not 1 <= len(feature_names) <= 8 or len(set(feature_names)) != len(feature_names):
        raise ValueError("Invalid candidate or feature schema")
    try:
        root = ast.parse(source.strip(), mode="eval")
    except SyntaxError as error:
        raise ValueError("Invalid candidate expression") from error
    if sum(1 for _ in ast.walk(root)) > 64:
        raise ValueError("Candidate expression exceeds its complexity limit")
    slots = {name: "($%d+0)" % number for number, name in enumerate(feature_names, 1)}

    def integer(node):
        if isinstance(node, ast.Name) and node.id in slots:
            return slots[node.id]
        negative = isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub)
        value = node.operand if negative else node
        if isinstance(value, ast.Constant) and type(value.value) is int and abs(value.value) <= _LIMIT:
            return f"({-value.value if negative else value.value})"
        raise ValueError("An operand must be a named integer feature or bounded literal")

    def condition(node):
        if isinstance(node, ast.Constant) and type(node.value) is bool:
            return "1" if node.value else "0"
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _COMPARE:
            return f"({integer(node.left)} {_COMPARE[type(node.ops[0])]} {integer(node.comparators[0])})"
        if isinstance(node, ast.BoolOp):
            separator = " && " if isinstance(node.op, ast.And) else " || "
            return f"({separator.join(condition(part) for part in node.values)})"
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return f"(!{condition(node.operand)})"
        raise ValueError("Candidate permits only boolean combinations of integer comparisons")

    expression = condition(root.body)
    return f"NF != {len(slots)} {{ exit 2 }} {{ print ({expression}) ? 1 : 0 }}"


def decision_packet(feature_names: tuple[str, ...], rows: list[dict[str, int]]) -> bytes:
    """Serialize feature values alone. Labels and evaluator metadata have no wire field."""
    if not 1 <= len(rows) <= 200:
        raise ValueError("Candidate inputs must contain between 1 and 200 rows")
    keys = set(feature_names)
    if any(row.keys() != keys or any(type(value) is not int or abs(value) > _LIMIT for value in row.values())
           for row in rows):
        raise ValueError("Candidate feature values do not match their schema")
    packet = "".join(" ".join(str(row[name]) for name in feature_names) + "\n" for row in rows).encode("ascii")
    if len(packet) > 4096:
        raise ValueError("Candidate input packet exceeds 4 KiB")
    return packet


def decision_provenance(source: str, program: str, packet: bytes):
    return {"profile": "integer-decision-v1", "source_sha256": sha256(source.encode()).hexdigest(),
            "program_sha256": sha256(program.encode()).hexdigest(), "input_sha256": sha256(packet).hexdigest()}


def restricted_workspace_source(manifest: dict, *, expected_version: str) -> str:
    from .workspace import ExperimentalWorkspace

    workspace = ExperimentalWorkspace.verify_manifest(manifest, expected_version=expected_version)
    if (not workspace.entrypoint.endswith(".py") or any(
        file.path != workspace.entrypoint and file.kind not in ("test", "development_data") for file in workspace.files
    )):
        raise ValueError("Restricted decision workspaces require one Python expression and no dependencies or configuration.")
    return next(file.content for file in workspace.files if file.path == workspace.entrypoint)
