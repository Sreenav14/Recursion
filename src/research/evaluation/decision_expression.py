"""Interpret a bounded Python expression over integer features without Python execution."""

import ast
import operator


_ARITHMETIC = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
               ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}
_COMPARISONS = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
                ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge}


def compile_decision_expression(source, feature_names):
    """Return a pure callable over the named features. Reject all other syntax."""
    if not isinstance(source, str) or not 1 <= len(source) <= 400:
        raise ValueError("Decision code must be a single expression of up to 400 characters.")
    try:
        root = ast.parse(source.strip(), mode="eval")
    except SyntaxError as error:
        raise ValueError("Decision code is not a valid expression.") from error
    allowed = {ast.Expression, ast.Name, ast.Load, ast.Constant, ast.BinOp, ast.UnaryOp,
               ast.BoolOp, ast.Compare, ast.IfExp, ast.And, ast.Or, ast.Not, ast.USub,
               *_ARITHMETIC, *_COMPARISONS}
    nodes = list(ast.walk(root))
    if len(nodes) > 64 or any(type(node) not in allowed for node in nodes):
        raise ValueError("Decision code contains prohibited syntax or exceeds its complexity bound.")
    if any(isinstance(node, ast.Name) and node.id not in feature_names for node in nodes):
        raise ValueError("Decision code references an unknown feature.")
    if any(isinstance(node, ast.Constant) and
           (type(node.value) not in (int, bool) or abs(node.value) > 1_000_000) for node in nodes):
        raise ValueError("Decision code permits only bounded integer and boolean literals.")

    def evaluate(node, features):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            return features[node.id]
        if isinstance(node, ast.BinOp):
            result = _ARITHMETIC[type(node.op)](evaluate(node.left, features), evaluate(node.right, features))
            if abs(result) > 1_000_000_000_000:
                raise ValueError("Decision code exceeded its arithmetic bound.")
            return result
        if isinstance(node, ast.UnaryOp):
            value = evaluate(node.operand, features)
            return not value if isinstance(node.op, ast.Not) else -value
        if isinstance(node, ast.BoolOp):
            for item in node.values:
                value = evaluate(item, features)
                if bool(value) != isinstance(node.op, ast.And):
                    break
            return value
        if isinstance(node, ast.Compare):
            left = evaluate(node.left, features)
            for op, operand in zip(node.ops, node.comparators, strict=True):
                right = evaluate(operand, features)
                if not _COMPARISONS[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.IfExp):
            branch = node.body if evaluate(node.test, features) else node.orelse
            return evaluate(branch, features)
        raise ValueError("Decision code contains an unsupported node.")

    def decide(features):
        result = evaluate(root.body, features)
        if type(result) is not bool:
            raise ValueError("Decision code must return a boolean.")
        return result

    return decide
