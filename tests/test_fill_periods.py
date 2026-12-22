"""Periods with no facts (DEC-72): `fill_periods` returns every period between the bounds."""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import sqlglot
from sqlglot import exp
from typer.testing import CliRunner

from cosmos_semantic import dialects
from cosmos_semantic.cli import app
from cosmos_semantic.errors import CosmosError, QueryError
from cosmos_semantic.evidence import EvidenceBuilder, sql_hash
from cosmos_semantic.planner import (
    MAX_FILL_PERIODS,
    Filter,
    Planner,
    Principal,
    QueryRequest,
    _moment,
    _periods_between,
)
from cosmos_semantic.reference import load_cases

from .conftest import CASES, EXAMPLE

DAY = "orders.ordered_at__day"
CANCELED = "{orders.status} = 'canceled'"
LAST_27_DAYS = [
    "{orders.ordered_at} >= CURRENT_DATE - INTERVAL '27' DAY",
    "{orders.ordered_at} < CURRENT_DATE",
]
ALL_DIALECTS = (
    "duckdb",
    "postgres",
    "tsql",
    "mysql",
    "oracle",
    "snowflake",
    "databricks",
    "bigquery",
    "trino",
)


def _request(metrics=("order_count",), dimensions=(DAY,), filters=None, **extra):
    return QueryRequest(
        metrics=list(metrics),
        dimensions=list(dimensions),
        filters=[CANCELED, *LAST_27_DAYS] if filters is None else filters,
        fill_periods=True,
        **extra,
    )


def _today(graph) -> dt.date:
    """ "Today" as the engine reads it: in the model's time zone, when it has one."""
    zone = graph.project.timezone
    return dt.datetime.now(ZoneInfo(zone)).date() if zone else dt.date.today()


def _rows(graph, connector, request):
    compiled = Planner(graph, connector.dialect).plan(request)
    return compiled, connector.execute(compiled.sql).to_pylist()


# -- Refusals: what the first slice does not support -----------------------------------------


@pytest.mark.parametrize(
    ("request_args", "message"),
    [
        ({"dimensions": []}, "exactly one time dimension"),
        ({"dimensions": ["orders.status"]}, "exactly one time dimension"),
        ({"dimensions": [DAY, "customers.created_at__day"]}, "exactly one time dimension"),
        ({"dimensions": [DAY, "orders.status", "orders.has_discount"]}, "at most one dimension"),
        ({"dimensions": ["orders.status", "orders.ordered_at__quarter"]}, "day, week or month"),
        ({"dimensions": ["orders.status", "orders.ordered_at__year"]}, "day, week or month"),
        (
            {"dimensions": [DAY, "orders.status"], "metrics": ["revenue_rolling_7_days"]},
            "cumulative metrics",
        ),
        (
            {"dimensions": [DAY, "orders.status"], "metrics": ["order_count_7_days_earlier"]},
            "earlier period",
        ),
        ({"dimensions": [DAY, "orders.status"], "filters": [CANCELED]}, "both bounds"),
        ({"dimensions": ["orders.ordered_at"]}, "day, week or month grain"),
        ({"dimensions": ["orders.ordered_at__hour"]}, "day, week or month grain"),
        ({"dimensions": ["orders.ordered_at__quarter"]}, "day, week or month grain"),
        ({"dimensions": ["orders.ordered_at__year"]}, "day, week or month grain"),
        ({"metrics": ["revenue_rolling_7_days"]}, "cumulative metrics"),
        ({"metrics": ["revenue", "revenue_month_to_date"]}, "cumulative metrics"),
        ({"metrics": ["order_count_7_days_earlier"]}, "earlier period"),
        ({"filters": [CANCELED]}, "both bounds"),
        ({"filters": LAST_27_DAYS[:1]}, "both bounds"),
        ({"filters": LAST_27_DAYS[1:]}, "both bounds"),
        (
            {"filters": [*LAST_27_DAYS, "{orders.ordered_at} >= '2026-01-01'"]},
            "exactly one lower and one upper bound",
        ),
        (
            {"filters": ["{orders.ordered_at} > '2026-01-01'", LAST_27_DAYS[1]]},
            "with `>=`",
        ),
        (
            {"filters": ["{orders.ordered_at__month} >= '2026-01-01'", LAST_27_DAYS[1]]},
            "is on `orders.ordered_at__month`",
        ),
        (
            {
                "filters": [
                    "{orders.ordered_at} >= DATE_TRUNC('month', CURRENT_DATE)",
                    LAST_27_DAYS[1],
                ]
            },
            "as ISO dates",
        ),
        (
            {"filters": ["{orders.ordered_at} BETWEEN '1990-01-01' AND '2026-01-01'"]},
            f"at most {MAX_FILL_PERIODS:,} periods",
        ),
    ],
)
def test_refusals(graph, request_args, message):
    with pytest.raises(QueryError, match=message):
        Planner(graph, "duckdb").plan(_request(**request_args))


def test_a_bound_compared_with_a_member_is_not_a_bound(graph):
    """Only a constant bounds the series; a comparison of two members filters the facts."""
    filters = ["{orders.ordered_at} >= {customers.created_at}", *LAST_27_DAYS[1:]]
    with pytest.raises(QueryError, match="both bounds"):
        Planner(graph, "duckdb").plan(_request(filters=filters))


def test_fill_periods_is_strictly_a_boolean():
    with pytest.raises(ValueError):
        QueryRequest(metrics=["order_count"], fill_periods="yes")


# -- The rows: every period between the bounds, on DuckDB --------------------------------------


def test_every_day_between_the_bounds_is_a_row(graph, duckdb_connector):
    """27 days, in order; days without canceled orders count 0, sum NULL, ratio NULL. The days
    with facts have the numbers the request without `fill_periods` returns (one model here; across
    models, a count from a model without facts in the period is 0 rather than NULL)."""
    metrics = ["order_count", "revenue", "buyers", "average_order_value"]
    _, rows = _rows(graph, duckdb_connector, _request(metrics))
    plain = _request(metrics).model_copy(update={"fill_periods": False})
    sql = Planner(graph, "duckdb").plan(plain).sql
    with_facts = {
        r["orders__ordered_at__day"]: r for r in duckdb_connector.execute(sql).to_pylist()
    }
    days = [r["orders__ordered_at__day"] for r in rows]
    today = dt.datetime.combine(_today(graph), dt.time())
    assert days == [today - dt.timedelta(days=27 - i) for i in range(27)]
    empty = [r for r in rows if r["orders__ordered_at__day"] not in with_facts]
    assert empty and len(empty) < len(rows)  # the case proves something
    for row in empty:
        assert (row["order_count"], row["buyers"]) == (0, 0)
        assert row["revenue"] is None and row["average_order_value"] is None
    for row in rows:
        if row["orders__ordered_at__day"] in with_facts:
            assert row == with_facts[row["orders__ordered_at__day"]]


def test_a_derived_metric_of_counts_is_computed_from_zeros(graph, duckdb_connector):
    """`orders_per_buyer` = order_count / buyers: 0 / NULLIF(0, 0) is NULL, as over no facts;
    `net_revenue` = revenue - discounts: NULL - NULL is NULL."""
    _, rows = _rows(graph, duckdb_connector, _request(["orders_per_buyer", "net_revenue"]))
    assert len(rows) == 27
    assert any(r["orders_per_buyer"] is None and r["net_revenue"] is None for r in rows)
    assert any(r["orders_per_buyer"] == 1.0 for r in rows)


def test_weeks_start_on_monday_and_a_bound_on_the_grain_keeps_whole_weeks(graph, duckdb_connector):
    """A lower bound on `__week` that is not a Monday leaves out the week it falls in, as it
    leaves out its facts; the column bound keeps it."""
    tuesday = "2026-11-03"  # a Tuesday
    week = "orders.ordered_at__week"
    on_grain = [f"{{{week}}} >= '{tuesday}'", f"{{{week}}} < '2026-12-01'"]
    _, rows = _rows(graph, duckdb_connector, _request(dimensions=[week], filters=on_grain))
    starts = [r["orders__ordered_at__week"] for r in rows]
    assert all(s.weekday() == 0 for s in starts)
    assert starts[0] == dt.datetime(2026, 11, 9) and starts[-1] == dt.datetime(2026, 11, 30)
    on_column = [f"{{orders.ordered_at}} >= '{tuesday}'", "{orders.ordered_at} < '2026-12-01'"]
    _, rows = _rows(graph, duckdb_connector, _request(dimensions=[week], filters=on_column))
    starts = [r["orders__ordered_at__week"] for r in rows]
    assert starts[0] == dt.datetime(2026, 11, 2) and starts[-1] == dt.datetime(2026, 11, 30)


@pytest.mark.parametrize(
    ("upper", "last"),
    [("< '2026-03-01'", dt.datetime(2026, 2, 1)), ("<= '2026-03-01'", dt.datetime(2026, 3, 1))],
)
def test_an_exclusive_upper_bound_on_a_period_start_leaves_that_period_out(
    graph, duckdb_connector, upper, last
):
    filters = ["{orders.ordered_at} >= '2025-11-15'", f"{{orders.ordered_at}} {upper}"]
    request = _request(dimensions=["orders.ordered_at__month"], filters=filters)
    _, rows = _rows(graph, duckdb_connector, request)
    months = [r["orders__ordered_at__month"] for r in rows]
    assert months[0] == dt.datetime(2025, 11, 1) and months[-1] == last


def test_between_and_structured_filters_bound_the_series(graph):
    """`BETWEEN`, two conditions in one filter and structured filters give the same series;
    a structured filter and its expression string give the same SQL."""
    texts = ["{orders.ordered_at} >= '2026-01-01'", "{orders.ordered_at} <= '2026-01-31'"]
    structured = [
        Filter(dimension="orders.ordered_at", op=">=", value="2026-01-01"),
        Filter(dimension="orders.ordered_at", op="<=", value="2026-01-31"),
    ]
    planner = Planner(graph, "duckdb")
    sql = planner.plan(_request(filters=texts)).sql
    assert planner.plan(_request(filters=structured)).sql == sql

    def series(filters) -> str:
        text = planner.plan(_request(filters=filters)).sql
        return text[text.index("cosmos_periods AS (") :]

    between = series(["{orders.ordered_at} BETWEEN '2026-01-01' AND '2026-01-31'"])
    assert series(texts) == between
    assert series([" AND ".join(texts)]) == between
    assert series(["'2026-01-01' <= {orders.ordered_at}", texts[1]]) == between


def test_a_filter_that_is_not_a_bound_restricts_the_facts_only(graph, duckdb_connector):
    """A `NOT` on the time dimension empties the days it leaves out; they are still rows."""
    gap = (
        "NOT ({orders.ordered_at} >= CURRENT_DATE - INTERVAL '20' DAY "
        "AND {orders.ordered_at} < CURRENT_DATE - INTERVAL '10' DAY)"
    )
    filters = ["{orders.ordered_at} >= CURRENT_DATE - INTERVAL '27' DAY", LAST_27_DAYS[1], gap]
    _, rows = _rows(graph, duckdb_connector, _request(filters=filters))
    assert len(rows) == 27
    assert [r["order_count"] for r in rows[7:17]] == [0] * 10
    assert sum(r["order_count"] for r in rows) > 0


def test_metric_filters_order_and_limit_apply_to_the_filled_rows(graph, duckdb_connector):
    _, rows = _rows(graph, duckdb_connector, _request(metric_filters=["{order_count} = 0"]))
    assert rows and all(r["order_count"] == 0 for r in rows)
    request = _request(order_by=["-orders.ordered_at__day"], limit=3)
    _, rows = _rows(graph, duckdb_connector, request)
    days = [r["orders__ordered_at__day"] for r in rows]
    assert len(days) == 3 and days == sorted(days, reverse=True)
    assert days[0] == dt.datetime.combine(_today(graph) - dt.timedelta(days=1), dt.time())


def test_a_row_filter_applies_and_the_series_does_not_depend_on_it(graph, duckdb_connector):
    """A user's row filter restricts the facts; the periods are the same."""
    request = _request(
        ["customer_count"],
        dimensions=["customers.created_at__month"],
        filters=[
            "{customers.created_at} >= '2025-01-01'",
            "{customers.created_at} < '2026-01-01'",
        ],
    )
    compiled = Planner(graph, "duckdb").plan(request, Principal(user={"region": "Mountain"}))
    rows = duckdb_connector.execute(compiled.sql).to_pylist()
    assert len(rows) == 12
    assert any(f["name"] == "by_region" for f in compiled.trace.row_filters)


def test_reference_cases_hold_periods_with_and_without_facts(graph, duckdb_connector):
    """A85 and A87 prove what they claim on any day the suite runs: some periods have facts
    and some have none (A87's filter empties at least one whole month)."""
    cases = {c.id: c for c in load_cases(CASES.with_name("queries_advanced.yml"))}
    for case_id in ("A85", "A87"):
        _, rows = _rows(graph, duckdb_connector, cases[case_id].request)
        counts = [r["order_count"] for r in rows]
        assert 0 in counts and any(counts), case_id


def test_random_draws_keep_the_numbers_of_the_periods_with_facts(graph, duckdb_connector):
    """The cross-database draws (DEC-72), on DuckDB: every row the request returns without
    `fill_periods` is returned with it, with the same numbers, and every other row is a period
    without facts, whose count measures are 0. As documented, a count from a model with no facts
    in a period that has facts in another model is 0 with `fill_periods`, where the request
    without it returns NULL; which draws hit that depends on the day the suite runs."""
    from .test_cross_db import FILL_PERIODS_PER_RUN, _fill_period_requests

    draws = _fill_period_requests(graph, FILL_PERIODS_PER_RUN * 3, seed=72)
    assert len(draws) == FILL_PERIODS_PER_RUN * 3
    counted = {
        name
        for model in graph.models.values()
        for name, measure in model.measures.items()
        if measure.agg in ("count", "count_distinct")
    }
    for request, principal in draws:
        planner = Planner(graph, "duckdb")
        compiled = planner.plan(request, principal)
        filled = duckdb_connector.execute(compiled.sql).to_pylist()
        plain = planner.plan(request.model_copy(update={"fill_periods": False}), principal)
        period = compiled.columns[0].name
        kept = {r[period]: r for r in duckdb_connector.execute(plain.sql).to_pylist()}
        assert None not in kept or not kept[None], request
        by_period = {r[period]: r for r in filled}
        assert len(by_period) == len(filled)
        for key, row in kept.items():
            if key is not None:
                got = [by_period[key][name] for name in request.metrics]
                want = [
                    0 if row[name] is None and name in counted else row[name]
                    for name in request.metrics
                ]
                assert got == pytest.approx(want, rel=1e-9), (request, key)
        for key, row in by_period.items():
            if key not in kept:
                for name in request.metrics:
                    if name in counted:
                        assert row[name] == 0, (request, key, name)


# -- One more dimension: every period for each of its values (DEC-120) -----------------------

MONTH = "orders.ordered_at__month"
SEGMENT = "customers.segment"
MIDWEST = Principal(user={"region": "Midwest"})
COUNTS = ("order_count", "payment_count")
LAST_200_DAYS = [
    "{orders.ordered_at} BETWEEN CURRENT_DATE - INTERVAL '200' DAY "
    "AND CURRENT_DATE - INTERVAL '1' DAY"
]


def _by_segment(metrics=("order_count", "revenue", "payment_count"), **extra):
    return _request(metrics, dimensions=[MONTH, SEGMENT], filters=LAST_200_DAYS, **extra)


def test_every_month_is_a_row_for_each_segment_in_the_answer(graph, duckdb_connector):
    """A96 on DuckDB proves what it claims on any day the suite runs: the rows are the months
    times the segments the answer has, NULL segment included; some are filled (0 orders, 0
    payments, NULL revenue) and every row of the request without `fill_periods` is returned with
    the same numbers. The reference SQL itself runs on every database in test_reference."""
    cases = {c.id: c for c in load_cases(CASES.with_name("queries_advanced.yml"))}
    case = cases["A96"]
    assert case.request == _by_segment().model_copy(update={"filters": case.request.filters})
    planner = Planner(graph, "duckdb")
    compiled = planner.plan(case.request, MIDWEST)
    rows = duckdb_connector.execute(compiled.sql).to_pylist()
    plain_sql = planner.plan(case.request.model_copy(update={"fill_periods": False}), MIDWEST).sql
    plain = duckdb_connector.execute(plain_sql).to_pylist()
    key = ("orders__ordered_at__month", "customers__segment")
    months = list(dict.fromkeys(r[key[0]] for r in rows))
    segments = {r[key[1]] for r in plain}
    assert None in segments and len(segments) >= 3
    assert len(rows) == len(months) * len(segments) > len(plain)
    assert {(r[key[0]], r[key[1]]) for r in rows} == {(m, s) for m in months for s in segments}
    by_key = {(r[key[0]], r[key[1]]): r for r in rows}
    for row in plain:
        # As documented, a count from a model with no facts in a cell that has facts in
        # another model is 0 with `fill_periods` (here a canceled order has no payment).
        want = {k: 0 if v is None and k in COUNTS else v for k, v in row.items()}
        assert by_key[(row[key[0]], row[key[1]])] == want
    filled = [
        r for r in rows if (r[key[0]], r[key[1]]) not in {(p[key[0]], p[key[1]]) for p in plain}
    ]
    assert any(r[key[1]] is None for r in filled)  # the NULL segment gets empty months too
    for row in filled:
        assert (row["order_count"], row["revenue"], row["payment_count"]) == (0, None, 0)
    # Months in order, each with its segments in order and the NULL segment last.
    assert [r[key[0]] for r in rows] == sorted(r[key[0]] for r in rows)
    assert rows[len(segments) - 1][key[1]] is None


def test_the_other_dimension_takes_only_the_values_the_answer_has(graph, duckdb_connector):
    """Two statuses kept by the filter: two rows per day, whichever order the dimensions come in;
    a value the filters leave out is not a row."""
    filters = ["{orders.status} IN ('canceled', 'pending')", *LAST_27_DAYS]
    for dims in ([DAY, "orders.status"], ["orders.status", DAY]):
        _, rows = _rows(graph, duckdb_connector, _request(dimensions=dims, filters=filters))
        assert list(rows[0]) == [*(d.replace(".", "__") for d in dims), "order_count"]
        assert len(rows) == 27 * 2
        assert {r["orders__status"] for r in rows} == {"canceled", "pending"}
        assert 0 in {r["order_count"] for r in rows}


def test_metric_filters_and_limit_apply_to_the_rows_by_value(graph, duckdb_connector):
    request = _by_segment(["order_count"], metric_filters=["{order_count} = 0"], limit=2)
    rows = duckdb_connector.execute(Planner(graph, "duckdb").plan(request, MIDWEST).sql)
    assert [r["order_count"] for r in rows.to_pylist()] == [0, 0]


@pytest.mark.parametrize("dialect", ALL_DIALECTS)
def test_a_request_by_value_parses_on_every_dialect(graph, dialect):
    """The values are a CTE of the CTEs' distinct values, CROSS JOINed with the periods; each CTE
    joins on the value with null-safe equality (DECODE in Oracle, as the spine does)."""
    sql = Planner(graph, dialect).plan(_by_segment(), MIDWEST).sql
    tree = sqlglot.parse_one(sql, read=dialect)
    assert [cte.alias for cte in tree.find_all(exp.CTE)] == [
        "orders_agg",
        "payments_agg",
        "cosmos_digits",
        "cosmos_periods",
        "cosmos_values",
    ]
    assert "FROM cosmos_periods\nCROSS JOIN cosmos_values\nLEFT JOIN orders_agg" in sql
    assert not any(isinstance(cte.parent.parent, exp.Subquery) for cte in tree.find_all(exp.CTE))


def test_without_another_dimension_the_sql_has_no_values(graph):
    """The first slice's SQL is unchanged: no values CTE, no CROSS JOIN with it."""
    for dialect in ALL_DIALECTS:
        assert "cosmos_values" not in Planner(graph, dialect).plan(_request()).sql


def test_evidence_records_the_dimension_and_counts_the_filled_rows(graph, duckdb_connector):
    request = _by_segment()
    compiled = Planner(graph, "duckdb").plan(request, MIDWEST)
    table = duckdb_connector.execute(compiled.sql)
    ev = EvidenceBuilder(graph).build(
        request=request, compiled=compiled, principal=MIDWEST, data_source="x", table=table
    )
    assert ev["filled_periods"] == {
        "dimension": "orders.ordered_at",
        "grain": "month",
        "filters": LAST_200_DAYS,
        "by": SEGMENT,
    }
    assert ev["result"]["row_count"] == table.num_rows
    assert any(f"`{SEGMENT}`" in c and "NULL included" in c for c in ev["caveats"])


# -- The SQL ---------------------------------------------------------------------------------

# The series on each dialect: two digits (100 candidate weeks) from the Monday of `s`.
SERIES = {
    "duckdb": "SELECT DATE_TRUNC('WEEK', s) + INTERVAL ((cosmos_d0.digit + cosmos_d1.digit * 10) * 7) DAY AS p FROM cosmos_digits AS cosmos_d0 CROSS JOIN cosmos_digits AS cosmos_d1",
    "postgres": "SELECT DATE_TRUNC('WEEK', s) + INTERVAL '1 DAY' * (cosmos_d0.digit + cosmos_d1.digit * 10) * 7 AS p FROM cosmos_digits AS cosmos_d0 CROSS JOIN cosmos_digits AS cosmos_d1",
    "tsql": "SELECT DATEADD(DAY, (cosmos_d0.digit + cosmos_d1.digit * 10) * 7, DATETRUNC(ISO_WEEK, s)) AS p FROM cosmos_digits AS cosmos_d0 CROSS JOIN cosmos_digits AS cosmos_d1",
    "mysql": "SELECT DATE_ADD(CAST(DATE_SUB(DATE(s), INTERVAL (WEEKDAY(s)) DAY) AS DATETIME), INTERVAL ((cosmos_d0.digit + cosmos_d1.digit * 10) * 7) DAY) AS p FROM cosmos_digits AS cosmos_d0 CROSS JOIN cosmos_digits AS cosmos_d1",
    "oracle": "SELECT CAST(TRUNC(s, 'IW') AS TIMESTAMP) + NUMTODSINTERVAL((cosmos_d0.digit + cosmos_d1.digit * 10) * 7, 'DAY') AS p FROM cosmos_digits cosmos_d0 CROSS JOIN cosmos_digits cosmos_d1",
    "snowflake": "SELECT DATEADD(DAY, (cosmos_d0.digit + cosmos_d1.digit * 10) * 7, DATE_TRUNC('WEEK', s)) AS p FROM cosmos_digits AS cosmos_d0 CROSS JOIN cosmos_digits AS cosmos_d1",
    "databricks": "SELECT DATEADD(DAY, (cosmos_d0.digit + cosmos_d1.digit * 10) * 7, DATE_TRUNC('WEEK', s)) AS p FROM cosmos_digits AS cosmos_d0 CROSS JOIN cosmos_digits AS cosmos_d1",
    "bigquery": "SELECT DATETIME_ADD(CAST(TIMESTAMP_TRUNC(s, ISOWEEK) AS DATETIME), INTERVAL ((cosmos_d0.digit + cosmos_d1.digit * 10) * 7) DAY) AS p FROM cosmos_digits AS cosmos_d0 CROSS JOIN cosmos_digits AS cosmos_d1",
    "trino": "SELECT DATE_ADD('DAY', CAST((cosmos_d0.digit + cosmos_d1.digit * 10) * 7 AS BIGINT), DATE_TRUNC('WEEK', s)) AS p FROM cosmos_digits AS cosmos_d0 CROSS JOIN cosmos_digits AS cosmos_d1",
}


@pytest.mark.parametrize("dialect", ALL_DIALECTS)
def test_the_series_on_each_dialect(dialect):
    start = dialects.trunc(exp.column("s"), "WEEK", dialect)
    series = dialects.period_series(start, "week", 2, "cosmos_digits", "p")
    assert dialects.adapt(series, dialect).sql(dialect=dialect) == SERIES[dialect]


@pytest.mark.parametrize("dialect", ALL_DIALECTS)
def test_the_digits_need_no_table(dialect):
    sql = dialects.digits(dialect).sql(dialect=dialect)
    assert sql.count("UNION ALL") == 9
    assert ("FROM DUAL" in sql) == (dialect == "oracle")
    assert "FROM" not in sql.replace("FROM DUAL", "")


@pytest.mark.parametrize("dialect", ALL_DIALECTS)
def test_a_filled_request_parses_on_every_dialect(graph, dialect):
    """The whole query is SQL the dialect's parser reads back; no recursion, no CTE inside a
    subquery (SQL Server accepts WITH only at the top)."""
    request = _request(
        ["order_count", "revenue", "payment_count"], dimensions=["orders.ordered_at__month"]
    )
    sql = Planner(graph, dialect).plan(request).sql
    tree = sqlglot.parse_one(sql, read=dialect)
    assert "RECURSIVE" not in sql.upper()
    assert [cte.alias for cte in tree.find_all(exp.CTE)] == [
        "orders_agg",
        "payments_agg",
        "cosmos_digits",
        "cosmos_periods",
    ]
    assert not any(isinstance(cte.parent.parent, exp.Subquery) for cte in tree.find_all(exp.CTE))


def test_the_series_has_one_digit_per_power_of_ten(graph):
    """27 days need two digits (100 candidates); a year of days three; ten years four."""

    def places(lower: str, upper: str) -> int:
        filters = [f"{{orders.ordered_at}} >= '{lower}'", f"{{orders.ordered_at}} < '{upper}'"]
        sql = Planner(graph, "duckdb").plan(_request(filters=filters)).sql
        return sql.count("CROSS JOIN cosmos_digits") + 1

    assert places("2026-01-01", "2026-01-08") == 1
    assert places("2026-01-01", "2026-01-28") == 2
    assert places("2026-01-01", "2027-01-01") == 3
    assert places("2016-01-01", "2026-01-01") == 4


def test_count_inputs_read_zero_and_the_others_null(graph):
    sql = Planner(graph, "postgres").plan(_request(["order_count", "revenue", "buyers"])).sql
    assert "COALESCE(orders_agg.order_count, 0) AS order_count" in sql
    assert "COALESCE(orders_agg.buyers, 0) AS buyers" in sql
    assert "orders_agg.revenue AS revenue" in sql
    assert "FROM cosmos_periods\nLEFT JOIN orders_agg" in sql


# -- Evidence and the command line -------------------------------------------------------------


def test_evidence_records_the_filled_periods(graph, duckdb_connector):
    request = _request()
    compiled, _ = _rows(graph, duckdb_connector, request)
    ev = EvidenceBuilder(graph).build(
        request=request,
        compiled=compiled,
        principal=Principal(),
        data_source="x",
        table=duckdb_connector.execute(compiled.sql),
    )
    assert ev["filled_periods"] == {
        "dimension": "orders.ordered_at",
        "grain": "day",
        "filters": LAST_27_DAYS,
    }
    assert ev["request"]["fill_periods"] is True
    assert any("fill_periods" in c for c in ev["caveats"])


def test_cli_takes_fill_periods():
    args = [
        "sql",
        "order_count",
        "--by",
        DAY,
        "--where",
        "{orders.ordered_at} >= '2026-01-01'",
        "--where",
        "{orders.ordered_at} < '2026-02-01'",
        "-m",
        str(EXAMPLE),
        "-c",
        str(EXAMPLE.parent / "connections.yml"),
    ]
    plain = CliRunner().invoke(app, args)
    filled = CliRunner().invoke(app, [*args, "--fill-periods"])
    assert plain.exit_code == 0 and filled.exit_code == 0, filled.output
    assert "cosmos_periods" in filled.output and "cosmos_periods" not in plain.output
    refused = CliRunner().invoke(app, [*args[:4], "--fill-periods", *args[-4:]])
    assert refused.exit_code != 0 and "both bounds" in refused.output


# -- Counting the periods of the bounds ------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("'2026-01-31'", dt.datetime(2026, 1, 31)),
        ("DATE '2026-01-31'", dt.datetime(2026, 1, 31)),
        ("'2026-01-31 10:30:00'", dt.datetime(2026, 1, 31, 10, 30)),
        ("CAST('2026-01-31 10:30:00' AS DATE)", dt.datetime(2026, 1, 31)),
        ("CURRENT_DATE", dt.datetime(2026, 3, 31)),
        ("CURRENT_DATE - INTERVAL '27' DAY", dt.datetime(2026, 3, 4)),
        ("CURRENT_DATE - INTERVAL '1' MONTH", dt.datetime(2026, 2, 28)),
        ("CURRENT_DATE + INTERVAL '2' WEEK", dt.datetime(2026, 4, 14)),
        ("CURRENT_DATE - INTERVAL '1' YEAR", dt.datetime(2025, 3, 31)),
        ("CURRENT_TIMESTAMP", dt.datetime(2026, 3, 31, 9, 15)),
        ("DATE_TRUNC('month', CURRENT_DATE)", None),
        ("'last week'", None),
        ("42", None),
    ],
)
def test_moments_of_the_bounds(text, expected):
    from cosmos_semantic.expressions import portable

    tree = portable(sqlglot.parse_one(text, read="postgres"))
    assert _moment(tree, dt.date(2026, 3, 31), dt.datetime(2026, 3, 31, 9, 15)) == expected


def test_periods_between():
    first, last = dt.datetime(2026, 1, 31, 23), dt.datetime(2026, 3, 1)
    assert _periods_between(first, last, "day") == 30
    assert _periods_between(first, last, "week") == 5  # Mondays 26 January to 23 February
    assert _periods_between(first, last, "month") == 3
    assert _periods_between(last, first, "day") == 0


# -- The SQL of existing requests does not change (DEC-72) -----------------------------------
# sha256 of the SQL each dialect gets for every reference request (or the refusal), as recorded
# on main before DEC-72. `fill_periods` is off by default, so none of them may change. A planner
# change that alters them on purpose rewrites the file with
# `COSMOS_UPDATE_PINNED_SQL=1 uv run pytest tests/test_fill_periods.py -k pinned`.
PINNED = Path(__file__).parent / "fixtures" / "reference_sql_hashes.json"
PIN_DIALECTS = (
    "duckdb",
    "postgres",
    "tsql",
    "mysql",
    "oracle",
    "databricks",
    "snowflake",
    "bigquery",
    "trino",
)
PIN_AS_OF = dt.date(2026, 12, 4)
PIN_FILES = ("queries.yml", "queries_advanced.yml")


def _pinned_hashes(graph) -> dict[str, str]:
    hashes = {}
    for name in PIN_FILES:
        for case in load_cases(CASES.with_name(name)):
            if case.request is None or case.request.fill_periods:
                continue
            request = case.request.model_copy(update={"as_of": PIN_AS_OF})
            principal = Principal(user=case.user, channel=case.channel)
            for dialect in PIN_DIALECTS:
                key = f"{name}:{case.id}|{dialect}"
                try:
                    sql = Planner(graph, dialect).plan(request, principal).sql
                except CosmosError as exc:
                    hashes[key] = f"refused: {exc}"
                else:
                    hashes[key] = sql_hash(sql)
    return hashes


def test_pinned_sql_of_existing_reference_requests(graph):
    hashes = _pinned_hashes(graph)
    if os.environ.get("COSMOS_UPDATE_PINNED_SQL"):
        PINNED.write_text(json.dumps(hashes, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    pinned = json.loads(PINNED.read_text(encoding="utf-8"))
    assert sum(not v.startswith("refused") for v in pinned.values()) >= 600
    changed = sorted(k for k in pinned if hashes.get(k) != pinned[k])
    assert not changed, f"{len(changed)} request-dialect pairs changed, such as {changed[:3]}"
