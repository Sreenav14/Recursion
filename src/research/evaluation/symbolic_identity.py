"""Deterministic identities over multivariate rational polynomials.

Expressions are parsed as data; no Python code, imports, calls, or attributes
are executed. The result concerns only the submitted identity over rational
polynomials, not the truth of its scientific premises or a complete proof.
"""
import ast
from fractions import Fraction

from ..kernel import fingerprint

MAX_NODES = 96
MAX_TERMS = 256
MAX_DEGREE = 12
MAX_BITS = 256
MAX_PRODUCTS = 4096


def _bounded(poly):
    poly = {term: value for term, value in poly.items() if value}
    if len(poly) > MAX_TERMS or any(
        len(term) > MAX_DEGREE or value.numerator.bit_length() > MAX_BITS
        or value.denominator.bit_length() > MAX_BITS for term, value in poly.items()
    ):
        raise ValueError("Polynomial exceeds the trusted verification bound.")
    return poly


def _constant(value):
    return {(): Fraction(value)} if value else {}


def _add(left, right, sign=1):
    result = dict(left)
    for term, value in right.items():
        result[term] = result.get(term, Fraction(0)) + sign * value
    return _bounded(result)


def _multiply(left, right):
    if len(left) * len(right) > MAX_PRODUCTS:
        raise ValueError("Polynomial multiplication exceeds the trusted bound.")
    result = {}
    for first, a in left.items():
        for second, b in right.items():
            term = tuple(sorted(first + second))
            if len(term) > MAX_DEGREE:
                raise ValueError("Polynomial degree exceeds the trusted bound.")
            result[term] = result.get(term, Fraction(0)) + a * b
    return _bounded(result)


def _parse(expression):
    if type(expression) is not str or not 1 <= len(expression) <= 400:
        raise ValueError("Submit one bounded expression.")
    tree = ast.parse(expression.strip(), mode="eval")
    nodes = list(ast.walk(tree))
    allowed = {ast.Expression, ast.Constant, ast.Name, ast.Load, ast.UnaryOp,
               ast.BinOp, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.USub, ast.UAdd}
    if len(nodes) > MAX_NODES or any(type(node) not in allowed for node in nodes):
        raise ValueError("Only bounded rational polynomial syntax is supported.")

    def normalize(node):
        if type(node) is ast.Constant:
            if type(node.value) is not int or abs(node.value) > 10**12:
                raise ValueError("Use bounded integer constants and explicit rational division.")
            return _constant(node.value)
        if type(node) is ast.Name:
            if not node.id.isascii() or not node.id.isidentifier() or len(node.id) > 32:
                raise ValueError("Use a bounded ASCII variable name.")
            return {(node.id,): Fraction(1)}
        if type(node) is ast.UnaryOp:
            value = normalize(node.operand)
            return value if type(node.op) is ast.UAdd else _add({}, value, -1)
        if type(node) is ast.BinOp:
            left = normalize(node.left)
            if type(node.op) is ast.Pow:
                exponent = node.right
                if (type(exponent) is not ast.Constant or type(exponent.value) is not int
                        or not 0 <= exponent.value <= MAX_DEGREE):
                    raise ValueError("Only bounded nonnegative integer powers are supported.")
                result = _constant(1)
                for _ in range(exponent.value):
                    result = _multiply(result, left)
                return result
            right = normalize(node.right)
            if type(node.op) is ast.Add:
                return _add(left, right)
            if type(node.op) is ast.Sub:
                return _add(left, right, -1)
            if type(node.op) is ast.Mult:
                return _multiply(left, right)
            if type(node.op) is ast.Div:
                if set(right) != {()}:
                    raise ValueError("Division requires a nonzero constant denominator.")
                return _bounded({term: value / right[()] for term, value in left.items()})
        raise ValueError("Unsupported polynomial syntax.")

    return normalize(tree.body)


def verify_polynomial_identity(left, right):
    """Return a reproducible check, not an authorization or theorem verdict."""
    if (type(left) is not str or type(right) is not str
            or not 1 <= len(left) <= 400 or not 1 <= len(right) <= 400):
        return {"status": "unsupported", "operator": "rational-polynomial-v1"}
    receipt = {"operator": "rational-polynomial-v1", "input_sha256": fingerprint([left, right]),
               "left": left, "right": right,
               "scope": "Equality of the submitted rational polynomials only."}
    try:
        a, b = _parse(left), _parse(right)
    except (SyntaxError, ValueError, ArithmeticError, RecursionError):
        return receipt | {"status": "unsupported"}
    def canonical(poly):
        return [[list(term), value.numerator, value.denominator]
                for term, value in sorted(poly.items())]
    return receipt | {"status": "verified_identity" if a == b else "nonidentity",
                      "left_sha256": fingerprint(canonical(a)), "right_sha256": fingerprint(canonical(b))}
