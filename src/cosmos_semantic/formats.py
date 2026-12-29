"""Checks on metric display formats (DEC-172) for ``cosmos validate``.

A metric with ``format: {type: percent}`` displays a fraction: ``0.25`` as 25% (DEC-162). A
metric whose expression already multiplies by 100, such as ``100.0 * {a} / {b}``, is on a
0 to 100 scale, so a percent format would display it 100 times too large. ``cosmos validate``
warns about it; the model stays valid, since the format is metadata only and never changes
the number computed or the SQL generated.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from cosmos_semantic.compiler import Issue
from cosmos_semantic.spec import CumulativeMetric, DerivedMetric, RatioMetric, SimpleMetric

if TYPE_CHECKING:
    from cosmos_semantic.compiler import SemanticGraph

# A multiplication by 100 (`100 *`, `100.0 *` / `* 100`, `*100.00`), not by 1000 or 1.5.
_HUNDRED_TIMES = re.compile(r"(?<![\w.])100(?:\.0*)?\s*\*")
_TIMES_HUNDRED = re.compile(r"\*\s*100(?:\.0*)?(?![\w.])")
# String literals, quoted identifiers and comments (DEC-184), matched left to right in one
# pass, so a `--` inside a string does not start a comment and a `'` inside a comment does
# not start a string. Strings and identifiers become empty, comments a space. An unclosed
# quote (as left by a backslash escape such as `'it\'s'`) stays code, so it hides nothing.
_LEXEMES = re.compile(
    r"(?P<string>'(?:[^']|'')*')"
    r'|(?P<ident>"(?:[^"]|"")*")'
    r"|(?P<comment>--[^\n]*|/\*.*?(?:\*/|\Z))",
    re.DOTALL,
)


def _code(expr: str) -> str:
    """The expression without its comments, and with its strings and quoted names emptied."""

    def blank(m: re.Match[str]) -> str:
        if m.lastgroup == "string":
            return "''"
        if m.lastgroup == "ident":
            return '""'
        return " "

    return _LEXEMES.sub(blank, expr)


def multiplies_by_100(expr: str | None) -> bool:
    """Whether an expression multiplies by the literal 100 outside its strings and comments.

    A 100 that is a divisor, as in `{points} / 100 * {base}` or `{points} / 100.0`, converts
    a percentage back to a fraction and is not flagged (DEC-184).
    """
    if not expr:
        return False
    code = _code(expr)
    if _TIMES_HUNDRED.search(code):
        return True
    return any(not code[: m.start()].rstrip().endswith("/") for m in _HUNDRED_TIMES.finditer(code))


def _measure_expr(graph: SemanticGraph, name: str) -> tuple[str, str] | None:
    """(where, expr) of the measure a name reads: a measure, or a simple metric's measure."""
    metric = graph.metrics.get(name)
    if isinstance(metric, SimpleMetric):
        name = metric.measure
    owner = graph.measure_owner.get(name)
    if owner is None:
        return None
    measure = graph.models[owner].measures[name]
    if measure.expr is None:
        return None
    return f"measure `{name}`", measure.expr


def _scaled_expressions(graph: SemanticGraph, metric) -> list[tuple[str, str]]:
    """The expressions that set the scale of a metric's value: a derived metric's `expr`, or
    the `expr` of the measure a simple or cumulative metric aggregates, or of a ratio's
    numerator. Filters do not set the scale and are not read."""
    if isinstance(metric, DerivedMetric):
        return [("its `expr`", metric.expr)]
    if isinstance(metric, SimpleMetric | CumulativeMetric):
        found = _measure_expr(graph, metric.measure)
    elif isinstance(metric, RatioMetric):
        found = _measure_expr(graph, metric.numerator)
    else:
        found = None
    return [found] if found else []


def percent_format_issues(graph: SemanticGraph) -> list[Issue]:
    """Warnings for ``cosmos validate`` (DEC-172): a metric with ``format: {type: percent}``
    whose expression already multiplies by 100 would display 100 times too large."""
    issues: list[Issue] = []
    for name, metric in graph.metrics.items():
        if metric.format is None or metric.format.type != "percent":
            continue
        for where, expr in _scaled_expressions(graph, metric):
            if not multiplies_by_100(expr):
                continue
            issues.append(
                Issue(
                    "warning",
                    f"metrics.{name}",
                    f"`format: {{type: percent}}` displays a fraction (0.25 as 25%), but "
                    f"{where} already multiplies by 100 (`{expr}`), so values would display "
                    "100 times too large; use `type: number`, or remove the `* 100` "
                    "(see docs/semantic-model.md#display-format)",
                )
            )
            break
    return issues
