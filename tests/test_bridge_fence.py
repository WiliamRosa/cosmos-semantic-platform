"""On Oracle the aggregate that reads a one-to-many bridge groups by the bridge's time column
truncated again (DEC-67, DEC-78); the other dialects' SQL is unchanged.

Oracle 23ai rejected order revenue by `payments.paid_at__day` with a rolling window and a
customer filter with ORA-00979 on the bridge's column, although each block of that SQL runs on
its own. A diagnostic run on Oracle in CI (DEC-78) tried hand-made variants of the SQL: grouping
the aggregate by ``CAST(TRUNC(bridge.payments__paid_at__day, 'DD') AS TIMESTAMP)`` instead of
the bare column ran and gave DuckDB's numbers, as did an ``INLINE`` hint; renaming the bridge's
column, reading the aggregate once through a copy, a ``MATERIALIZE`` hint and ``ROWNUM > 0``
fences on the bridge and the aggregate did not. The planner takes the variant without a hint
(Autonomous Data Warehouse ignores hints by default). These tests need no database: they check
the Oracle SQL's shape and pin the SQL every other dialect gets for bridged requests, as on main
before DEC-67. Reference case A81 and ``test_cross_db.py`` check the numbers on every database
available.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

import pytest
import sqlglot
from sqlglot import exp

from cosmos_semantic.errors import CosmosError
from cosmos_semantic.evidence import sql_hash
from cosmos_semantic.planner import Planner, Principal, QueryRequest

DEC67 = QueryRequest(
    metrics=["revenue_rolling_7_days", "net_revenue"],
    dimensions=["payments.paid_at__day"],
    filters=["{customers.segment} IS NOT NULL"],
)
NORTHEAST = Principal(user={"region": "Northeast"})
AS_OF = dt.date(2026, 11, 30)

# Requests through a bridge: the DEC-67 shape, each grain of a time dimension on the many side,
# a category on the many side, filters on the many side (the bridge then has a WHERE of its
# own), a rolling window, an offset, a grain-to-date metric and a date filter.
BRIDGED = {
    "dec67": (DEC67, NORTHEAST),
    **{
        f"revenue_by_paid_at_{grain}": (
            QueryRequest(
                metrics=["revenue", "net_revenue"],
                dimensions=[f"payments.paid_at__{grain}"],
                filters=["{customers.segment} IS NOT NULL"],
            ),
            NORTHEAST,
        )
        for grain in ("day", "week", "month", "quarter", "year")
    },
    "revenue_by_category": (
        QueryRequest(metrics=["revenue"], dimensions=["products.category"]),
        Principal(),
    ),
    "customers_by_category": (
        QueryRequest(metrics=["customer_count"], dimensions=["products.category"]),
        NORTHEAST,
    ),
    "home_orders_by_status": (
        QueryRequest(
            metrics=["revenue", "order_count"],
            dimensions=["orders.status"],
            filters=["{products.category} IS NULL OR {products.category} LIKE 'C%'"],
        ),
        Principal(),
    ),
    "paid_in_installments_by_day": (
        QueryRequest(
            metrics=["revenue"],
            dimensions=["payments.paid_at__day"],
            filters=["{payments.installments} >= 3"],
        ),
        Principal(user={"region": "South"}),
    ),
    "rolling_by_paid_at": (
        QueryRequest(metrics=["revenue_rolling_7_days"], dimensions=["payments.paid_at__day"]),
        Principal(user={"region": "West"}),
    ),
    "rolling_with_date_filter": (
        QueryRequest(
            metrics=["smallest_order_rolling_7_days"],
            dimensions=["payments.paid_at__day"],
            filters=["{payments.paid_at__day} >= CURRENT_DATE - INTERVAL '75' DAY"],
            as_of=AS_OF,
        ),
        Principal(user={"region": "Midwest"}),
    ),
    "offset_by_paid_at": (
        QueryRequest(metrics=["revenue_prev_month"], dimensions=["payments.paid_at__month"]),
        Principal(user={"region": "Mountain"}),
    ),
    "year_to_date_by_paid_at": (
        QueryRequest(metrics=["revenue_year_to_date"], dimensions=["payments.paid_at__month"]),
        Principal(user={"region": "South"}),
    ),
    "months_window_by_paid_at": (
        QueryRequest(
            metrics=["revenue_rolling_3_months"],
            dimensions=["payments.paid_at__month"],
            filters=["{customers.segment} IS NOT NULL"],
        ),
        Principal(user={"region": "South"}),
    ),
}
OTHER_DIALECTS = (
    "duckdb",
    "postgres",
    "tsql",
    "databricks",
    "snowflake",
    "mysql",
    "bigquery",
    "trino",
)

# sha256 of the SQL each dialect other than Oracle gets for BRIDGED, as recorded on main before
# DEC-67. A planner change that alters them on purpose rewrites the file with
# `COSMOS_UPDATE_PINNED_SQL=1 uv run pytest tests/test_bridge_fence.py -k pinned`.
PINNED = Path(__file__).parent / "fixtures" / "bridge_sql_hashes.json"


def _bridges(sql: str) -> list[exp.Select]:
    tree = sqlglot.parse_one(sql, read="oracle")
    return [s.this for s in tree.find_all(exp.Subquery) if s.alias == "bridge"]


def _readers(sql: str, dialect: str = "oracle") -> list[exp.Select]:
    """The selects that join a bridge."""
    tree = sqlglot.parse_one(sql, read=dialect)
    return [
        s
        for s in tree.find_all(exp.Select)
        if any(j.this.alias == "bridge" for j in s.args.get("joins") or [])
    ]


def _bridge_groups(select: exp.Select) -> list[exp.Expression]:
    """The reader's GROUP BY expressions that read a bridge column."""
    return [
        g
        for g in select.args["group"].expressions
        if any(c.table == "bridge" for c in g.find_all(exp.Column))
    ]


def test_the_dec67_request_groups_by_the_truncated_bridge_column_on_oracle(graph):
    sql = Planner(graph, "oracle").plan(DEC67, NORTHEAST).sql
    (bridge,) = _bridges(sql)
    day = "CAST(TRUNC(payments.paid_at, 'DD') AS TIMESTAMP)"
    assert [g.sql("oracle") for g in bridge.args["group"].expressions] == [day, "orders.order_id"]
    # The aggregate selects and groups by the bridge's column truncated again, the shape the
    # DEC-78 diagnostic found Oracle runs.
    (aggregate,) = _readers(sql)
    again = "CAST(TRUNC(bridge.payments__paid_at__day, 'DD') AS TIMESTAMP)"
    assert [g.sql("oracle") for g in aggregate.args["group"].expressions] == [again]
    assert aggregate.selects[0].sql("oracle") == f"{again} AS payments__paid_at__day"
    # No fence and no hint.
    assert "ROWNUM" not in sql and "/*+" not in sql


@pytest.mark.parametrize("key", sorted(BRIDGED))
def test_every_oracle_bridged_time_column_is_truncated_again(graph, key):
    request, principal = BRIDGED[key]
    sql = Planner(graph, "oracle").plan(request, principal).sql
    bridges, readers = _bridges(sql), _readers(sql)
    assert bridges and len(readers) == len(bridges)
    for reader in readers:
        for group in _bridge_groups(reader):
            column = next(group.find_all(exp.Column))
            if "__" in column.name and column.name.startswith("payments__paid_at__"):
                assert isinstance(group, exp.Cast) and "TRUNC(bridge." in group.sql("oracle")
            else:
                # A dimension without a grain (a category) keeps the bare column.
                assert isinstance(group, exp.Column)
    assert "ROWNUM" not in sql
    if key == "home_orders_by_status":
        # The bridge's own filter stays.
        (bridge,) = bridges
        assert "products.category IS NULL OR products.category LIKE 'C%'" in bridge.sql("oracle")


def test_no_other_dialect_truncates_a_bridge_column_again(graph):
    for request, principal in BRIDGED.values():
        for dialect in OTHER_DIALECTS:
            sql = Planner(graph, dialect).plan(request, principal).sql
            for reader in _readers(sql, dialect):
                assert all(isinstance(g, exp.Column) for g in _bridge_groups(reader)), dialect


def _pinned_hashes(graph) -> dict[str, str]:
    hashes = {}
    for key, (request, principal) in BRIDGED.items():
        for dialect in OTHER_DIALECTS:
            try:
                sql = Planner(graph, dialect).plan(request, principal).sql
            except CosmosError as exc:
                hashes[f"{key}|{dialect}"] = f"refused: {exc}"
            else:
                hashes[f"{key}|{dialect}"] = sql_hash(sql)
    return hashes


def test_pinned_sql_of_bridged_requests_off_oracle(graph):
    hashes = _pinned_hashes(graph)
    if os.environ.get("COSMOS_UPDATE_PINNED_SQL"):
        PINNED.write_text(json.dumps(hashes, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    pinned = json.loads(PINNED.read_text(encoding="utf-8"))
    assert len(pinned) == len(BRIDGED) * len(OTHER_DIALECTS)
    assert not any(v.startswith("refused") for v in pinned.values())
    changed = sorted(k for k in pinned if hashes.get(k) != pinned[k])
    assert not changed, f"{len(changed)} request-dialect pairs changed, such as {changed[:3]}"
