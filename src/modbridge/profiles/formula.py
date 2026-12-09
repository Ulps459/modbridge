"""Formulas of calculated points: `leistung_l1 + leistung_l2`, `abs(strom) * 230 / 1000`.

Only numbers, point ids, + - * /, brackets and min/max/abs/round are allowed. The text
is parsed once into a syntax tree and checked node by node; nothing is ever passed to
eval(), so a profile file cannot run code.
"""

from __future__ import annotations

import ast
import operator
from collections.abc import Callable, Mapping
from typing import Any

MAX_LENGTH = 300

_BINARY: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_UNARY: dict[type[ast.unaryop], Callable[[Any], Any]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
FUNCTIONS: dict[str, Callable[..., Any]] = {"min": min, "max": max, "abs": abs, "round": round}
_ARGS = {"min": (2, 20), "max": (2, 20), "abs": (1, 1), "round": (1, 2)}


class FormulaError(ValueError):
    """The formula uses something that is not allowed or cannot be read (German text)."""


def parse(text: str) -> ast.expr:
    """Checked syntax tree of `text`; raises FormulaError."""
    if not text.strip():
        raise FormulaError("Formel fehlt")
    if len(text) > MAX_LENGTH:
        raise FormulaError(f"Formel länger als {MAX_LENGTH} Zeichen")
    try:
        tree = ast.parse(text.strip(), mode="eval").body
    except SyntaxError as err:
        raise FormulaError(f"Formel nicht lesbar: {text!r}") from err
    _check(tree)
    return tree


def _check(node: ast.expr) -> None:
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, int | float):
            raise FormulaError(f"In Formeln sind nur Zahlen erlaubt, nicht {node.value!r}")
    elif isinstance(node, ast.Name):
        if node.id in FUNCTIONS:
            raise FormulaError(f"{node.id} braucht Klammern, z. B. {node.id}(a, b)")
    elif isinstance(node, ast.BinOp):
        if type(node.op) not in _BINARY:
            raise FormulaError("Erlaubt sind nur + - * / und Klammern")
        _check(node.left)
        _check(node.right)
    elif isinstance(node, ast.UnaryOp):
        if type(node.op) not in _UNARY:
            raise FormulaError("Erlaubt sind nur + - * / und Klammern")
        _check(node.operand)
    elif isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in FUNCTIONS or node.keywords:
            raise FormulaError(f"Erlaubte Funktionen: {', '.join(sorted(FUNCTIONS))}")
        low, high = _ARGS[node.func.id]
        if not low <= len(node.args) <= high:
            raise FormulaError(f"{node.func.id}: falsche Anzahl Werte")
        for arg in node.args:
            _check(arg)
    else:
        raise FormulaError("Erlaubt sind nur Zahlen, Punkt-IDs, + - * /, Klammern und min/max/abs")


def names(tree: ast.expr) -> set[str]:
    """Point ids the formula reads."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            continue
        if isinstance(node, ast.Name) and node.id not in FUNCTIONS:
            found.add(node.id)
    return found


def evaluate(tree: ast.expr, values: Mapping[str, float]) -> float | None:
    """Result with the given point values; None if it cannot be calculated (e.g. x / 0)."""
    try:
        result = _eval(tree, values)
    except (ZeroDivisionError, OverflowError, ValueError, TypeError, KeyError):
        return None
    if isinstance(result, bool) or not isinstance(result, int | float):
        return None
    result = float(result)
    return result if result == result and abs(result) != float("inf") else None


def _eval(node: ast.expr, values: Mapping[str, float]) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return values[node.id]
    if isinstance(node, ast.BinOp):
        return _BINARY[type(node.op)](_eval(node.left, values), _eval(node.right, values))
    if isinstance(node, ast.UnaryOp):
        return _UNARY[type(node.op)](_eval(node.operand, values))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        args = [_eval(arg, values) for arg in node.args]
        if node.func.id == "round" and len(args) == 2:
            args[1] = int(args[1])
        return FUNCTIONS[node.func.id](*args)
    raise ValueError("unexpected node")
