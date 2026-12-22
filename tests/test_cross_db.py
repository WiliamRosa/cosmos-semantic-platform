"""Same request, same number on every data source.

Generates random requests (fixed seed) combining metrics, dimensions, grains, business rules
and users, and requires DuckDB, Postgres and SQL Server to return exactly the same result.
Rolling-window metrics, valid only at day grain, get draws of their own so every run has them,
also with a filter on their time dimension (DEC-34); so do rolling windows over a distinct count,
recomputed from the facts of each window (DEC-49), grain-to-date metrics with a filter
on their time dimension (DEC-48), and metrics that read an input at an earlier period, valid
only at the grains it fits, requests that return periods with no facts (DEC-72) and shares of
the total (DEC-79).
Conditions on metric values get draws of their own, on plain metrics (DEC-29) and on running
totals, rolling windows and offsets, with and without a date filter (DEC-58, DEC-68).
Also checks that a refused request is refused on every data source.
"""

from __future__ import annotations

import datetime as dt
import decimal
import math
import random

import pytest

from cosmos_semantic.compiler import TIME_GRAINS, is_share, metrics_under, to_date_grain_problem
from cosmos_semantic.errors import CosmosError
from cosmos_semantic.planner import Planner, Principal, QueryRequest
from cosmos_semantic.spec import (
    RECOMPUTED_WINDOW_AGGS,
    CumulativeMetric,
    DerivedMetric,
    offset_grain_problem,
)

REGIONS = ["Midwest", "Northeast", "South", "West", "Mountain"]
FILTERS = [
    "{orders.status} = 'completed'",
    "{orders.has_discount}",
    "NOT {orders.has_discount}",
    "{rule.active_customer}",
    "{orders.order_size_band} IN ('Large', 'Medium')",
    "{products.category} IS NULL OR {products.category} LIKE 'C%'",
    "{payments.installments} >= 3",
    "{customers.segment} IS NOT NULL",
]
SOURCES = [
    "duckdb_connector",
    "postgres_connector",
    "sqlserver_connector",
    "databricks_connector",
    "snowflake_connector",
    "mysql_connector",
    "mariadb_connector",
    "oracle_connector",
    "bigquery_connector",
    "trino_connector",
]


@pytest.fixture(scope="module")
def connectors(request):
    found = {}
    for name in SOURCES:
        try:
            found[name.split("_")[0]] = request.getfixturevalue(name)
        except pytest.skip.Exception:
            continue
    if len(found) < 2:
        pytest.skip("needs at least two data sources (set COSMOS_PG_URI or COSMOS_MSSQL_URI)")
    return found


def _norm(value):
    if isinstance(value, decimal.Decimal):
        value = float(value)
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, float):
        return None if math.isnan(value) else value
    if isinstance(value, dt.datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, dt.date):
        return dt.datetime.combine(value, dt.time())
    return value


def _rows(table, columns):
    rows = [tuple(_norm(r[c]) for c in columns) for r in table.to_pylist()]
    return sorted(rows, key=lambda t: tuple((v is None, str(v)) for v in t))


def _equal(a, b) -> bool:
    if len(a) != len(b):
        return False
    for x, y in zip(a, b, strict=True):
        for u, v in zip(x, y, strict=True):
            if isinstance(u, int | float) and isinstance(v, int | float):
                if not math.isclose(u, v, rel_tol=1e-9, abs_tol=1e-6):
                    return False
            elif u != v:
                return False
    return True


def _requests(graph, count: int, seed: int):
    rng = random.Random(seed)
    # Windows in months (DEC-59) have their own generator, so this sequence draws as before.
    metrics = sorted(
        name
        for name in set(graph.metrics) | set(graph.measure_owner)
        if not (
            isinstance(graph.metrics.get(name), CumulativeMetric)
            and graph.metrics[name].window_months()
        )
        # Shares of the total (DEC-79) have their own generator, so this sequence draws as
        # before.
        and not is_share(graph.metrics.get(name))
    )
    dims = sorted(
        f"{m}.{d}"
        for m, node in graph.models.items()
        for d, spec in node.dimensions.items()
        if not spec.sensitivity
    )
    produced, attempts = [], 0
    while len(produced) < count and attempts < count * 50:
        attempts += 1
        chosen_dims = rng.sample(dims, rng.randint(0, 2))
        chosen_dims = [
            f"{d}__{rng.choice(TIME_GRAINS[1:])}"
            if graph.dimension(graph.resolve_dimension(d)).type == "time"
            else d
            for d in chosen_dims
        ]
        request = QueryRequest(
            metrics=rng.sample(metrics, rng.randint(1, 3)),
            dimensions=chosen_dims,
            filters=rng.sample(FILTERS, rng.choice([0, 0, 1, 2])),
        )
        principal = Principal(
            user={"region": rng.choice(REGIONS)}, channel=rng.choice(["api", "mcp"])
        )
        try:
            Planner(graph, "duckdb").plan(request, principal)
        except CosmosError:
            continue
        produced.append((request, principal))
    return produced


# Every dialect a connector can have: a drawn request must plan on all of them.
DIALECTS = [
    "duckdb",
    "postgres",
    "tsql",
    "databricks",
    "snowflake",
    "mysql",
    "oracle",
    "bigquery",
    "trino",
]


def _rolling_requests(graph, count: int, seed: int):
    """Requests with a rolling-window metric and a time dimension at day grain (the only grain
    a window in days accepts), with up to one other dimension, one other metric and one filter.
    Its own generator, so these draws do not change the random sequence of `_requests` (the
    model's members still decide what that sequence picks)."""
    rng = random.Random(seed)
    rolling = sorted(
        name
        for name, metric in graph.metrics.items()
        if isinstance(metric, CumulativeMetric) and metric.window_days()
    )
    others = sorted(
        name
        for name in set(graph.metrics) | set(graph.measure_owner)
        if not isinstance(graph.metrics.get(name), CumulativeMetric)
        and not is_share(graph.metrics.get(name))
    )
    days, plain = [], []
    for m, node in graph.models.items():
        for d, spec in node.dimensions.items():
            if not spec.sensitivity:
                (days if spec.type == "time" else plain).append(f"{m}.{d}")
    days = sorted(f"{d}__day" for d in days)
    plain = sorted(plain)
    produced, attempts = [], 0
    while len(produced) < count and attempts < count * 50:
        attempts += 1
        request = QueryRequest(
            metrics=[rng.choice(rolling), *rng.sample(others, rng.randint(0, 1))],
            dimensions=[*rng.sample(plain, rng.randint(0, 1)), rng.choice(days)],
            filters=rng.sample(FILTERS, rng.choice([0, 1])),
        )
        principal = Principal(
            user={"region": rng.choice(REGIONS)}, channel=rng.choice(["api", "mcp"])
        )
        try:
            for dialect in DIALECTS:
                Planner(graph, dialect).plan(request, principal)
        except CosmosError:
            continue
        produced.append((request, principal))
    return produced


# Filters on a rolling window's time dimension (DEC-34), written for the drawn dimension `{t}`:
# shapes the planner splits (ranges, BETWEEN, IN, a coarser grain, OR) and one it cannot (NOT).
DATE_FILTERS = [
    "{{{t}}} >= CURRENT_DATE - INTERVAL '60' DAY",
    "{{{t}}} BETWEEN CURRENT_DATE - INTERVAL '120' DAY AND CURRENT_DATE - INTERVAL '90' DAY",
    "{{{t}__day}} IN (CURRENT_DATE - INTERVAL '10' DAY, CURRENT_DATE - INTERVAL '33' DAY)",
    "{{{t}__month}} >= CURRENT_DATE - INTERVAL '75' DAY",
    "{{{t}}} < CURRENT_DATE - INTERVAL '300' DAY OR {{{t}__day}} >= CURRENT_DATE - INTERVAL '20' DAY",
    "NOT ({{{t}}} < CURRENT_DATE - INTERVAL '30' DAY)",
]


def _rolling_date_filter_requests(graph, count: int, seed: int):
    """Rolling-window requests with a filter on the window's time dimension and up to one
    other filter (DEC-34). Its own generator, as for rolling windows."""
    rng = random.Random(seed)
    rolling = sorted(
        name
        for name, metric in graph.metrics.items()
        if isinstance(metric, CumulativeMetric) and metric.window_days()
    )
    days = sorted(
        f"{m}.{d}"
        for m, node in graph.models.items()
        for d, spec in node.dimensions.items()
        if spec.type == "time" and not spec.sensitivity
    )
    produced, attempts = [], 0
    while len(produced) < count and attempts < count * 50:
        attempts += 1
        time = rng.choice(days)
        request = QueryRequest(
            metrics=[rng.choice(rolling)],
            dimensions=[f"{time}__day"],
            filters=[
                rng.choice(DATE_FILTERS).format(t=time),
                *rng.sample(FILTERS, rng.choice([0, 1])),
            ],
        )
        principal = Principal(
            user={"region": rng.choice(REGIONS)}, channel=rng.choice(["api", "mcp"])
        )
        try:
            for dialect in DIALECTS:
                Planner(graph, dialect).plan(request, principal)
        except CosmosError:
            continue
        produced.append((request, principal))
    return produced


# Filters on the time dimension of a window in months (DEC-59), written for `{t}`: ranges that
# cut a month at both ends, a coarser grain, an IN list of days, and a shape not split (NOT).
MONTH_DATE_FILTERS = [
    "{{{t}}} >= CURRENT_DATE - INTERVAL '200' DAY",
    "{{{t}}} >= CURRENT_DATE - INTERVAL '250' DAY AND {{{t}}} < CURRENT_DATE - INTERVAL '40' DAY",
    "{{{t}__month}} BETWEEN CURRENT_DATE - INTERVAL '300' DAY AND CURRENT_DATE - INTERVAL '60' DAY",
    "{{{t}__quarter}} >= CURRENT_DATE - INTERVAL '270' DAY",
    "{{{t}__day}} IN (CURRENT_DATE - INTERVAL '15' DAY, CURRENT_DATE - INTERVAL '130' DAY)",
    "NOT ({{{t}}} < CURRENT_DATE - INTERVAL '180' DAY)",
]


def _month_window_requests(graph, count: int, seed: int):
    """Requests with a rolling window in months (DEC-59) and a time dimension at month grain
    (the only grain such a window accepts), with up to one other dimension and one filter, and
    about half with a filter on the window's time dimension, so the lookback CTE runs too. Its
    own generator, as for rolling windows."""
    rng = random.Random(seed)
    months = sorted(
        name
        for name, metric in graph.metrics.items()
        if isinstance(metric, CumulativeMetric) and metric.window_months()
    )
    times, plain = [], []
    for m, node in graph.models.items():
        for d, spec in node.dimensions.items():
            if not spec.sensitivity:
                (times if spec.type == "time" else plain).append(f"{m}.{d}")
    times, plain = sorted(times), sorted(plain)
    produced, attempts = [], 0
    while len(produced) < count and attempts < count * 50:
        attempts += 1
        time = rng.choice(times)
        filters = rng.sample(FILTERS, rng.choice([0, 1]))
        if rng.random() < 0.5:
            filters = [rng.choice(MONTH_DATE_FILTERS).format(t=time), *filters]
        request = QueryRequest(
            metrics=[rng.choice(months)],
            dimensions=[*rng.sample(plain, rng.randint(0, 1)), f"{time}__month"],
            filters=filters,
        )
        principal = Principal(
            user={"region": rng.choice(REGIONS)}, channel=rng.choice(["api", "mcp"])
        )
        try:
            for dialect in DIALECTS:
                Planner(graph, dialect).plan(request, principal)
        except CosmosError:
            continue
        produced.append((request, principal))
    return produced


def _distinct_windows(graph) -> list[str]:
    """The rolling windows recomputed from the facts of each window: those over a distinct
    count (DEC-49)."""
    return sorted(
        name
        for name, metric in graph.metrics.items()
        if isinstance(metric, CumulativeMetric)
        and metric.window_days()
        and graph.models[graph.measure_owner[metric.measure]].measures[metric.measure].agg
        in RECOMPUTED_WINDOW_AGGS
    )


def _distinct_window_requests(graph, count: int, seed: int):
    """Requests with a rolling window over a distinct count (DEC-49) and a time dimension at
    day grain, the only grain a window in days accepts: beside up to one other rolling window
    (a sum or a minimum combined from daily values) and one metric without a window, by up to
    one other dimension, with a filter on the window's time dimension or none (DEC-34) and up
    to one other filter. A window is never part of another metric (the planner refuses it), so
    the other metric is a plain one. Its own generator, as for rolling windows."""
    rng = random.Random(seed)
    distinct = _distinct_windows(graph)
    rolling = sorted(
        name
        for name, metric in graph.metrics.items()
        if isinstance(metric, CumulativeMetric) and metric.window_days() and name not in distinct
    )
    others = sorted(
        name
        for name in set(graph.metrics) | set(graph.measure_owner)
        if not isinstance(graph.metrics.get(name), CumulativeMetric)
        and not _offset_grains(graph, name)
        and not is_share(graph.metrics.get(name))
    )
    times, plain = [], []
    for m, node in graph.models.items():
        for d, spec in node.dimensions.items():
            if not spec.sensitivity:
                (times if spec.type == "time" else plain).append(f"{m}.{d}")
    times, plain = sorted(times), sorted(plain)
    produced, attempts = [], 0
    while len(produced) < count and attempts < count * 50:
        attempts += 1
        time = rng.choice(times)
        dated = [rng.choice(DATE_FILTERS).format(t=time)] if rng.random() < 0.5 else []
        request = QueryRequest(
            metrics=[
                rng.choice(distinct),
                *rng.sample(rolling, rng.randint(0, 1)),
                *rng.sample(others, rng.randint(0, 1)),
            ],
            dimensions=[*rng.sample(plain, rng.randint(0, 1)), f"{time}__day"],
            filters=[*dated, *rng.sample(FILTERS, rng.choice([0, 1]))],
        )
        principal = Principal(
            user={"region": rng.choice(REGIONS)}, channel=rng.choice(["api", "mcp"])
        )
        try:
            for dialect in DIALECTS:
                Planner(graph, dialect).plan(request, principal)
        except CosmosError:
            continue
        produced.append((request, principal))
    return produced


def _to_date_filter_requests(graph, count: int, seed: int):
    """Grain-to-date requests with a filter on the time dimension and up to one other filter
    (DEC-48), at the grains each period accepts. Its own generator, as for rolling windows."""
    rng = random.Random(seed)
    to_date = sorted(
        name
        for name, metric in graph.metrics.items()
        if isinstance(metric, CumulativeMetric) and metric.grain_to_date
    )
    times = sorted(
        f"{m}.{d}"
        for m, node in graph.models.items()
        for d, spec in node.dimensions.items()
        if spec.type == "time" and not spec.sensitivity
    )
    produced, attempts = [], 0
    while len(produced) < count and attempts < count * 50:
        attempts += 1
        name, time = rng.choice(to_date), rng.choice(times)
        period = graph.metrics[name].grain_to_date
        grain = rng.choice([g for g in ("day", "month") if not to_date_grain_problem(period, g)])
        request = QueryRequest(
            metrics=[name],
            dimensions=[f"{time}__{grain}"],
            filters=[
                rng.choice(DATE_FILTERS).format(t=time),
                *rng.sample(FILTERS, rng.choice([0, 1])),
            ],
        )
        principal = Principal(
            user={"region": rng.choice(REGIONS)}, channel=rng.choice(["api", "mcp"])
        )
        try:
            for dialect in DIALECTS:
                Planner(graph, dialect).plan(request, principal)
        except CosmosError:
            continue
        produced.append((request, principal))
    return produced


def _offset_grains(graph, name: str) -> list[str]:
    """The grains every offset under ``name`` fits (empty when it reads no offset)."""
    offsets = [
        i.offset
        for under in metrics_under(graph, name)
        if isinstance(graph.metrics[under], DerivedMetric)
        for i in graph.metrics[under].inputs
    ]
    if not offsets:
        return []
    return [g for g in TIME_GRAINS if not any(offset_grain_problem(o, g) for o in offsets)]


def _offset_requests(graph, count: int, seed: int):
    """Requests with a metric that reads an input at an earlier period (DEC-18) and one time
    dimension at a grain its offset fits, with up to one other dimension, one other metric and
    one filter. Its own generator, as for rolling windows."""
    rng = random.Random(seed)
    shifted = sorted(n for n in graph.metrics if _offset_grains(graph, n))
    others = sorted(
        name
        for name in set(graph.metrics) | set(graph.measure_owner)
        if not isinstance(graph.metrics.get(name), CumulativeMetric)
        and not _offset_grains(graph, name)
        and not is_share(graph.metrics.get(name))
    )
    times, plain = [], []
    for m, node in graph.models.items():
        for d, spec in node.dimensions.items():
            if not spec.sensitivity:
                (times if spec.type == "time" else plain).append(f"{m}.{d}")
    times, plain = sorted(times), sorted(plain)
    produced, attempts = [], 0
    while len(produced) < count and attempts < count * 50:
        attempts += 1
        metric = rng.choice(shifted)
        time = f"{rng.choice(times)}__{rng.choice(_offset_grains(graph, metric))}"
        request = QueryRequest(
            metrics=[metric, *rng.sample(others, rng.randint(0, 1))],
            dimensions=[*rng.sample(plain, rng.randint(0, 1)), time],
            filters=rng.sample(FILTERS, rng.choice([0, 1])),
        )
        principal = Principal(
            user={"region": rng.choice(REGIONS)}, channel=rng.choice(["api", "mcp"])
        )
        try:
            for dialect in DIALECTS:
                Planner(graph, dialect).plan(request, principal)
        except CosmosError:
            continue
        produced.append((request, principal))
    return produced


def _offset_date_filter_requests(graph, count: int, seed: int):
    """Offset requests with a filter on the request's time dimension and up to one other
    filter (DEC-54), at the grains each offset fits, with up to one other dimension. Its own
    generator, as for rolling windows."""
    rng = random.Random(seed)
    shifted = sorted(n for n in graph.metrics if _offset_grains(graph, n))
    times, plain = [], []
    for m, node in graph.models.items():
        for d, spec in node.dimensions.items():
            if not spec.sensitivity:
                (times if spec.type == "time" else plain).append(f"{m}.{d}")
    times, plain = sorted(times), sorted(plain)
    produced, attempts = [], 0
    while len(produced) < count and attempts < count * 50:
        attempts += 1
        metric, time = rng.choice(shifted), rng.choice(times)
        request = QueryRequest(
            metrics=[metric],
            dimensions=[
                *rng.sample(plain, rng.randint(0, 1)),
                f"{time}__{rng.choice(_offset_grains(graph, metric))}",
            ],
            filters=[
                rng.choice(DATE_FILTERS).format(t=time),
                *rng.sample(FILTERS, rng.choice([0, 1])),
            ],
        )
        principal = Principal(
            user={"region": rng.choice(REGIONS)}, channel=rng.choice(["api", "mcp"])
        )
        try:
            for dialect in DIALECTS:
                Planner(graph, dialect).plan(request, principal)
        except CosmosError:
            continue
        produced.append((request, principal))
    return produced


METRIC_CONDITIONS = ["> 0", ">= 1000", "< 50000", "<= 2500.5", "IS NOT NULL", "IS NULL"]
# Conditions on windows and offsets (DEC-68): thresholds sized for growth ratios (negative
# growth too), counts and sums over windows, and the first period an offset has no input for.
WINDOW_CONDITIONS = ["> 0", "< 0", ">= 0.05", ">= 15", "< 400", ">= 3000", ">= 40000", "IS NULL"]


def _metric_filter_requests(graph, count: int, seed: int, windowed: int = 0):
    """Requests with conditions on metric values (DEC-29): ``count`` requests with up to two
    metrics without running totals or offsets, up to two dimensions, a request filter or none,
    and one or two conditions on the requested metrics; then ``windowed`` requests with a
    running total, a rolling window or an offset and a condition on it (DEC-58, see
    `_windowed_metric_filter_requests`). No limit: strings sort by each database's collation,
    so a limit could keep different rows (A40 checks the limit with a numeric order). Its own
    generator, as for rolling windows; the windowed draws come after the plain ones from the
    same sequence, so the plain draws are those drawn before DEC-68."""
    rng = random.Random(seed)
    plain = sorted(
        name
        for name in set(graph.metrics) | set(graph.measure_owner)
        if not isinstance(graph.metrics.get(name), CumulativeMetric)
        and not _offset_grains(graph, name)
        and not is_share(graph.metrics.get(name))
    )
    dims = sorted(
        f"{m}.{d}"
        for m, node in graph.models.items()
        for d, spec in node.dimensions.items()
        if not spec.sensitivity
    )
    produced, attempts = [], 0
    while len(produced) < count and attempts < count * 50:
        attempts += 1
        metrics = rng.sample(plain, rng.randint(1, 2))
        chosen = [
            f"{d}__{rng.choice(TIME_GRAINS[1:])}"
            if graph.dimension(graph.resolve_dimension(d)).type == "time"
            else d
            for d in rng.sample(dims, rng.randint(1, 2))
        ]
        conditions = [
            f"{{{rng.choice(metrics)}}} {rng.choice(METRIC_CONDITIONS)}"
            for _ in range(rng.randint(1, 2))
        ]
        request = QueryRequest(
            metrics=metrics,
            dimensions=chosen,
            filters=rng.sample(FILTERS, rng.choice([0, 1])),
            metric_filters=[" AND ".join(conditions)],
        )
        principal = Principal(
            user={"region": rng.choice(REGIONS)}, channel=rng.choice(["api", "mcp"])
        )
        try:
            for dialect in DIALECTS:
                Planner(graph, dialect).plan(request, principal)
        except CosmosError:
            continue
        produced.append((request, principal))
    return produced + _windowed_metric_filter_requests(graph, windowed, rng)


def _window_kinds(graph) -> dict[str, list[tuple[str, list[str]]]]:
    """The metrics `metric_filters` accept since DEC-58, by kind, each with the grains it is
    queried at: rolling windows in days (day grain), in months (month grain), grain-to-date
    running totals (the grains their period accepts, of day and month) and offsets (the grains
    every offset fits)."""
    kinds: dict[str, list[tuple[str, list[str]]]] = {
        "rolling_days": [],
        "rolling_months": [],
        "to_date": [],
        "offset": [],
    }
    for name in sorted(graph.metrics):
        metric = graph.metrics[name]
        if isinstance(metric, CumulativeMetric) and metric.window_days():
            kinds["rolling_days"].append((name, ["day"]))
        elif isinstance(metric, CumulativeMetric) and metric.window_months():
            kinds["rolling_months"].append((name, ["month"]))
        elif isinstance(metric, CumulativeMetric) and metric.grain_to_date:
            grains = [
                g for g in ("day", "month") if not to_date_grain_problem(metric.grain_to_date, g)
            ]
            kinds["to_date"].append((name, grains))
        elif _offset_grains(graph, name):
            kinds["offset"].append((name, _offset_grains(graph, name)))
    return kinds


def _windowed_metric_filter_requests(graph, count: int, rng: random.Random):
    """Requests with a running total, a rolling window or an offset and a condition on its
    value (DEC-58, DEC-68): each kind in turn, without and with a filter on the time dimension
    (DEC-34, DEC-48, DEC-54, DEC-59), one metric of the kind at a grain it accepts, beside a
    plain metric or none, by up to one other dimension, with up to one other filter, and one or
    two conditions, the first on the windowed metric. The conditions keep output rows only,
    after the window or shift is computed, so every database must keep the same rows."""
    kinds = _window_kinds(graph)
    order = [k for k in kinds if kinds[k]]
    plain_metrics = sorted(
        name
        for name in set(graph.metrics) | set(graph.measure_owner)
        if not isinstance(graph.metrics.get(name), CumulativeMetric)
        and not _offset_grains(graph, name)
        and not is_share(graph.metrics.get(name))
    )
    times, plain = [], []
    for m, node in graph.models.items():
        for d, spec in node.dimensions.items():
            if not spec.sensitivity:
                (times if spec.type == "time" else plain).append(f"{m}.{d}")
    times, plain = sorted(times), sorted(plain)
    produced, attempts = [], 0
    while len(produced) < count and attempts < count * 50:
        # Each kind in turn, without and then with a date filter, so every run has them all.
        slot = len(produced) % (2 * len(order))
        kind, dated = order[slot // 2], slot % 2 == 1
        attempts += 1
        name, grains = rng.choice(kinds[kind])
        time = rng.choice(times)
        metrics = [name, *rng.sample(plain_metrics, rng.randint(0, 1))]
        filters = rng.sample(FILTERS, rng.choice([0, 1]))
        if dated:
            shapes = MONTH_DATE_FILTERS if kind == "rolling_months" else DATE_FILTERS
            filters = [rng.choice(shapes).format(t=time), *filters]
        conditions = [f"{{{name}}} {rng.choice(WINDOW_CONDITIONS)}"]
        conditions += [
            f"{{{rng.choice(metrics)}}} {rng.choice(METRIC_CONDITIONS)}"
            for _ in range(rng.randint(0, 1))
        ]
        request = QueryRequest(
            metrics=metrics,
            dimensions=[*rng.sample(plain, rng.randint(0, 1)), f"{time}__{rng.choice(grains)}"],
            filters=filters,
            metric_filters=[" AND ".join(conditions)],
        )
        principal = Principal(
            user={"region": rng.choice(REGIONS)}, channel=rng.choice(["api", "mcp"])
        )
        try:
            for dialect in DIALECTS:
                Planner(graph, dialect).plan(request, principal)
        except CosmosError:
            continue
        produced.append((request, principal))
    return produced


def _fill_period_requests(graph, count: int, seed: int):
    """Requests that return periods without facts (DEC-72): up to three metrics without
    running totals or offsets, one time dimension at day, week or month grain, a range of days
    before today with an exclusive or inclusive upper bound, on the column or at the grain, and
    a request filter or none. Its own generator, as for rolling windows."""
    rng = random.Random(seed)
    plain = sorted(
        name
        for name in set(graph.metrics) | set(graph.measure_owner)
        if not isinstance(graph.metrics.get(name), CumulativeMetric)
        and not _offset_grains(graph, name)
        and not is_share(graph.metrics.get(name))
    )
    times = sorted(
        f"{m}.{d}"
        for m, node in graph.models.items()
        for d, spec in node.dimensions.items()
        if spec.type == "time" and not spec.sensitivity
    )
    produced, attempts = [], 0
    while len(produced) < count and attempts < count * 50:
        attempts += 1
        time = rng.choice(times)
        grain = rng.choice(["day", "week", "month"])
        bound = rng.choice([time, f"{time}__{grain}"])
        start = rng.randint(20, 400)
        end = rng.randint(0, start - 1)
        upper = rng.choice(["<", "<="])
        request = QueryRequest(
            metrics=rng.sample(plain, rng.randint(1, 3)),
            dimensions=[f"{time}__{grain}"],
            filters=[
                f"{{{bound}}} >= CURRENT_DATE - INTERVAL '{start}' DAY",
                f"{{{bound}}} {upper} CURRENT_DATE - INTERVAL '{end}' DAY",
                *rng.sample(FILTERS, rng.choice([0, 1])),
            ],
            fill_periods=True,
        )
        principal = Principal(
            user={"region": rng.choice(REGIONS)}, channel=rng.choice(["api", "mcp"])
        )
        try:
            for dialect in DIALECTS:
                Planner(graph, dialect).plan(request, principal)
        except CosmosError:
            continue
        produced.append((request, principal))
    return produced


def _share_requests(graph, count: int, seed: int):
    """Requests with a share of the total (DEC-79): one share, with up to two metrics without
    running totals or offsets, up to two dimensions, up to two request filters and a user
    whose region the row filter keeps. Its own generator, as for rolling windows."""
    rng = random.Random(seed)
    shares = sorted(n for n, m in graph.metrics.items() if is_share(m))
    plain = sorted(
        name
        for name in set(graph.metrics) | set(graph.measure_owner)
        if not isinstance(graph.metrics.get(name), CumulativeMetric)
        and not _offset_grains(graph, name)
        and not is_share(graph.metrics.get(name))
    )
    dims = sorted(
        f"{m}.{d}"
        for m, node in graph.models.items()
        for d, spec in node.dimensions.items()
        if not spec.sensitivity
    )
    produced, attempts = [], 0
    while len(produced) < count and attempts < count * 50:
        attempts += 1
        chosen = [
            f"{d}__{rng.choice(TIME_GRAINS[1:])}"
            if graph.dimension(graph.resolve_dimension(d)).type == "time"
            else d
            for d in rng.sample(dims, rng.randint(0, 2))
        ]
        metrics = [rng.choice(shares), *rng.sample(plain, rng.randint(0, 2))]
        request = QueryRequest(
            metrics=rng.sample(metrics, len(metrics)),
            dimensions=chosen,
            filters=rng.sample(FILTERS, rng.choice([0, 1, 2])),
        )
        principal = Principal(
            user={"region": rng.choice(REGIONS)}, channel=rng.choice(["api", "mcp"])
        )
        try:
            for dialect in DIALECTS:
                Planner(graph, dialect).plan(request, principal)
        except CosmosError:
            continue
        produced.append((request, principal))
    return produced


def test_share_draws_are_deterministic_and_vary(graph):
    first = _share_requests(graph, SHARE_PER_RUN, seed=2026)
    assert len(first) == SHARE_PER_RUN
    assert first == _share_requests(graph, SHARE_PER_RUN, seed=2026)
    assert all(any(is_share(graph.metrics.get(m)) for m in r.metrics) for r, _ in first)
    # Some draws group by a dimension, some do not, and some restrict both sides by the row
    # filter (a dimension of `customers` requested).
    assert any(r.dimensions for r, _ in first) and any(not r.dimensions for r, _ in first)
    traces = [Planner(graph, "duckdb").plan(r, p).trace for r, p in first]
    assert any(any(f["applied_in"].endswith("_agg_total") for f in t.row_filters) for t in traces)


def test_fill_period_draws_are_deterministic_and_vary(graph):
    first = _fill_period_requests(graph, FILL_PERIODS_PER_RUN, seed=2026)
    assert len(first) == FILL_PERIODS_PER_RUN
    assert first == _fill_period_requests(graph, FILL_PERIODS_PER_RUN, seed=2026)
    grains = {request.dimensions[0].rsplit("__", 1)[1] for request, _ in first}
    assert grains == {"day", "week", "month"}


REQUESTS_PER_RUN = 80
FILL_PERIODS_PER_RUN = 10
SHARE_PER_RUN = 10
ROLLING_PER_RUN = 12
ROLLING_DATE_FILTER_PER_RUN = 8
DISTINCT_WINDOW_PER_RUN = 10
TO_DATE_FILTER_PER_RUN = 8
OFFSET_PER_RUN = 12
OFFSET_DATE_FILTER_PER_RUN = 8
METRIC_FILTER_PER_RUN = 8
METRIC_FILTER_WINDOWED_PER_RUN = 16
MONTH_WINDOW_PER_RUN = 10


def test_month_window_draws_are_deterministic_and_cover_the_lookback(graph):
    first = _month_window_requests(graph, MONTH_WINDOW_PER_RUN, seed=2026)
    assert len(first) == MONTH_WINDOW_PER_RUN
    assert first == _month_window_requests(graph, MONTH_WINDOW_PER_RUN, seed=2026)
    drawn = {m for request, _ in first for m in request.metrics}
    months = {
        name
        for name, metric in graph.metrics.items()
        if isinstance(metric, CumulativeMetric) and metric.window_months()
    }
    assert months and months <= drawn
    for request, _ in first:
        assert sum(d.endswith("__month") for d in request.dimensions) == 1
    lookback = [
        "_lookback_" in Planner(graph, "duckdb").plan(request, principal).sql
        for request, principal in first
    ]
    assert any(lookback) and not all(lookback)


def test_metric_filter_draws_are_deterministic(graph):
    first = _metric_filter_requests(graph, METRIC_FILTER_PER_RUN, seed=2026)
    assert len(first) == METRIC_FILTER_PER_RUN
    assert first == _metric_filter_requests(graph, METRIC_FILTER_PER_RUN, seed=2026)
    assert all(request.metric_filters for request, _ in first)
    # The windowed draws come after the plain ones and leave them as they were.
    both = _metric_filter_requests(
        graph, METRIC_FILTER_PER_RUN, seed=2026, windowed=METRIC_FILTER_WINDOWED_PER_RUN
    )
    assert both[:METRIC_FILTER_PER_RUN] == first


@pytest.mark.parametrize("seed", [1, 7, 2026, 31337])
def test_metric_filter_draws_cover_every_window_kind_with_and_without_a_date_filter(graph, seed):
    """DEC-68: running totals, rolling windows (in days and in months) and offsets are drawn
    with a condition on their value, each without and with a filter on its time dimension."""
    kinds = _window_kinds(graph)
    assert all(kinds.values()), "the example has every kind DEC-58 accepts"
    kind_of = {name: kind for kind, members in kinds.items() for name, _ in members}
    drawn = _metric_filter_requests(
        graph, METRIC_FILTER_PER_RUN, seed=seed, windowed=METRIC_FILTER_WINDOWED_PER_RUN
    )
    assert len(drawn) == METRIC_FILTER_PER_RUN + METRIC_FILTER_WINDOWED_PER_RUN
    assert drawn == _metric_filter_requests(
        graph, METRIC_FILTER_PER_RUN, seed=seed, windowed=METRIC_FILTER_WINDOWED_PER_RUN
    )
    windowed = drawn[METRIC_FILTER_PER_RUN:]
    seen = set()
    for request, principal in windowed:
        name = request.metrics[0]
        assert name in kind_of
        assert request.metric_filters[0].startswith(f"{{{name}}} ")
        time = request.dimensions[-1].rsplit("__", 1)[0]
        dated = any(f"{{{time}}}" in f or f"{{{time}__" in f for f in request.filters)
        seen.add((kind_of[name], dated))
        compiled = Planner(graph, "duckdb").plan(request, principal)
        assert compiled.trace.metric_filters
    assert seen == {(kind, dated) for kind in kinds for dated in (False, True)}


def test_offset_draws_are_deterministic_and_cover_every_offset_metric(graph):
    first = _offset_requests(graph, OFFSET_PER_RUN, seed=2026)
    assert len(first) == OFFSET_PER_RUN
    assert first == _offset_requests(graph, OFFSET_PER_RUN, seed=2026)
    drawn = {m for request, _ in first for m in request.metrics}
    assert {n for n in graph.metrics if _offset_grains(graph, n)} <= drawn


def test_rolling_draws_are_deterministic_and_cover_every_rolling_metric(graph):
    first = _rolling_requests(graph, ROLLING_PER_RUN, seed=2026)
    assert len(first) == ROLLING_PER_RUN
    assert first == _rolling_requests(graph, ROLLING_PER_RUN, seed=2026)
    drawn = {m for request, _ in first for m in request.metrics}
    rolling = {
        name
        for name, metric in graph.metrics.items()
        if isinstance(metric, CumulativeMetric) and metric.window_days()
    }
    assert rolling <= drawn
    for request, _ in first:
        assert sum(d.endswith("__day") for d in request.dimensions) == 1


def test_distinct_window_draws_are_deterministic_and_cover_every_shape(graph):
    distinct = set(_distinct_windows(graph))
    assert distinct, "the example has a rolling window over a distinct count (DEC-49)"
    first = _distinct_window_requests(graph, DISTINCT_WINDOW_PER_RUN, seed=2026)
    assert len(first) == DISTINCT_WINDOW_PER_RUN
    assert first == _distinct_window_requests(graph, DISTINCT_WINDOW_PER_RUN, seed=2026)
    assert first != _distinct_window_requests(graph, DISTINCT_WINDOW_PER_RUN, seed=2027)
    drawn = {m for request, _ in first for m in request.metrics}
    assert distinct <= drawn
    for request, _ in first:
        assert sum(d.endswith("__day") for d in request.dimensions) == 1
        assert distinct & set(request.metrics)
    # The draws read the facts of each window both with and without widening them for a
    # filter on the time dimension (DEC-34), and pair a distinct window with a window combined
    # from daily values.
    sqls = [Planner(graph, "duckdb").plan(r, p).sql for r, p in first]
    assert all("_facts" in sql for sql in sqls)
    assert any("_facts_lookback_" in sql for sql in sqls)
    assert any("_facts_lookback_" not in sql for sql in sqls)
    rolling = {
        name
        for name, metric in graph.metrics.items()
        if isinstance(metric, CumulativeMetric) and metric.window_days()
    }
    assert any(len(rolling & set(r.metrics)) == 2 for r, _ in first)


@pytest.mark.parametrize("seed", [1, 7, 2026, 31337])
def test_distinct_window_draws_plan_on_every_dialect_for_any_seed(graph, seed):
    """Whatever the seed, the generator fills its quota with requests every dialect plans."""
    drawn = _distinct_window_requests(graph, DISTINCT_WINDOW_PER_RUN, seed=seed)
    assert len(drawn) == DISTINCT_WINDOW_PER_RUN


def test_rolling_date_filter_draws_are_deterministic_and_split(graph):
    first = _rolling_date_filter_requests(graph, ROLLING_DATE_FILTER_PER_RUN, seed=2026)
    assert len(first) == ROLLING_DATE_FILTER_PER_RUN
    assert first == _rolling_date_filter_requests(graph, ROLLING_DATE_FILTER_PER_RUN, seed=2026)
    lookback = [
        "lookback" in Planner(graph, "duckdb").plan(request, principal).sql
        for request, principal in first
    ]
    assert any(lookback)


def test_to_date_filter_draws_are_deterministic_and_split(graph):
    first = _to_date_filter_requests(graph, TO_DATE_FILTER_PER_RUN, seed=2026)
    assert len(first) == TO_DATE_FILTER_PER_RUN
    assert first == _to_date_filter_requests(graph, TO_DATE_FILTER_PER_RUN, seed=2026)
    start = [
        "_start AS" in Planner(graph, "duckdb").plan(request, principal).sql
        for request, principal in first
    ]
    assert any(start)


def test_offset_date_filter_draws_are_deterministic_and_split(graph):
    first = _offset_date_filter_requests(graph, OFFSET_DATE_FILTER_PER_RUN, seed=2026)
    assert len(first) == OFFSET_DATE_FILTER_PER_RUN
    assert first == _offset_date_filter_requests(graph, OFFSET_DATE_FILTER_PER_RUN, seed=2026)
    split = [
        bool(Planner(graph, "duckdb").plan(request, principal).trace.window_filters)
        for request, principal in first
    ]
    assert any(split)


def test_random_requests_give_the_same_numbers_everywhere(graph, connectors):
    failures = []
    requests = _requests(graph, REQUESTS_PER_RUN, seed=2026)
    assert len(requests) == REQUESTS_PER_RUN
    rolling = _rolling_requests(graph, ROLLING_PER_RUN, seed=2026)
    assert len(rolling) == ROLLING_PER_RUN
    requests += rolling
    dated = _rolling_date_filter_requests(graph, ROLLING_DATE_FILTER_PER_RUN, seed=2026)
    assert len(dated) == ROLLING_DATE_FILTER_PER_RUN
    requests += dated
    distinct = _distinct_window_requests(graph, DISTINCT_WINDOW_PER_RUN, seed=2026)
    assert len(distinct) == DISTINCT_WINDOW_PER_RUN
    requests += distinct
    to_date = _to_date_filter_requests(graph, TO_DATE_FILTER_PER_RUN, seed=2026)
    assert len(to_date) == TO_DATE_FILTER_PER_RUN
    requests += to_date
    shifted = _offset_requests(graph, OFFSET_PER_RUN, seed=2026)
    assert len(shifted) == OFFSET_PER_RUN
    requests += shifted
    shifted_dated = _offset_date_filter_requests(graph, OFFSET_DATE_FILTER_PER_RUN, seed=2026)
    assert len(shifted_dated) == OFFSET_DATE_FILTER_PER_RUN
    requests += shifted_dated
    kept = _metric_filter_requests(
        graph, METRIC_FILTER_PER_RUN, seed=2026, windowed=METRIC_FILTER_WINDOWED_PER_RUN
    )
    assert len(kept) == METRIC_FILTER_PER_RUN + METRIC_FILTER_WINDOWED_PER_RUN
    requests += kept
    monthly = _month_window_requests(graph, MONTH_WINDOW_PER_RUN, seed=2026)
    assert len(monthly) == MONTH_WINDOW_PER_RUN
    requests += monthly
    filled = _fill_period_requests(graph, FILL_PERIODS_PER_RUN, seed=2026)
    assert len(filled) == FILL_PERIODS_PER_RUN
    requests += filled
    shares = _share_requests(graph, SHARE_PER_RUN, seed=2026)
    assert len(shares) == SHARE_PER_RUN
    requests += shares
    for i, (request, principal) in enumerate(requests):
        results = {}
        for name, connector in connectors.items():
            compiled = Planner(graph, connector.dialect, connector.config.schema_map).plan(
                request, principal
            )
            columns = [c.name for c in compiled.columns]
            try:
                results[name] = _rows(connector.execute(compiled.sql, max_rows=50_000), columns)
            except CosmosError as exc:
                results[name] = f"error: {exc}"
        first_name, first = next(iter(results.items()))
        for name, rows in results.items():
            if isinstance(rows, str) or isinstance(first, str) or not _equal(first, rows):
                failures.append(
                    f"#{i} {request.model_dump(exclude_defaults=True)} {principal.user}: "
                    f"{first_name}={str(first)[:200]} | {name}={str(rows)[:200]}"
                )
                break
    assert not failures, "\n".join(failures[:10])


def test_refusals_are_the_same_everywhere(graph, connectors):
    bad = [
        (QueryRequest(metrics=["paid_value"], dimensions=["products.category"]), Principal()),
        (QueryRequest(metrics=["customer_count"]), Principal()),
        (
            QueryRequest(metrics=["customer_count"], dimensions=["customers.tax_id"]),
            Principal(user={"region": "Midwest"}, channel="mcp"),
        ),
        (QueryRequest(metrics=["revenue_month_to_date"]), Principal()),
        (
            QueryRequest(metrics=["revenue_year_to_date"], dimensions=["orders.ordered_at__week"]),
            Principal(),
        ),
    ]
    for request, principal in bad:
        errors = set()
        for connector in connectors.values():
            try:
                Planner(graph, connector.dialect).plan(request, principal)
                errors.add("accepted")
            except CosmosError as exc:
                errors.add(type(exc).__name__)
        assert len(errors) == 1 and "accepted" not in errors, (request, errors)


# Requests grouped by a time dimension of a bridged model (DEC-67): draw #89 of DEC-61's run
# failed on Oracle with ORA-00979 on the bridge's column. On Oracle the planner now groups the
# aggregate by the bridge's time column truncated again (DEC-78); these requests run on every
# source whatever the random draws hold.
BRIDGED_TIME_REQUESTS = [
    (
        QueryRequest(
            metrics=["revenue_rolling_7_days", "net_revenue"],
            dimensions=["payments.paid_at__day"],
            filters=["{customers.segment} IS NOT NULL"],
        ),
        Principal(user={"region": "Northeast"}),
    ),
    *[
        (
            QueryRequest(
                metrics=["revenue", "net_revenue"],
                dimensions=[f"payments.paid_at__{grain}"],
                filters=["{customers.segment} IS NOT NULL"],
            ),
            Principal(user={"region": region}),
        )
        for grain, region in [
            ("day", "Northeast"),
            ("week", "Midwest"),
            ("month", "South"),
            ("quarter", "West"),
            ("year", "Mountain"),
        ]
    ],
    (
        QueryRequest(
            metrics=["revenue_rolling_7_days", "order_count"],
            dimensions=["payments.paid_at__day", "orders.status"],
            filters=["{payments.installments} >= 3", "{customers.segment} IS NOT NULL"],
        ),
        Principal(user={"region": "South"}),
    ),
]


def test_bridged_time_dimensions_give_the_same_numbers_everywhere(graph, connectors):
    failures = []
    for request, principal in BRIDGED_TIME_REQUESTS:
        results = {}
        for name, connector in connectors.items():
            compiled = Planner(graph, connector.dialect, connector.config.schema_map).plan(
                request, principal
            )
            columns = [c.name for c in compiled.columns]
            try:
                results[name] = _rows(connector.execute(compiled.sql, max_rows=50_000), columns)
            except CosmosError as exc:
                results[name] = f"error: {exc}"
        first_name, first = next(iter(results.items()))
        assert not isinstance(first, str) and first, (request, first)
        for name, rows in results.items():
            if isinstance(rows, str) or not _equal(first, rows):
                failures.append(
                    f"{request.model_dump(exclude_defaults=True)} {principal.user}: "
                    f"{first_name}={str(first)[:200]} | {name}={str(rows)[:200]}"
                )
    assert not failures, "\n".join(failures)
