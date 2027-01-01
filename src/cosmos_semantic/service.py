"""Service shared by the REST API, the MCP server and the CLI: querying with evidence,
auditing, replay, impact analysis and serialization.

Admins are the subjects listed in ``COSMOS_CONSOLE_ADMINS`` (ADR 0012), plus the user that
``--allow-anonymous`` creates (local development), recognized by how it was created
(``Principal.local_anonymous``), never by its name. Only they see audit data about other people,
such as who queried the members a change affects.

Reconciliation cases (DEC-45) are declared by the operator in a file (``COSMOS_CHECK_CASES``,
the format ``cosmos check --cases`` reads). The API and MCP run them by id, never SQL from the
caller, and refuse a case when a row filter applies to it: row filters cannot be applied to its
hand-written SQL, so its row diff could show rows the caller may not see.

``COSMOS_QUERY_RATE_LIMIT`` (DEC-158, off by default) limits how many queries each caller runs:
``query``, ``dimension_values``, ``explain_change`` and ``replay`` with a requester (one request
each) take a token from the caller's bucket (``QueryRateLimiter``); over the limit they raise a
RateLimitError, audited, before anything is compiled or run. Showing SQL (``compile``) does not
reach the database and is not limited. Reconciliation is bounded by
``COSMOS_RECONCILE_MIN_INTERVAL`` instead, not by this limit."""

from __future__ import annotations

import datetime as dt
import decimal
import hashlib
import json
import logging
import math
import os
import re
import threading
import time
import uuid
from collections import OrderedDict
from fractions import Fraction
from pathlib import Path
from typing import Any

import pyarrow as pa
from pydantic import BaseModel, ConfigDict, Field

from cosmos_semantic.catalog import Catalog
from cosmos_semantic.engine import Engine
from cosmos_semantic.errors import (
    CosmosError,
    ModelError,
    NotFoundError,
    PolicyError,
    QueryError,
    RateLimitError,
)
from cosmos_semantic.evidence import (
    CONTRIBUTION_REL_TOLERANCE,
    EvidenceBuilder,
    EvidenceSigner,
    change_evidence,
    merge_row_filters,
    new_query_id,
    result_hash,
    sql_hash,
)
from cosmos_semantic.expressions import describe_filter
from cosmos_semantic.health import Health
from cosmos_semantic.planner import (
    FILTERS_DESCRIPTION,
    CompiledQuery,
    Filter,
    OutputColumn,
    Principal,
    QueryRequest,
)
from cosmos_semantic.spec import RatioMetric, SimpleMetric

audit_log = logging.getLogger("cosmos.audit")
log = logging.getLogger(__name__)

# Most values `dimension_values` returns: the default and the hard maximum.
MAX_DIMENSION_VALUES = 100
# Most distinct values fetched (most frequent first) before the top ones are chosen in Python.
# Past it, `truncated` is set and ties at that far cut-off may differ between databases.
VALUES_FETCH_CEILING = 10_000
# Most rows of a reconciliation's row diff returned by the API and MCP: the hard maximum.
MAX_RECONCILE_DIFF_ROWS = 200
# Least time between two runs of the same case through the API or MCP, in seconds; the
# default of COSMOS_RECONCILE_MIN_INTERVAL.
RECONCILE_MIN_INTERVAL = 60.0
# DEC-158: the periods COSMOS_QUERY_RATE_LIMIT accepts (`60/minute`), in seconds.
QUERY_RATE_PERIODS = {"second": 1.0, "minute": 60.0, "hour": 3600.0}
QUERY_RATE_RE = re.compile(r"\s*([0-9]{1,9})\s*/\s*(second|minute|hour)\s*", re.IGNORECASE)
# Most callers whose buckets the query rate limiter keeps at once (DEC-158). Past it, buckets
# that have refilled are dropped first (they are the same as a new one), then the least
# recently used.
MAX_RATE_BUCKETS = 10_000

# DEC-109: the caveat of every answer produced under the console's View as.
VIEW_AS_CAVEAT = (
    "Produced under View as (see `view_as`): an admin ran this request with another user's "
    "claims, and the viewer's own row filters applied as well, so it shows at most what both "
    "may see. It is not an answer that user received."
)
# A case id as the audit log records it; anything else is recorded as `<invalid>`.
CASE_ID_RE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
# Values per dimension `explain_change` returns (DEC-63): the default and the hard maximum.
# The rest are summed into `other`, so the split still adds up to the change.
DEFAULT_CHANGE_VALUES = 20
MAX_CHANGE_VALUES = 100
# Most dimensions one `explain_change` splits by, and most combinations of their values
# (rows) read per period; past it the request is refused, never silently cut.
MAX_CHANGE_DIMENSIONS = 5
CHANGE_FETCH_CEILING = 10_000
# Aggregations whose values add up across the values of a dimension, so a change splits
# exactly into contributions.
ADDITIVE_AGGS = ("sum", "count")


class Period(BaseModel):
    """A range of days, both included, in the model's time zone."""

    model_config = ConfigDict(extra="forbid")

    start: dt.date = Field(description="First day of the period (ISO date), included.")
    end: dt.date = Field(description="Last day of the period (ISO date), included.")


class ChangeRequest(BaseModel):
    """The body of `POST /v1/explain-change` and the arguments of the `explain_change` tool."""

    model_config = ConfigDict(extra="forbid")

    metric: str = Field(
        description=(
            "A simple metric over a `sum` or `count` measure, or such a measure; or a ratio of "
            "two of those, or an `avg` measure whose model declares its `sum` and `count`, "
            "whose change is also split into rate and mix effects."
        )
    )
    before: Period = Field(description="The period compared against.")
    after: Period = Field(description="The period whose change is explained.")
    dimensions: list[str] = Field(
        description=(
            "Dimensions to split the change by (`model.dimension`); each gets its own split, "
            f"which adds up to the total change. At most {MAX_CHANGE_DIMENSIONS}."
        )
    )
    time_dimension: str | None = Field(
        None,
        description=(
            "The time dimension the periods apply to; default: the only time dimension of the "
            "metric's model."
        ),
    )
    filters: list[str | Filter] = Field([], description=FILTERS_DESCRIPTION)
    limit: int | None = Field(
        None,
        description=(
            f"Values returned per dimension, largest contribution first (default "
            f"{DEFAULT_CHANGE_VALUES}, at most {MAX_CHANGE_VALUES}); the rest are summed "
            "into `other`."
        ),
    )
    as_of: dt.date | None = None
    rules_as_of: dt.date | None = None


def _finite_key(key: Any) -> Any:
    if isinstance(key, float) and not math.isfinite(key):
        return json.dumps(key)  # "NaN", "Infinity", "-Infinity"
    return key


def finite(value: Any) -> Any:
    """``value`` with every NaN and infinity, at any depth, as None; nothing else changes. A
    non-finite dict key becomes the text JSON would have written for it (`"NaN"`)."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {_finite_key(k): finite(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [finite(v) for v in value]
    return value


def jsonable(value: Any) -> Any:
    """A result value as the API, MCP and `cosmos query --json` send it: decimals as floats, NaN
    and infinity as null, dates as ISO text, bytes as hex. In a list (a list-valued dimension),
    tuple or dict (a struct), only NaN and infinity change, to null (DEC-201): the other values
    are left as they are, since `result_hash` hashes a nested value as its `str()` text."""
    if isinstance(value, dict | list | tuple):
        return finite(value)
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.hex()
    return value


def _column(graph: Any, column: OutputColumn) -> dict[str, Any]:
    """A result column as the API states it: a metric column carries the metric's display
    ``format`` when it declares one (DEC-162), so other answers keep their shape."""
    out: dict[str, Any] = {"name": column.name, "kind": column.kind, "member": column.member}
    metric = graph.metrics.get(column.member) if column.kind == "metric" else None
    if metric is not None and metric.format is not None:
        out["format"] = metric.format.metadata()
    return out


def _iso_day(value: Any) -> str | None:
    """A day as an ISO date, whatever type the database returns it as (DATE, TIMESTAMP,
    Oracle's DATE with a time of day, or text)."""
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    return dt.date.fromisoformat(str(value)[:10]).isoformat()


def new_reconcile_id() -> str:
    return f"rc_{uuid.uuid4().hex[:20]}"


def _diff_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        k: [jsonable(v) for v in value] if k == "key" else jsonable(value)
        for k, value in row.items()
    }


_AGG_REFUSALS = {
    "count_distinct": (
        "a distinct count does not add up across the values of a dimension: the same item "
        "can count in several of them"
    ),
    "min": "a minimum does not add up across the values of a dimension",
    "max": "a maximum does not add up across the values of a dimension",
}

# How the change of a ratio or an average is split (DEC-84), as `decomposition.method` names it.
SHIFT_SHARE_METHOD = "midpoint_shift_share"


def _additive_measure(graph: Any, name: str) -> str | None:
    """The `sum` or `count` measure ``name`` reads: the measure itself, or a simple metric's
    measure (its filter included); None for anything else."""
    if name in graph.measure_owner:
        measure = name
    elif isinstance(graph.metrics.get(name), SimpleMetric):
        measure = graph.metrics[name].measure
    else:
        return None
    return measure if graph.measure(measure)[1].agg in ADDITIVE_AGGS else None


def _norm_expr(text: str) -> str:
    return " ".join(text.split())


def _average_parts(graph: Any, measure: str) -> tuple[str, str] | str:
    """The numerator and denominator of an `avg` measure (DEC-84): a `sum` measure of the same
    expression and a `count` measure of the same expression (``COUNT(expr)``, which skips
    nulls as AVG does), both declared on the same model; or why there are none."""
    owner, spec = graph.measure(measure)
    expr = _norm_expr(spec.expr or spec.name)
    sums = [
        m.name
        for m in owner.measures.values()
        if m.agg == "sum" and _norm_expr(m.expr or m.name) == expr
    ]
    counts = [
        m.name
        for m in owner.measures.values()
        if m.agg == "count" and m.expr and _norm_expr(m.expr) == expr
    ]
    if sums and counts:
        return sums[0], counts[0]
    missing = " and ".join(
        f"a `{agg}` measure with `expr: {expr}`"
        for agg, found in (("sum", sums), ("count", counts))
        if not found
    )
    return (
        "an average is split through the `sum` and the `count` of its expression, declared "
        f"as measures of its model; add {missing} to `{owner.name}`"
    )


def _change_shape(graph: Any, name: str) -> dict[str, Any] | str:
    """How the change of ``name`` is split into contributions that add up exactly to it, or
    why it cannot be: ``additive`` for a simple metric over a `sum` or `count` measure (or such
    a measure, DEC-63); ``ratio`` for a ratio of two of those on one model, and ``average`` for
    an `avg` measure (or a simple metric over one, without a filter) whose model declares its
    `sum` and `count`, each with its ``numerator`` and ``denominator`` (DEC-84). ``measure`` is
    the measure whose model gives the default time dimension."""
    if name in graph.measure_owner:
        measure, metric = name, None
    elif name in graph.metrics:
        metric = graph.metrics[name]
        if isinstance(metric, RatioMetric):
            return _ratio_shape(graph, metric)
        if not isinstance(metric, SimpleMetric):
            return (
                f"it is a {metric.type} metric; only simple metrics over `sum`, `count` and "
                "`avg` measures and ratios of `sum` and `count` measures are explained"
            )
        measure = metric.measure
    else:
        raise QueryError(f"metric `{name}` does not exist")
    agg = graph.measure(measure)[1].agg
    if agg in ADDITIVE_AGGS:
        return {"kind": "additive", "measure": measure}
    if agg == "avg":
        if metric is not None and metric.filter:
            return (
                "an average with a metric filter is not split yet; explain the `avg` measure "
                f"`{measure}` with the filter as a request filter"
            )
        parts = _average_parts(graph, measure)
        if isinstance(parts, str):
            return parts
        return {
            "kind": "average",
            "measure": measure,
            "numerator": parts[0],
            "denominator": parts[1],
        }
    return _AGG_REFUSALS.get(agg, f"`{agg}` is not additive")


def _ratio_shape(graph: Any, metric: RatioMetric) -> dict[str, Any] | str:
    if metric.denominator_over is not None:
        return (
            "a share of the total (`denominator_over: all`, DEC-79) is not split yet; explain "
            f"its numerator (`{metric.numerator}`)"
        )
    if metric.filter:
        return (
            "a ratio with a filter of its own is not split yet; explain its numerator "
            f"(`{metric.numerator}`) and denominator (`{metric.denominator}`)"
        )
    measures = {}
    for part in (metric.numerator, metric.denominator):
        if part not in graph.measure_owner and part not in graph.metrics:
            raise QueryError(f"metric `{part}` does not exist")
        measures[part] = _additive_measure(graph, part)
        if measures[part] is None:
            return (
                "only ratios of `sum` and `count` measures (or simple metrics over them) are "
                f"split, and `{part}` is not one"
            )
    owners = {graph.measure_owner[m] for m in measures.values()}
    if len(owners) > 1:
        return (
            "its numerator and denominator are on different models; only a ratio of measures "
            "of one model is split"
        )
    return {
        "kind": "ratio",
        "measure": measures[metric.numerator],
        "numerator": metric.numerator,
        "denominator": metric.denominator,
    }


def _exact(value: Any) -> Fraction:
    """A number as an exact fraction (a float's exact binary value)."""
    if isinstance(value, float) and not math.isfinite(value):
        raise QueryError("the metric returned a value that is not a finite number")
    return Fraction(value)


def _row_filter_gap(
    results: dict[str, dict[str, Any]],
    whole: dict[str, dict[str, Any]],
    totals: dict[str, Fraction],
    covered: dict[str, Fraction],
    integral: bool,
) -> dict[str, Any] | None:
    """The part of the periods' totals that the split's rows do not cover because a row filter
    restricts the grouped queries and not the ungrouped ones (DEC-119, after DEC-83): with a
    split by `customers.region`, a `customers` row filter applies to the grouped queries,
    which join `customers`, and not to the totals, which do not. ``covered`` is, per period,
    the exact value the split's values add up to.

    Returns ``{"before", "after", "change", "row_filters"}`` (exact, each total minus what
    the split covers; ``row_filters`` the ``model.name`` of the caller's own row filters that
    the grouped queries apply and the totals do not), or None when no such filter applies or
    the split covers the totals (exactly for integers, within ``CONTRIBUTION_REL_TOLERANCE``
    of the larger period value for floats), so an answer without a gap keeps its shape."""
    names: list[str] = []
    for side in ("before", "after"):
        done = {(f["model"], f["name"]) for f in whole[side]["evidence"]["policies"]["row_filters"]}
        for item in results[side]["evidence"]["policies"]["row_filters"]:
            name = f"{item['model']}.{item['name']}"
            if (item["model"], item["name"]) not in done and name not in names:
                names.append(name)
    if not names:
        return None
    before = totals["before"] - covered["before"]
    after = totals["after"] - covered["after"]
    tolerance = 0.0 if integral else CONTRIBUTION_REL_TOLERANCE
    allowed = Fraction(tolerance) * max(abs(totals["before"]), abs(totals["after"]))
    if all(abs(gap) <= allowed for gap in (before, after, after - before)):
        return None
    return {"before": before, "after": after, "change": after - before, "row_filters": names}


def _with_gap_line(breakdown: dict[str, Any], line: dict[str, Any]) -> dict[str, Any]:
    """A split with its `row_filter_gap` line (DEC-119) right after `other`."""
    out: dict[str, Any] = {}
    for key, value in breakdown.items():
        out[key] = value
        if key == "other":
            out["row_filter_gap"] = line
    return out


def _contributions(
    change: ChangeRequest,
    plan: dict[str, Any],
    results: dict[str, dict[str, Any]],
    whole: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Each dimension's split of the change, from the rows of the two grouped period queries
    (``results``), in exact arithmetic, so each split adds up to the same change to the last
    digit; and the periods' values from the two ungrouped queries (``whole``), exactly as
    `query` returns them, which the evidence checks the splits against."""
    dims = [c for c in results["before"]["columns"] if c["kind"] == "dimension"]
    metric_col = next(c["name"] for c in results["before"]["columns"] if c["kind"] == "metric")
    integral = True
    # Per period: combination of dimension values -> exact metric value.
    grids: dict[str, dict[tuple[Any, ...], Fraction]] = {}
    for side, result in results.items():
        grid: dict[tuple[Any, ...], Fraction] = {}
        for row in result["rows"]:
            raw = row[metric_col]
            # No value: a sum whose metric filter kept no row is NULL, a count 0. Not present.
            if raw is None or (plan["agg"] == "count" and raw == 0):
                continue
            integral = integral and isinstance(raw, int)
            key = tuple(row[d["name"]] for d in dims)
            grid[key] = grid.get(key, Fraction(0)) + _exact(raw)
        grids[side] = grid
    values: dict[str, Any] = {}
    for side, result in whole.items():
        rows = result["rows"]
        values[side] = rows[0][metric_col] if rows else None
        integral = integral and (values[side] is None or isinstance(values[side], int))

    def out(value: Fraction) -> int | float:
        return int(value) if integral and value.denominator == 1 else float(value)

    exact_total = {side: _exact(v) if v is not None else Fraction(0) for side, v in values.items()}
    total_change = exact_total["after"] - exact_total["before"]

    def share(part: Fraction, of: Fraction) -> float | None:
        return float(part / of) if of else None

    limit = plan["limit"]
    breakdowns = []
    for i, dim in enumerate(dims):
        split: dict[str, dict[Any, Fraction]] = {"before": {}, "after": {}}
        for side, grid in grids.items():
            for key, value in grid.items():
                split[side][key[i]] = split[side].get(key[i], Fraction(0)) + value
        items = []
        for value in set(split["before"]) | set(split["after"]):
            before = split["before"].get(value, Fraction(0))
            after = split["after"].get(value, Fraction(0))
            items.append((value, before, after, after - before))
        # Largest absolute contribution first; ties by value (nulls last), the same everywhere.
        items.sort(key=lambda t: (-abs(t[3]), t[0] is None, str(t[0])))
        kept, rest = items[:limit], items[limit:]
        other = None
        if rest:
            before = sum((t[1] for t in rest), Fraction(0))
            after = sum((t[2] for t in rest), Fraction(0))
            other = {
                "values": len(rest),
                "before": out(before),
                "after": out(after),
                "change": out(after - before),
                "share_of_change": share(after - before, total_change),
            }
        breakdowns.append(
            {
                "dimension": dim["member"],
                "values": [
                    {
                        "value": jsonable(value),
                        "before": out(before),
                        "after": out(after),
                        "change": out(delta),
                        "share_of_change": share(delta, total_change),
                        "present_in": [
                            side for side in ("before", "after") if value in split[side]
                        ],
                    }
                    for value, before, after, delta in kept
                ],
                "other": other,
                "value_count": len(items),
                # Exact sums, for the evidence check; not returned.
                "_changes": [t[3] for t in items],
            }
        )
    gap = _row_filter_gap(
        results,
        whole,
        exact_total,
        {side: sum(grid.values(), Fraction(0)) for side, grid in grids.items()},
        integral,
    )
    if gap is not None:
        line = {
            "before": out(gap["before"]),
            "after": out(gap["after"]),
            "change": out(gap["change"]),
            "share_of_change": share(gap["change"], total_change),
        }
        breakdowns = [_with_gap_line(b, line) for b in breakdowns]
    evidence = change_evidence(
        {side: r["evidence"] for side, r in results.items()},
        {side: r["evidence"] for side, r in whole.items()},
        totals=exact_total,
        splits={b["dimension"]: b.pop("_changes") for b in breakdowns},
        integral=integral,
        row_filter_gap=gap,
    )
    return {
        "metric": change.metric,
        "time_dimension": plan["time_dimension"],
        "before": {
            "start": change.before.start.isoformat(),
            "end": change.before.end.isoformat(),
            "value": values["before"],
        },
        "after": {
            "start": change.after.start.isoformat(),
            "end": change.after.end.isoformat(),
            "value": values["after"],
        },
        "change": out(total_change),
        "relative_change": share(total_change, exact_total["before"]),
        "limit": limit,
        "breakdowns": breakdowns,
        "evidence": evidence,
    }


def _effects(n0: Fraction, d0: Fraction, n1: Fraction, d1: Fraction, totals: tuple) -> dict:
    """The rate and mix effects of one value of a ratio or an average (DEC-84), exact.

    With ``D`` a period's whole denominator, a value's part of the metric is ``n / D``, its
    share ``s = d / D`` and its rate ``r = n / d``, so ``n / D = s * r`` and the parts add up to
    the metric. The midpoint (symmetric) shift-share splits the change of its part,
    ``s1*r1 - s0*r0``, into ``rate = (s0 + s1) / 2 * (r1 - r0)`` and
    ``mix = (r0 + r1) / 2 * (s1 - s0)``, which add up to it exactly. A value present in one
    period only has no rate in the other: its whole change is mix (it entered or left the
    mix). A value with a numerator but no denominator in a period has no rate there either:
    its whole change is rate, since no share of the denominator moved it."""
    big0, big1 = totals
    c0, c1 = n0 / big0, n1 / big1
    s0, s1 = d0 / big0, d1 / big1
    r0 = n0 / d0 if d0 else None
    r1 = n1 / d1 if d1 else None
    change = c1 - c0
    if r0 is not None and r1 is not None:
        rate = (s0 + s1) / 2 * (r1 - r0)
        mix = (r0 + r1) / 2 * (s1 - s0)
    elif (r0 is not None or n0 == 0) and (r1 is not None or n1 == 0):
        rate, mix = Fraction(0), change
    else:
        rate, mix = change, Fraction(0)
    return {"c0": c0, "c1": c1, "change": change, "rate": rate, "mix": mix, "s": (s0, s1)}


def _shift_share(
    change: ChangeRequest,
    plan: dict[str, Any],
    results: dict[str, dict[str, Any]],
    whole: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Each dimension's split of the change of a ratio or an average (DEC-84), from the
    numerator and the denominator of every value in the two grouped period queries
    (``results``), in exact arithmetic: per value, its contribution (the change of its part of
    the metric) and its rate and mix effects (`_effects`), which add up to the contribution;
    and the periods' values from the two ungrouped queries (``whole``), exactly as `query`
    returns them, which the evidence checks the splits against."""
    shape = plan["shape"]
    num, den = shape["numerator"], shape["denominator"]
    dims = [c for c in results["before"]["columns"] if c["kind"] == "dimension"]
    # Per period: combination of dimension values -> exact (numerator, denominator).
    grids: dict[str, dict[tuple[Any, ...], tuple[Fraction, Fraction]]] = {}
    for side, result in results.items():
        grid: dict[tuple[Any, ...], tuple[Fraction, Fraction]] = {}
        for row in result["rows"]:
            # No value: a sum no row reached is NULL, a count 0. Both none: not present.
            n = _exact(row[num]) if row[num] is not None else Fraction(0)
            d = _exact(row[den]) if row[den] is not None else Fraction(0)
            if n == 0 and d == 0:
                continue
            key = tuple(row[c["name"]] for c in dims)
            n_old, d_old = grid.get(key, (Fraction(0), Fraction(0)))
            grid[key] = (n_old + n, d_old + d)
        grids[side] = grid
    values: dict[str, Any] = {}
    for side, result in whole.items():
        rows = result["rows"]
        values[side] = rows[0][change.metric] if rows else None
        if values[side] is None:
            raise QueryError(
                f"`{change.metric}` has no value in the `{side}` period (no rows, or a "
                "denominator of 0), so its change cannot be split"
            )
    denominators = tuple(
        sum((d for _n, d in grids[side].values()), Fraction(0)) for side in ("before", "after")
    )
    for side, total in zip(("before", "after"), denominators, strict=True):
        if total == 0:
            raise QueryError(
                f"the split of `{change.metric}` has a denominator of 0 in the `{side}` "
                "period, so its change cannot be split"
            )
    exact_total = {side: _exact(v) for side, v in values.items()}
    total_change = exact_total["after"] - exact_total["before"]

    def share(part: Fraction, of: Fraction) -> float | None:
        return float(part / of) if of else None

    def rate(n: Fraction, d: Fraction) -> float | None:
        return float(n / d) if d else None

    limit = plan["limit"]
    breakdowns = []
    for i, dim in enumerate(dims):
        split: dict[str, dict[Any, tuple[Fraction, Fraction]]] = {"before": {}, "after": {}}
        for side, grid in grids.items():
            for key, (n, d) in grid.items():
                n_old, d_old = split[side].get(key[i], (Fraction(0), Fraction(0)))
                split[side][key[i]] = (n_old + n, d_old + d)
        items = []
        for value in set(split["before"]) | set(split["after"]):
            n0, d0 = split["before"].get(value, (Fraction(0), Fraction(0)))
            n1, d1 = split["after"].get(value, (Fraction(0), Fraction(0)))
            items.append((value, (n0, d0, n1, d1), _effects(n0, d0, n1, d1, denominators)))
        # Largest absolute contribution first; ties by value (nulls last), the same everywhere.
        items.sort(key=lambda t: (-abs(t[2]["change"]), t[0] is None, str(t[0])))
        kept, rest = items[:limit], items[limit:]

        def entry(parts: tuple, eff: dict) -> dict[str, Any]:
            n0, d0, n1, d1 = parts
            return {
                "before": float(eff["c0"]),
                "after": float(eff["c1"]),
                "change": float(eff["change"]),
                "share_of_change": share(eff["change"], total_change),
                "effects": {
                    "rate": float(eff["rate"]),
                    "mix": float(eff["mix"]),
                    "rate_before": rate(n0, d0),
                    "rate_after": rate(n1, d1),
                    "share_before": float(eff["s"][0]),
                    "share_after": float(eff["s"][1]),
                },
            }

        other = None
        if rest:
            parts = tuple(sum((t[1][k] for t in rest), Fraction(0)) for k in range(4))
            sums = {
                k: sum((t[2][k] for t in rest), Fraction(0))
                for k in ("c0", "c1", "change", "rate", "mix")
            }
            sums["s"] = (parts[1] / denominators[0], parts[3] / denominators[1])
            other = {"values": len(rest), **entry(parts, sums)}
        breakdowns.append(
            {
                "dimension": dim["member"],
                "values": [
                    {
                        "value": jsonable(value),
                        **entry(parts, eff),
                        "present_in": [
                            side for side in ("before", "after") if value in split[side]
                        ],
                    }
                    for value, parts, eff in kept
                ],
                "other": other,
                "value_count": len(items),
                # Each dimension's rate and mix effects over all its values; they add up to
                # the change and differ between dimensions.
                "effects": {
                    "rate": float(sum((t[2]["rate"] for t in items), Fraction(0))),
                    "mix": float(sum((t[2]["mix"] for t in items), Fraction(0))),
                },
                # Exact sums, for the evidence check; not returned.
                "_changes": [t[2]["change"] for t in items],
            }
        )
    # What the split's values add up to per period: its numerator over its denominator.
    covered = {
        side: sum((n for n, _d in grids[side].values()), Fraction(0)) / total
        for side, total in zip(("before", "after"), denominators, strict=True)
    }
    gap = _row_filter_gap(results, whole, exact_total, covered, False)
    if gap is not None:
        # Not split into rate and mix: the rows behind it are not in the grouped queries.
        line = {
            "before": float(gap["before"]),
            "after": float(gap["after"]),
            "change": float(gap["change"]),
            "share_of_change": share(gap["change"], total_change),
        }
        breakdowns = [_with_gap_line(b, line) for b in breakdowns]
    evidence = change_evidence(
        {side: r["evidence"] for side, r in results.items()},
        {side: r["evidence"] for side, r in whole.items()},
        totals=exact_total,
        splits={b["dimension"]: b.pop("_changes") for b in breakdowns},
        integral=False,
        shift_share=True,
        row_filter_gap=gap,
    )
    return {
        "metric": change.metric,
        "time_dimension": plan["time_dimension"],
        "decomposition": {
            "kind": shape["kind"],
            "method": SHIFT_SHARE_METHOD,
            "numerator": num,
            "denominator": den,
        },
        "before": {
            "start": change.before.start.isoformat(),
            "end": change.before.end.isoformat(),
            "value": values["before"],
        },
        "after": {
            "start": change.after.start.isoformat(),
            "end": change.after.end.isoformat(),
            "value": values["after"],
        },
        "change": float(total_change),
        "relative_change": share(total_change, exact_total["before"]),
        "limit": limit,
        "breakdowns": breakdowns,
        "evidence": evidence,
    }


class _LockedConnector:
    """A connector whose every statement holds the service's lock, and only that statement:
    connections cannot be shared across threads, but a reconciliation runs many statements,
    and queries must be able to run between them."""

    def __init__(self, connector: Any, lock: threading.Lock) -> None:
        self._connector = connector
        self._lock = lock

    def execute(self, *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            return self._connector.execute(*args, **kwargs)

    # An explicit allowlist, not a pass-through: anything else on the connector (a cursor,
    # the raw connection, another way to run SQL) would bypass the lock, so it is refused.
    @property
    def dialect(self) -> str:
        return self._connector.dialect

    @property
    def config(self) -> Any:
        return self._connector.config

    def __getattr__(self, name: str) -> Any:
        raise AttributeError(f"`{name}` is not available on a reconciliation's connector")


class QueryRateLimiter:
    """A token bucket per caller (DEC-158): each holds at most ``count`` tokens and refills at
    ``count`` per ``period`` seconds, so a caller may run ``count`` queries at once, then one
    every ``period / count`` seconds. Thread-safe; kept in memory, per process.

    Callers are keyed by ``rate_key``: a hash of the subject, so a key's size does not depend
    on what a credential carries. At most ``max_buckets`` buckets are kept; a bucket untouched
    for a whole ``period`` is full, the same as no bucket, so those go first, then the least
    recently used (which resets that caller's bucket)."""

    def __init__(
        self,
        count: int,
        period: float,
        *,
        max_buckets: int = MAX_RATE_BUCKETS,
        clock: Any = time.monotonic,
    ) -> None:
        if count < 1 or period <= 0:
            raise ValueError("a rate limit needs at least one query per period")
        self.count = count
        self.period = period
        self.max_buckets = max_buckets
        self._clock = clock
        self._rate = count / period
        self._lock = threading.Lock()
        # key -> (tokens, last update), least recently used first.
        self._buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()

    @classmethod
    def parse(cls, raw: str | None, **kwargs: Any) -> QueryRateLimiter | None:
        """``None`` (no limit) for an empty value; ``60/minute``, ``5/second`` or ``1000/hour``
        otherwise. Anything else is a ModelError that names the expected format."""
        if raw is None or not raw.strip():
            return None
        match = QUERY_RATE_RE.fullmatch(raw)
        if match is None or int(match.group(1)) < 1:
            raise ModelError(
                "COSMOS_QUERY_RATE_LIMIT must be a number of queries per second, minute or "
                "hour, such as `60/minute`"
            )
        return cls(int(match.group(1)), QUERY_RATE_PERIODS[match.group(2).lower()], **kwargs)

    def describe(self) -> str:
        unit = next(k for k, v in QUERY_RATE_PERIODS.items() if v == self.period)
        return f"{self.count}/{unit}"

    @staticmethod
    def rate_key(principal: Principal) -> str:
        """The caller a bucket belongs to: the subject (an API key's or an OIDC token's),
        hashed, on every channel, so REST and MCP share one bucket. The anonymous caller, and a
        token without a subject, share the `anonymous` bucket."""
        if principal.local_anonymous or not principal.subject:
            return "anonymous"
        return "subject:" + hashlib.sha256(principal.subject.encode("utf-8")).hexdigest()

    def take(self, key: str) -> float:
        """Takes a token from ``key``'s bucket: 0.0 when it had one, otherwise the seconds
        until it will have one (nothing is taken)."""
        with self._lock:
            now = self._clock()
            bucket = self._buckets.pop(key, None)
            if bucket is None:
                self._make_room(now)
                tokens = float(self.count)
            else:
                tokens = min(float(self.count), bucket[0] + (now - bucket[1]) * self._rate)
            if tokens >= 1.0:
                self._buckets[key] = (tokens - 1.0, now)
                return 0.0
            self._buckets[key] = (tokens, now)
            return (1.0 - tokens) / self._rate

    def _make_room(self, now: float) -> None:
        # Least recently used first: a bucket untouched for a whole period has refilled, the
        # same as no bucket, so dropping it changes nothing.
        while self._buckets:
            key, (_, last) = next(iter(self._buckets.items()))
            if now - last < self.period:
                break
            del self._buckets[key]
        # Still full: drop the least recently used bucket, which resets that caller.
        while len(self._buckets) >= self.max_buckets:
            self._buckets.popitem(last=False)

    def __len__(self) -> int:
        return len(self._buckets)


class SemanticService:
    def __init__(
        self,
        engine: Engine,
        *,
        audit_path: str | Path | None = None,
        admins: set[str] | None = None,
        cases_path: str | Path | None = None,
        runs_path: str | Path | None = None,
        reconcile_min_interval: float | None = None,
        query_rate_limit: str | None = None,
    ) -> None:
        self.engine = engine
        self.catalog = Catalog(engine.graph)
        self.evidence = EvidenceBuilder(engine.graph)
        # Signs each `query` envelope when COSMOS_EVIDENCE_SIGNING_KEY is set (DEC-101); an
        # unusable key is a ModelError here, at startup, that does not show it.
        self.signer = EvidenceSigner.from_env()
        # Rule tests and check runs (COSMOS_RUNS_LOG).
        self.health = Health(engine.graph, runs_path=runs_path)
        # Declared reconciliation cases (COSMOS_CHECK_CASES, DEC-45).
        cases = cases_path or os.environ.get("COSMOS_CHECK_CASES")
        self.cases_path = Path(cases) if cases else None
        path = audit_path or os.environ.get("COSMOS_AUDIT_LOG")
        self.audit_path = Path(path) if path else None
        if admins is None:
            raw = os.environ.get("COSMOS_CONSOLE_ADMINS", "")
            admins = {s.strip() for s in raw.split(",") if s.strip()}
        self.admins = admins
        # Connections cannot be shared across threads; one query at a time per process.
        self._lock = threading.Lock()
        # One reconciliation at a time (DEC-45), apart from `_lock`, so that a reconciliation
        # never blocks queries for longer than one of its statements. It also guards the
        # runs log and the time each case last ran.
        self._reconcile_lock = threading.Lock()
        self._last_reconciled: dict[str, float] = {}
        # The latest report of each case run through the API or MCP, row diff included (at
        # most MAX_RECONCILE_DIFF_ROWS rows), for the console's detail panel (DEC-65). Kept in
        # memory only: the runs log, which every authenticated user reads, holds a summary.
        self.reconcile_reports: dict[str, dict[str, Any]] = {}
        if reconcile_min_interval is None:
            raw = os.environ.get("COSMOS_RECONCILE_MIN_INTERVAL")
            try:
                reconcile_min_interval = float(raw) if raw else RECONCILE_MIN_INTERVAL
            except ValueError:
                raise ModelError(
                    "COSMOS_RECONCILE_MIN_INTERVAL must be a number of seconds"
                ) from None
            if math.isnan(reconcile_min_interval):
                raise ModelError("COSMOS_RECONCILE_MIN_INTERVAL must be a number of seconds")
        self.reconcile_min_interval = max(reconcile_min_interval, 0.0)
        # Queries per caller (COSMOS_QUERY_RATE_LIMIT, DEC-158); None: no limit, the default.
        # An invalid value is a ModelError here, at startup.
        if query_rate_limit is None:
            query_rate_limit = os.environ.get("COSMOS_QUERY_RATE_LIMIT")
        self.query_limiter = QueryRateLimiter.parse(query_rate_limit)

    def admit_query(
        self,
        principal: Principal,
        request: QueryRequest | dict[str, Any],
        *,
        event: str = "query",
        view_as: dict[str, Any] | None = None,
    ) -> None:
        """Takes one query from ``principal``'s rate limit (DEC-158). Over the limit, records
        the refusal in the audit log and raises a RateLimitError carrying ``retry_after``.
        Does nothing when no limit is set."""
        limiter = self.query_limiter
        if limiter is None:
            return
        wait = limiter.take(QueryRateLimiter.rate_key(principal))
        if not wait:
            return
        # Rounded up, ignoring float noise (20.000000001 seconds is 20).
        retry_after = max(1, math.ceil(wait - 1e-6))
        exc = RateLimitError(
            f"the query rate limit ({limiter.describe()}) is reached for this caller; "
            f"try again in {retry_after} seconds",
            retry_after=retry_after,
        )
        self._audit(
            {"request": request, "principal": principal, "view_as": view_as}, error=exc, event=event
        )
        raise exc

    def compile(
        self,
        request: QueryRequest,
        principal: Principal,
        *,
        view_as: dict[str, Any] | None = None,
    ) -> CompiledQuery:
        try:
            compiled = self.engine.compile(request, principal)
        except CosmosError as exc:
            self._audit({"request": request, "principal": principal, "view_as": view_as}, error=exc)
            raise
        return compiled

    def query(
        self,
        request: QueryRequest,
        principal: Principal,
        *,
        max_rows: int | None = None,
        query_id: str | None = None,
        view_as: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Runs ``request`` as ``principal``. ``view_as`` (DEC-109, set only by the console's
        View as, ``cosmos_semantic.view_as``) marks the evidence and the audit record as
        produced under View as, inside the signature when evidence is signed. Counts against
        the caller's query rate limit (``admit_query``)."""
        self.admit_query(principal, request, view_as=view_as)
        return self._run_query(
            request, principal, max_rows=max_rows, query_id=query_id, view_as=view_as
        )

    def _run_query(
        self,
        request: QueryRequest,
        principal: Principal,
        *,
        max_rows: int | None = None,
        query_id: str | None = None,
        view_as: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """``query`` without the rate limit: for the queries of one `explain_change`, which
        counts once."""
        started = time.perf_counter()
        compiled = self.compile(request, principal, view_as=view_as)
        # Pin the reference date in the request, so the audit record replays the same "today".
        request = request.model_copy(update={"as_of": compiled.as_of})
        source = self._source(compiled)
        try:
            with self._lock:
                table = self.engine.connector(compiled.data_source).execute(
                    compiled.sql, max_rows=request.limit
                )
                freshness = self._freshness(compiled, principal)
        except CosmosError as exc:
            self._audit(
                {
                    "request": request,
                    "principal": principal,
                    "compiled": compiled,
                    "view_as": view_as,
                },
                error=exc,
            )
            raise
        evidence = self.evidence.build(
            request=request,
            compiled=compiled,
            principal=principal,
            data_source=source,
            table=table,
            query_id=query_id or new_query_id(),
            freshness=freshness,
            check_freshness=self._check_freshness(compiled, principal),
        )
        if view_as is not None:
            evidence["view_as"] = view_as
            evidence["caveats"].append(VIEW_AS_CAVEAT)
        rows = [{k: jsonable(v) for k, v in row.items()} for row in table.to_pylist()]
        truncated = max_rows is not None and len(rows) > max_rows
        self._audit(
            {"request": request, "principal": principal, "compiled": compiled, "view_as": view_as},
            evidence=evidence,
            ms=time.perf_counter() - started,
        )
        if self.signer is not None:
            evidence = self.signer.sign(evidence)
        return {
            "columns": [_column(self.engine.graph, c) for c in compiled.columns],
            "rows": rows[:max_rows] if truncated else rows,
            "row_count": len(rows),
            "truncated": truncated,
            "evidence": evidence,
        }

    def _check_freshness(
        self, compiled: CompiledQuery, principal: Principal
    ) -> dict[str, Any] | None:
        """The freshness the latest ``cosmos check`` recorded for the models the answer reads
        (DEC-178): ``data_freshness`` (DEC-129) restricted to them, so the same judgment,
        reason codes and withholding under row filters that need a user attribute. Reads the
        check runs log only; no data source is queried. None, and the envelope keeps its
        shape, when no model the answer reads declares ``freshness``. Metadata never fails an
        executed query (it would leave no audit record): an unexpected error leaves the block
        out and logs only the error type."""
        from cosmos_semantic.console import Console

        def declares(name: str) -> bool:
            model = self.engine.graph.models.get(name)
            dim = model.spec.freshness_dimension() if model is not None else None
            return dim is not None and dim.freshness is not None

        if not any(declares(name) for name in compiled.models):
            return None  # nothing to judge: skip reading the runs log
        try:
            out = Console(self).data_freshness(principal, only=compiled.models)
        except Exception as exc:  # noqa: BLE001 - metadata must not fail the answer
            log.warning("check freshness unavailable for evidence: %s", type(exc).__name__)
            return None
        return out if out["models"] else None

    def _freshness(self, compiled: CompiledQuery, principal: Principal) -> list[dict[str, Any]]:
        """The latest day with rows of each model the answer reads that declares `freshness`
        (DEC-64): one query per such model, the `dimension_values` time range of its time
        dimension, so in the model's local days and under the model's own row filters for
        ``principal`` (and those of models its own filters need), not under row filters that
        reach the model only through joins from other models: a caller restricted by a
        `customers` filter sees the latest order day across all customers, as
        `dimension_values` already shows. It runs at the answer's ``as_of`` and
        ``rules_as_of`` and reads no day after ``as_of``, so a past answer is judged against
        the data it could have read. The request's filters do not apply: a filter on the
        time dimension would make every answer about a past period look stale. Empty, and no
        query runs, when no model read declares it. A failed freshness query, or a latest day
        that cannot be read, does not fail the answer; its entry carries the error."""
        out: list[dict[str, Any]] = []
        graph = self.engine.graph
        for name in compiled.models:
            dim = graph.models[name].spec.freshness_dimension()
            if dim is None or dim.freshness is None:
                continue
            member = f"{name}.{dim.name}"
            entry: dict[str, Any] = {
                "model": name,
                "time_dimension": member,
                "max_age": dim.freshness.max_age,
                "max_age_days": dim.freshness.max_age_days(),
            }
            try:
                ranged = self.engine.compile_time_range(
                    member,
                    principal,
                    as_of=compiled.as_of,
                    rules_as_of=compiled.rules_as_of,
                )
                table = self.engine.connector(ranged.data_source).execute(ranged.sql)
                row = table.to_pylist()[0] if table.num_rows else {}
                through = _iso_day(row.get("max_day"))
            except CosmosError as exc:
                out.append(entry | {"data_through": None, "error": f"{type(exc).__name__}: {exc}"})
                continue
            except ValueError:
                # A value the database returned that is not a day: the answer still stands.
                out.append(entry | {"data_through": None, "error": "the latest day is not a date"})
                continue
            entry["data_through"] = through
            entry["sql"] = {"text": ranged.sql, "hash": sql_hash(ranged.sql)}
            # DEC-91: the row filters this answer applies that its freshness query does not,
            # because they reach the model only through a join.
            reached = {(f["model"], f["name"]) for f in ranged.trace.row_filters}
            missed = [
                {k: f[k] for k in ("model", "name", "user_fields")}
                for f in merge_row_filters(compiled.trace.row_filters)
                if (f["model"], f["name"]) not in reached
            ]
            if missed:
                entry["row_filters_not_applied"] = missed
            out.append(entry)
        return out

    def dimension_values(
        self,
        dimension: str,
        principal: Principal,
        *,
        limit: int | None = None,
        filters: list[str | Filter] | None = None,
    ) -> dict[str, Any]:
        """Distinct values of a categorical or boolean dimension with their counts: the rows
        of the dimension's own model (after the caller's row filters and the request's
        ``filters``, expression strings or structured filters, DEC-50) carrying each value.
        At most ``MAX_DIMENSION_VALUES``; audited like a query (event `dimension_values`).
        A time dimension gets its date range instead (``time_range``); ``limit`` does not
        apply to it."""
        started = time.perf_counter()
        filters = list(filters or [])
        request: dict[str, Any] = {"dimensions": [dimension], "limit": limit}
        if filters:
            request["filters"] = [
                f if isinstance(f, str) else f.model_dump(mode="json", exclude_defaults=True)
                for f in filters
            ]
        context: dict[str, Any] = {"request": request, "principal": principal, "filters": filters}
        self.admit_query(principal, request, event="dimension_values")
        try:
            graph = self.engine.graph
            ref = graph.resolve_dimension(dimension)
            is_time = graph.dimension(ref).type == "time"
        except CosmosError as exc:
            self._audit(context, error=exc, event="dimension_values")
            raise
        if is_time:
            del request["limit"]
            return self._time_range(dimension, context, started)
        try:
            if limit is not None and limit < 1:
                raise QueryError("limit must be at least 1")
            limit = request["limit"] = min(limit or MAX_DIMENSION_VALUES, MAX_DIMENSION_VALUES)
            # One row more than the ceiling tells whether even the fetched list was cut.
            fetch = VALUES_FETCH_CEILING + 1
            compiled = self.engine.compile_values(
                dimension, principal, limit=fetch, filters=filters
            )
            context["compiled"] = compiled
            with self._lock:
                connector = self.engine.connector(compiled.data_source)
                table = connector.execute(compiled.sql, max_rows=fetch)
        except CosmosError as exc:
            self._audit(context, error=exc, event="dimension_values")
            raise
        column = compiled.columns[0].name
        pairs = [(row[column], int(row["value_count"])) for row in table.to_pylist()]
        # The top values are chosen here, not by each database's collation, so ties at the
        # cut-off keep the same values everywhere: count desc, nulls last, then the value.
        beyond_ceiling = len(pairs) > VALUES_FETCH_CEILING
        pairs = sorted(
            pairs[:VALUES_FETCH_CEILING],
            key=lambda p: (-p[1], p[0] is None, "" if p[0] is None else p[0]),
        )
        kept = pairs[:limit]
        returned = pa.table({"value": [v for v, _ in kept], "count": [n for _, n in kept]})
        evidence = self._values_evidence(
            compiled, {"count_of": f"rows of `{ref.model}`"}, returned, filters
        )
        self._audit(
            context, evidence=evidence, ms=time.perf_counter() - started, event="dimension_values"
        )
        return {
            "dimension": compiled.columns[0].member,
            "values": [{"value": jsonable(v), "count": n} for v, n in kept],
            "truncated": len(pairs) > limit or beyond_ceiling,
            "limit": limit,
            "evidence": evidence,
        }

    # -- explain_change (DEC-63) -------------------------------------------------

    def explain_change(self, change: ChangeRequest, principal: Principal) -> dict[str, Any]:
        """Why a number changed: the metric in two periods, split by the values of each
        requested dimension and ranked by contribution (the absolute change), largest first.

        The numbers are four ordinary queries (`query`), with the same filters, the caller's
        row filters and their own evidence and audit records: per period, the metric grouped
        by all the dimensions, from which each dimension's split is summed, and the metric
        alone, which gives the period's value exactly as `query` returns it. ``as_of`` is
        resolved once and pinned in all four. Simple metrics over `sum` and `count` measures
        (and such measures) are explained, so the contributions of each dimension add up to the
        total change. A ratio of two of those, or an `avg` measure (DEC-84), is explained from
        its numerator and denominator, read per value in the grouped queries: each value's
        contribution is the change of its part of the metric, split into a rate and a mix
        effect (`_shift_share`). Any other metric is refused with the reason. The evidence
        checks that sum against the independent totals (``contributions_sum_to_total``); a
        mismatch marks the check failed and adds a caveat. When the caller's row filters
        restrict the grouped queries and not the totals (a `customers` row filter with a split
        by `customers.region`: only the grouped queries join `customers`), each split gets a
        `row_filter_gap` line, each total minus the sum of the split's values, so the split and
        that line add up to the totals, and a caveat says why (DEC-119). A value present in one period only
        counts as zero in the other; a group whose metric is NULL, or a count of 0 (no row a
        metric's filter keeps), is not present."""
        started = time.perf_counter()
        context: dict[str, Any] = {
            "request": change.model_dump(mode="json", exclude_defaults=True),
            "principal": principal,
        }
        # One request counts once against the rate limit, although it runs four queries.
        self.admit_query(principal, context["request"], event="explain_change")
        try:
            plan = self._plan_change(change)
        except CosmosError as exc:
            self._audit(context, error=exc, event="explain_change")
            raise
        periods = {"before": change.before, "after": change.after}
        shape = plan["shape"]
        # A ratio or an average is read per value with its numerator and denominator (DEC-84),
        # from the same grouped query; its period values are still the metric alone.
        parts = [shape[k] for k in ("numerator", "denominator") if k in shape]
        grid_metrics = list(dict.fromkeys([change.metric, *parts]))

        def request(period: Period, grid: bool, as_of: dt.date | None) -> QueryRequest:
            return QueryRequest(
                metrics=grid_metrics if grid else [change.metric],
                dimensions=plan["dimensions"] if grid else [],
                filters=[
                    *change.filters,
                    Filter(dimension=plan["day"], op=">=", value=period.start.isoformat()),
                    Filter(dimension=plan["day"], op="<=", value=period.end.isoformat()),
                ],
                # One row more than the ceiling tells whether the grid was cut.
                limit=CHANGE_FETCH_CEILING + 1 if grid else None,
                as_of=as_of,
                rules_as_of=change.rules_as_of,
            )

        # Every failure from here on is recorded once as an `explain_change` error, besides the
        # `query` record `compile` or `query` writes for an error of its own.
        try:
            # "Today" is resolved once, so the four queries read the same reference date.
            as_of = change.as_of
            if as_of is None:
                as_of = self.compile(request(change.before, True, None), principal).as_of
            grids = {side: request(p, True, as_of) for side, p in periods.items()}
            totals = {side: request(p, False, as_of) for side, p in periods.items()}
            # Compiled first: a split that counts a row in several values is refused before
            # any query runs, since its contributions would not add up to the change.
            for grid in grids.values():
                fanned = self.compile(grid, principal).trace.one_to_many
                if fanned:
                    raise QueryError(
                        f"`{fanned[0]['via']}` relates each `{fanned[0]['base']}` row to "
                        "several values, so the contributions would not add up to the change; "
                        "split by a dimension each row has one value of"
                    )
            results = {side: self._run_query(grid, principal) for side, grid in grids.items()}
            if any(r["row_count"] > CHANGE_FETCH_CEILING for r in results.values()):
                raise QueryError(
                    f"the dimensions have more than {CHANGE_FETCH_CEILING} combinations of "
                    "values in a period; use fewer dimensions or narrow the filters"
                )
            whole = {side: self._run_query(total, principal) for side, total in totals.items()}
            if shape["kind"] == "additive":
                answer = _contributions(change, plan, results, whole)
            else:
                answer = _shift_share(change, plan, results, whole)
        except CosmosError as exc:
            self._audit(context, error=exc, event="explain_change")
            raise
        # One record of the answer, pointing at the four `query` records it is made of.
        self._audit(
            context,
            evidence=answer["evidence"],
            ms=time.perf_counter() - started,
            event="explain_change",
        )
        return answer

    def _plan_change(self, change: ChangeRequest) -> dict[str, Any]:
        """Checks an `explain_change` request against the model: the metric can be split, the
        periods are ranges, the dimensions exist and are not time dimensions. Returns the
        measure's aggregation, the time dimension (by day) and the dimensions."""
        g = self.engine.graph
        name = change.metric
        shape = _change_shape(g, name)
        if isinstance(shape, str):
            raise QueryError(f"`{name}` cannot be split into contributions: {shape}")
        owner, spec = g.measure(shape["measure"])
        for side, period in (("before", change.before), ("after", change.after)):
            if period.start > period.end:
                raise QueryError(f"`{side}` starts after it ends")
        if change.limit is not None and change.limit < 1:
            raise QueryError("limit must be at least 1")
        if not change.dimensions:
            raise QueryError("name at least one dimension to split the change by")
        if len(change.dimensions) > MAX_CHANGE_DIMENSIONS:
            raise QueryError(f"split by at most {MAX_CHANGE_DIMENSIONS} dimensions")
        if change.time_dimension is None:
            times = [d.name for d in owner.dimensions.values() if d.type == "time"]
            if len(times) != 1:
                options = ", ".join(f"`{owner.name}.{t}`" for t in times) or "none"
                raise QueryError(
                    f"`{owner.name}` has {len(times)} time dimensions ({options}); "
                    "name the `time_dimension` the periods apply to"
                )
            time_ref = g.resolve_dimension(f"{owner.name}.{times[0]}")
        else:
            time_ref = g.resolve_dimension(change.time_dimension)
            if g.dimension(time_ref).type != "time":
                raise QueryError(f"`{change.time_dimension}` is not a time dimension")
            if time_ref.grain:
                raise QueryError("name the time dimension without a grain; periods are days")
        seen: set[tuple[str, str]] = set()
        for dimension in change.dimensions:
            ref = g.resolve_dimension(dimension)
            if g.dimension(ref).type == "time":
                raise QueryError(
                    f"`{dimension}` is a time dimension: the two periods never share its "
                    "values; split by a categorical or boolean dimension"
                )
            if (ref.model, ref.name) in seen:
                raise QueryError(f"`{dimension}` is named twice")
            seen.add((ref.model, ref.name))
        return {
            "agg": spec.agg,
            "shape": shape,
            "time_dimension": f"{time_ref.model}.{time_ref.name}",
            "day": f"{time_ref.model}.{time_ref.name}__day",
            "dimensions": list(change.dimensions),
            "limit": min(change.limit or DEFAULT_CHANGE_VALUES, MAX_CHANGE_VALUES),
        }

    def _time_range(
        self, dimension: str, context: dict[str, Any], started: float
    ) -> dict[str, Any]:
        """The first and last day with rows of the dimension's model, and the number of
        distinct days, after the caller's row filters (DEC-24). Days are local days of the
        model (its business time zone); ISO dates; with no rows, null, null and 0."""
        principal: Principal = context["principal"]
        try:
            compiled = self.engine.compile_time_range(
                dimension, principal, filters=context["filters"]
            )
            context["compiled"] = compiled
            with self._lock:
                connector = self.engine.connector(compiled.data_source)
                table = connector.execute(compiled.sql)
        except CosmosError as exc:
            self._audit(context, error=exc, event="dimension_values")
            raise
        row = table.to_pylist()[0] if table.num_rows else {}
        first, last = _iso_day(row.get("min_day")), _iso_day(row.get("max_day"))
        days = int(row.get("distinct_days") or 0)
        returned = pa.table(
            {"min": [first], "max": [last], "distinct_days": [days]},
            schema=pa.schema(
                [("min", pa.string()), ("max", pa.string()), ("distinct_days", pa.int64())]
            ),
        )
        model = compiled.columns[0].member.split(".")[0]
        zone = self.engine.graph.project.timezone or "UTC"
        evidence = self._values_evidence(
            compiled,
            {"count_of": f"days with rows of `{model}`", "timezone": zone},
            returned,
            context["filters"],
        )
        self._audit(
            context, evidence=evidence, ms=time.perf_counter() - started, event="dimension_values"
        )
        return {
            "dimension": compiled.columns[0].member,
            "type": "time",
            "min": first,
            "max": last,
            "distinct_days": days,
            "evidence": evidence,
        }

    def _values_evidence(
        self,
        compiled: CompiledQuery,
        extra: dict[str, Any],
        returned: pa.Table,
        filters: list[str | Filter],
    ) -> dict[str, Any]:
        """The evidence of a `dimension_values` call: what ran, on what, under which filters."""
        versions = compiled.trace.rule_versions
        return {
            "query_id": new_query_id(),
            "as_of": compiled.as_of.isoformat() if compiled.as_of else None,
            "data_source": {"name": self._source(compiled), "dialect": compiled.dialect},
            "model_hash": self.evidence.model_hash,
            **extra,
            "filters": [describe_filter(f) for f in filters],
            "row_filters": merge_row_filters(compiled.trace.row_filters),
            "rules": [
                {
                    "name": r,
                    "effective_from": versions[r].isoformat() if versions.get(r) else None,
                }
                for r in sorted(compiled.trace.rules)
            ],
            "sql": {"text": compiled.sql, "hash": sql_hash(compiled.sql)},
            "result": {"row_count": returned.num_rows, "hash": result_hash(returned)},
        }

    # -- reconcile (DEC-45) ------------------------------------------------------

    def _cases(self) -> list[Any]:
        return self._load_cases()[0]

    def _load_cases(self) -> tuple[list[Any], str | None]:
        """The declared cases and the sha256 of the file they were read from (``cases_hash``),
        from the same bytes."""
        from cosmos_semantic.reconcile import cases_from_bytes

        if self.cases_path is None:
            return [], None
        try:
            return cases_from_bytes(self.cases_path.read_bytes())
        except (OSError, ValueError, KeyError, TypeError) as exc:
            # The type only: a parse error may quote the file.
            log.warning("cannot read the reconciliation cases: %s", type(exc).__name__)
            raise QueryError("the declared reconciliation cases cannot be read") from None

    def reconcile_cases(self) -> dict[str, Any]:
        """The reconciliation cases the operator declared: id and title only."""
        return {
            "available": self.cases_path is not None,
            "cases": [{"id": c.id, "title": c.title} for c in self._cases()],
        }

    def reconcile(
        self, case_id: str, principal: Principal, *, max_rows: int | None = None
    ) -> dict[str, Any]:
        """Runs one declared reconciliation case as the caller and records it as a partial
        check run, so health updates. Returns the outcome, the row diff (at most
        ``MAX_RECONCILE_DIFF_ROWS`` rows), the diagnosis and the evidence; audited like a
        query (event `reconcile`).

        Refused (PolicyError) when a row filter applies to the governed side, or when the
        case's SQL may read a table a row filter guards: row filters cannot be applied to
        hand-written SQL. An unknown id is a NotFoundError whose message does not repeat it.
        A case runs at most once per ``reconcile_min_interval`` seconds
        (``COSMOS_RECONCILE_MIN_INTERVAL``, 60 by default); a call sooner is a
        RateLimitError and records no run."""
        from cosmos_semantic.checks import append_run, run_checks
        from cosmos_semantic.reconcile import row_filter_conflicts

        started = time.perf_counter()
        shown = case_id if CASE_ID_RE.fullmatch(case_id) else "<invalid>"
        context: dict[str, Any] = {"request": {"case": shown}, "principal": principal}
        graph = self.engine.graph
        limit = min(max_rows or MAX_RECONCILE_DIFF_ROWS, MAX_RECONCILE_DIFF_ROWS)
        try:
            if max_rows is not None and max_rows < 1:
                raise QueryError("max_rows must be at least 1")
            cases, cases_hash = self._load_cases()
            case = next((c for c in cases if c.id == case_id), None)
            if case is None:
                raise NotFoundError(
                    "no reconciliation case with that id is declared; list the declared cases first"
                )
            request = case.request
            context["request"] = {
                "case": case.id,
                **request.model_dump(mode="json", exclude_defaults=True),
            }
            # The caller's policies: personal data, and the row filters that apply to them.
            compiled = self.engine.compile(request, principal)
            context["compiled"] = compiled
            if compiled.trace.row_filters:
                models = sorted({f["model"] for f in compiled.trace.row_filters})
                raise PolicyError(
                    f"case `{case.id}` reads `{models[0]}`, which has row filters; they cannot "
                    "be applied to the case's hand-written SQL, so it is not run through the "
                    "API or MCP (run `cosmos check` as an operator)"
                )
            with self._lock:  # creating the connection only
                connector = self.engine.connector(compiled.data_source)
            conflicts = row_filter_conflicts(case, graph, connector.dialect)
            if conflicts:
                raise PolicyError(
                    f"case `{case.id}` is not run through the API or MCP: {conflicts[0]}; "
                    "row filters cannot be applied to its hand-written SQL"
                )
            reports: dict[str, dict[str, Any]] = {}
            with self._reconcile_lock:
                now = time.monotonic()
                last = self._last_reconciled.get(case.id)
                if last is not None and now - last < self.reconcile_min_interval:
                    wait = max(1, round(self.reconcile_min_interval - (now - last)))
                    raise RateLimitError(
                        f"case `{case.id}` ran less than {self.reconcile_min_interval:g} "
                        f"seconds ago; try again in {wait} seconds",
                        retry_after=wait,
                    )
                self._last_reconciled[case.id] = now
                # This run replaces the kept report, even when it errors: without a runs log
                # nothing else would tell the console that an older report is out of date.
                self.reconcile_reports.pop(case.id, None)
                run = run_checks(
                    graph,
                    model_hash=self.evidence.model_hash,
                    connector=_LockedConnector(connector, self._lock),
                    source=self._source(compiled),
                    cases=[case],
                    principal=principal,
                    reports=reports,
                )
                # A run of one case: health keeps the other cases of the latest full run.
                run["partial"] = True
                run["channel"] = principal.channel
                run["cases_hash"] = cases_hash
                if self.health.runs_path is not None:
                    append_run(self.health.runs_path, run)
        except CosmosError as exc:
            self._audit(context, error=exc, event="reconcile")
            raise
        item = run["reconciliations"][0]
        report = reports.get(case.id)
        if report is None:  # the case errored (connector, SQL); the run recorded it
            # The error type only: a database message may quote the hand-written SQL.
            kind = (item.get("detail") or "CosmosError").split(":")[0]
            error = QueryError(f"reconciliation case `{case.id}` could not run ({kind})")
            self._audit(context, error=error, ms=time.perf_counter() - started, event="reconcile")
            raise error
        diff = report["diff"]
        returned = [_diff_row(row) for row in diff[:limit]]
        versions = compiled.trace.rule_versions
        evidence = {
            # Not a query_id: a reconciliation is not replayable (`replay` takes queries only).
            "reconcile_id": new_reconcile_id(),
            "run_id": run["run_id"],
            "at": run["at"],
            "as_of": report["cosmos"]["as_of"],
            "data_source": {"name": self._source(compiled), "dialect": compiled.dialect},
            "model_hash": self.evidence.model_hash,
            "formula": report["cosmos"]["formula"],
            # None apply: a case with row filters is refused.
            "row_filters": [],
            "rules": [
                {
                    "name": r,
                    "effective_from": versions[r].isoformat() if versions.get(r) else None,
                }
                for r in sorted(compiled.trace.rules)
            ],
            "sql": {
                "governed_hash": report["cosmos"]["sql_hash"],
                "legacy_hash": report["legacy"]["sql_hash"],
            },
            "tolerance": report["tolerance"],
            "result": {
                "row_count": len(returned),
                "hash": sql_hash(json.dumps(returned, sort_keys=True, default=str)),
            },
        }
        self._audit(context, evidence=evidence, ms=time.perf_counter() - started, event="reconcile")
        self.reconcile_reports[case.id] = {
            "run_id": run["run_id"],
            "at": run["at"],
            # What the console checks before showing it to another viewer (DEC-65).
            "cases_hash": cases_hash,
            "dialect": compiled.dialect,
            "status": report["status"],
            "rows": report["rows"],
            "totals": report["totals"],
            "tolerance": report["tolerance"],
            "causes": report["causes"],
            "diff": [_diff_row(row) for row in diff[:MAX_RECONCILE_DIFF_ROWS]],
            "diff_truncated": report["diff_truncated"] or len(diff) > MAX_RECONCILE_DIFF_ROWS,
            "tolerated": [_diff_row(row) for row in report["tolerated"]],
        }
        metric = report["metric"]
        try:
            states = self.health.states()
            health = states.get(f"metric:{metric}") or states.get(f"measure:{metric}")
        except (OSError, ValueError):
            health = None
        return {
            "case": {"id": case.id, "title": case.title},
            "outcome": item["outcome"],
            "status": report["status"],
            "expected": item.get("expected"),
            "metric": metric,
            "request": report["request"],
            "rows": report["rows"],
            "totals": report["totals"],
            "tolerance": report["tolerance"],
            "diff": returned,
            "diff_truncated": report["diff_truncated"] or len(diff) > limit,
            "tolerated": [_diff_row(row) for row in report["tolerated"]],
            "causes": report["causes"],
            "health": health,
            "recorded": self.health.runs_path is not None,
            "evidence": evidence,
        }

    def is_admin(self, principal: Principal) -> bool:
        # `--allow-anonymous` is for local development; the person at the keyboard sees all.
        if principal.local_anonymous:
            return True
        return principal.subject is not None and principal.subject in self.admins

    # -- freshness -----------------------------------------------------------------

    def data_freshness(self, principal: Principal) -> dict[str, Any]:
        """Whether the data behind answers is current (DEC-129): per model that declares
        ``freshness``, the judgment the console's Fresh badge makes from the latest ``cosmos
        check`` (DEC-116). Reads the check runs log only; no data source is queried."""
        from cosmos_semantic.console import Console

        return Console(self).data_freshness(principal)

    # -- explain -----------------------------------------------------------------

    def explain(self, name: str) -> dict[str, Any]:
        """The catalog's explanation plus `health` (state and reasons, as the console shows
        them) for the members that have one: metrics, measures, rules and processes, and the
        member that defines a concept. Health holds no audit data; it is the same for everyone."""
        detail = self.catalog.explain(name)
        try:
            states = self.health.states()
        except (OSError, ValueError) as exc:  # unreadable runs log; JSON errors are ValueErrors
            # The type only: the message of a parse error may quote the file.
            log.warning("cannot read the check runs log: %s", type(exc).__name__)
            states = self.health.unreadable_states()

        def attach(item: dict[str, Any]) -> None:
            health = states.get(f"{item.get('kind')}:{item.get('name')}")
            if health is not None:
                item["health"] = health
            if isinstance(item.get("defined_by"), dict):
                attach(item["defined_by"])

        attach(detail)
        return detail

    # -- impact ------------------------------------------------------------------

    def impact(self, target: str, *, requester: Principal) -> dict[str, Any]:
        """What a change to `target` (`kind:name`, as `cosmos impact` takes it) affects,
        grouped by owner, source systems and processes. Read-only.

        Consumers (who queried the affected members, from the audit log) are personal data:
        they are returned only to admins, under `consumers`. For everyone else the key is
        absent, and `consumers_visible` is false."""
        from cosmos_semantic.impact import analyze

        admin = self.is_admin(requester)
        audit = self.audit_path if admin else None
        report = analyze(self.engine.graph, [target], audit_path=audit)
        if not admin:
            report.pop("consumers", None)
        report["consumers_visible"] = admin
        return report

    # -- replay ------------------------------------------------------------------

    def find_audit(self, query_id: str) -> dict[str, Any]:
        if self.audit_path is None or not self.audit_path.exists():
            raise QueryError("no audit log is configured (COSMOS_AUDIT_LOG)")
        with self.audit_path.open(encoding="utf-8") as fh:
            for line in fh:
                record = json.loads(line)
                # Only query records replay; `dimension_values` records are not queries.
                if record.get("query_id") == query_id and record.get("event") == "query":
                    return record
        raise QueryError(f"query `{query_id}` is not in the audit log")

    def replay(self, query_id: str, *, requester: Principal | None = None) -> dict[str, Any]:
        """Re-runs an audited query with its original request, user context and as_of, and
        tells whether the model, the generated SQL or the result changed."""
        record = self.find_audit(query_id)
        if record.get("outcome") != "ok":
            raise QueryError(f"query `{query_id}` did not succeed; there is nothing to replay")
        original = record["principal"]
        if requester is not None and requester.subject != original.get("subject"):
            raise PolicyError("only the user who ran a query can replay it")
        if record.get("view_as"):
            # An answer produced under View as (DEC-109) ran with another user's claims
            # narrowed by the viewer's own; replaying it as a plain query could widen it.
            raise PolicyError(f"query `{query_id}` was produced under View as; it does not replay")
        if requester is not None:
            # A replay runs SQL: it counts against the caller's query rate limit (DEC-158).
            # The CLI (no requester) is not limited.
            self.admit_query(requester, record["request"], event="replay")
        request = QueryRequest.model_validate(record["request"])
        principal = Principal(
            user=original.get("user_context") or {},
            channel=original.get("channel", "cli"),
            subject=original.get("subject"),
        )
        compiled = self.engine.compile(request, principal)
        with self._lock:
            table = self.engine.connector(compiled.data_source).execute(
                compiled.sql, max_rows=request.limit
            )
        now = {
            "model_hash": self.evidence.model_hash,
            "sql_hash": sql_hash(compiled.sql),
            "result_hash": result_hash(table),
            "row_count": table.num_rows,
        }
        then = {k: record[k] for k in ("model_hash", "sql_hash", "result_hash", "row_count")}
        same = {k: now[k] == then[k] for k in now}
        if all(same.values()):
            verdict = "identical"
            explanation = "Same model, same SQL and same result."
        elif not same["model_hash"]:
            verdict = "model_changed"
            explanation = "The semantic model changed since the original query."
        elif not same["sql_hash"]:
            verdict = "engine_changed"
            explanation = "Same model, but the engine generated different SQL."
        else:
            verdict = "data_changed"
            explanation = "Same model and SQL; the source data changed."
        return {
            "query_id": query_id,
            "verdict": verdict,
            "explanation": explanation,
            "as_of": record["request"].get("as_of"),
            "original": then,
            "replayed": now,
            "matches": same,
        }

    # -- auditing ----------------------------------------------------------------

    def _source(self, compiled: CompiledQuery | None) -> str | None:
        if compiled is None:
            return None
        try:
            return self.engine._source_name(compiled.data_source)
        except CosmosError:
            return compiled.data_source

    def _audit(
        self,
        context: dict[str, Any],
        *,
        evidence: dict[str, Any] | None = None,
        ms: float | None = None,
        error: Exception | None = None,
        event: str = "query",
    ) -> None:
        """Every query is recorded: who asked, what, the generated SQL, the data source and
        the hashes needed to replay it."""
        request: QueryRequest | dict[str, Any] = context["request"]
        principal: Principal = context["principal"]
        compiled: CompiledQuery | None = context.get("compiled")
        record = {
            "event": event,
            "query_id": evidence.get("query_id") if evidence else None,
            "at": dt.datetime.now(dt.UTC).isoformat(),
            "principal": {
                "subject": principal.subject,
                "channel": principal.channel,
                "user_context": principal.user,
            },
            "request": request
            if isinstance(request, dict)
            else request.model_dump(mode="json", exclude_defaults=True),
            "data_source": self._source(compiled),
            "model_hash": self.evidence.model_hash,
            "sql": compiled.sql if compiled else None,
            "sql_hash": sql_hash(compiled.sql) if compiled else None,
            "result_hash": evidence["result"]["hash"]
            if evidence and "result" in evidence
            else None,
            "row_count": evidence["result"]["row_count"]
            if evidence and "result" in evidence
            else None,
            "rules": [r["name"] for r in evidence["rules"]] if evidence else [],
            "duration_ms": round(ms * 1000, 1) if ms is not None else None,
            "outcome": "error" if error else "ok",
            "error": f"{type(error).__name__}: {error}" if error else None,
        }
        if context.get("view_as"):
            record["view_as"] = context["view_as"]
        if evidence and evidence.get("reconcile_id"):
            record["reconcile_id"] = evidence["reconcile_id"]
        if evidence and evidence.get("query_ids"):
            # An `explain_change` answer (DEC-63): the `query` records of its four queries.
            record["query_ids"] = evidence["query_ids"]
            record["data_source"] = evidence["data_source"]["name"]
        line = json.dumps(record, ensure_ascii=False, default=str)
        audit_log.info(line)
        if self.audit_path is not None:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            with self.audit_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
