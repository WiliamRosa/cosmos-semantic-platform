"""Oracle evaluates a one-to-many bridge and the aggregate that reads it as written (DEC-67);
the other dialects' SQL is unchanged.

Oracle 23ai rejected order revenue by `payments.paid_at__day` with a rolling window and a
customer filter with ORA-00979 on the bridge's column, although each block of that SQL runs on
its own. The planner adds ``ROWNUM > 0`` to the ``WHERE`` of the bridge and of the aggregate
that joins it, on Oracle only: a block that reads ``ROWNUM`` is neither merged nor given pushed
predicates, so each runs as written. A fence on the bridge alone did not fix it in CI. These
tests need no
database: they check the Oracle SQL's shape and pin the SQL every other dialect gets for
bridged requests, as recorded on main before DEC-67. Reference case A81 and
``test_cross_db.py`` check the numbers on every database available.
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


def _readers(sql: str) -> list[exp.Select]:
    """The selects that join a bridge."""
    tree = sqlglot.parse_one(sql, read="oracle")
    return [
        s
        for s in tree.find_all(exp.Select)
        if any(j.this.alias == "bridge" for j in s.args.get("joins") or [])
    ]


def _fenced(select: exp.Select) -> bool:
    where = select.args.get("where")
    return where is not None and any(
        isinstance(n, exp.GT) and n.this.name.upper() == "ROWNUM" and n.expression.name == "0"
        for n in where.find_all(exp.GT)
    )


def test_the_dec67_request_keeps_its_bridge_on_oracle(graph):
    sql = Planner(graph, "oracle").plan(DEC67, NORTHEAST).sql
    (bridge,) = _bridges(sql)
    assert _fenced(bridge)
    day = "CAST(TRUNC(payments.paid_at, 'DD') AS TIMESTAMP)"
    assert [g.sql("oracle") for g in bridge.args["group"].expressions] == [day, "orders.order_id"]
    # The aggregate that reads the bridge is fenced too, and still groups by its column.
    (aggregate,) = _readers(sql)
    assert _fenced(aggregate)
    assert [g.sql("oracle") for g in aggregate.args["group"].expressions] == [
        "bridge.payments__paid_at__day"
    ]
    assert sql.count("ROWNUM") == 2


@pytest.mark.parametrize("key", sorted(BRIDGED))
def test_every_oracle_bridge_is_fenced_and_keeps_its_filters(graph, key):
    request, principal = BRIDGED[key]
    sql = Planner(graph, "oracle").plan(request, principal).sql
    bridges, readers = _bridges(sql), _readers(sql)
    assert bridges and all(_fenced(b) for b in bridges)
    assert len(readers) == len(bridges) and all(_fenced(r) for r in readers)
    # Nothing else is fenced: the windows, the spine and the final select are left alone.
    assert sql.count("ROWNUM > 0") == 2 * len(bridges)
    if key == "home_orders_by_status":
        # The bridge's own filter stays, ANDed with the fence.
        (bridge,) = bridges
        assert "products.category IS NULL OR products.category LIKE 'C%'" in bridge.sql("oracle")


def test_no_other_dialect_reads_rownum(graph):
    for request, principal in BRIDGED.values():
        for dialect in OTHER_DIALECTS:
            assert "ROWNUM" not in Planner(graph, dialect).plan(request, principal).sql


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
