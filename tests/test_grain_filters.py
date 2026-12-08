"""Filters on a time dimension with a grain (`__day`, `__week`, `__month`) with the bounds as
text, against hand-written SQL on every database that is configured (DuckDB always).

Trino refused them (`DATE_TRUNC('DAY', ts) <= '2026-10-31'`: TYPE_MISMATCH, a timestamp with
text) until its dialect wrote the bound as a typed literal (DEC-82). The hand-written SQL reads
the period as a half-open range of the column, so it shares no truncation with the planner."""

from __future__ import annotations

import datetime as dt

import pytest

from cosmos_semantic.expressions import remap_sql
from cosmos_semantic.planner import Planner, Principal, QueryRequest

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
DAY = dt.timedelta(days=1)

# The two whole months before the current one, and a Monday inside the first (the demo data is
# anchored to today).
_FIRST = dt.date.today().replace(day=1)
M2_END = _FIRST - DAY
M2_START = M2_END.replace(day=1)
M1_END = M2_START - DAY
M1_START = M1_END.replace(day=1)
MONDAY = M1_START + dt.timedelta(days=7 - M1_START.weekday())
MID = M1_START + dt.timedelta(days=9)


def _iso(day: dt.date) -> str:
    return day.isoformat()


# (filters, the half-open range of `ordered_at` they select: start, end or None)
CASES = {
    "day bounds": (
        [
            {"dimension": "orders.ordered_at__day", "op": ">=", "value": _iso(M1_START)},
            {"dimension": "orders.ordered_at__day", "op": "<=", "value": _iso(M2_END)},
        ],
        (M1_START, M2_END + DAY),
    ),
    "day between": (
        [f"{{orders.ordered_at__day}} BETWEEN '{_iso(MID)}' AND '{_iso(M2_START + 4 * DAY)}'"],
        (MID, M2_START + 5 * DAY),
    ),
    "day below": (
        [
            f"{{orders.ordered_at__day}} < '{_iso(M2_START)}'",
            f"'{_iso(M1_START)}' <= {{orders.ordered_at__day}}",
        ],
        (M1_START, M2_START),
    ),
    "week equal": (
        [{"dimension": "orders.ordered_at__week", "op": "=", "value": _iso(MONDAY)}],
        (MONDAY, MONDAY + 7 * DAY),
    ),
    "month between": (
        [f"{{orders.ordered_at__month}} BETWEEN '{_iso(M1_START)}' AND '{_iso(M2_END)}'"],
        (M1_START, M2_END + DAY),
    ),
    "month after a mid-month day": (
        [
            {"dimension": "orders.ordered_at__month", "op": ">=", "value": _iso(MID)},
            {"dimension": "orders.ordered_at__month", "op": "<", "value": _iso(_FIRST)},
        ],
        (M2_START, _FIRST),
    ),
}


def hand_written(connector, start: dt.date, end: dt.date) -> float:
    """Revenue with `start <= ordered_at < end`, written by hand: DATE literals (a text literal
    on SQL Server, which has none), no `AS` before a table alias."""

    def day(value: dt.date) -> str:
        return f"'{value}'" if connector.dialect == "tsql" else f"DATE '{value}'"

    sql = (
        "SELECT SUM(o.amount) AS revenue FROM public.orders o "
        f"WHERE o.ordered_at >= {day(start)} AND o.ordered_at < {day(end)}"
    )
    sql = remap_sql(sql, connector.dialect, connector.config.schema_map)
    (row,) = connector.execute(sql).to_pylist()
    return float(next(iter(row.values())) or 0)


@pytest.mark.parametrize("case", list(CASES))
@pytest.mark.parametrize("source", SOURCES)
def test_grain_filters_match_hand_written_sql(source, case, graph, request):
    connector = request.getfixturevalue(source)
    filters, (start, end) = CASES[case]
    planner = Planner(graph, connector.dialect, connector.config.schema_map)
    compiled = planner.plan(QueryRequest(metrics=["revenue"], filters=filters), Principal())
    (row,) = connector.execute(compiled.sql).to_pylist()
    got = float(row["revenue"] or 0)
    want = hand_written(connector, start, end)
    assert want > 0  # the range holds orders, so an empty answer cannot pass
    assert got == pytest.approx(want, rel=1e-12)
