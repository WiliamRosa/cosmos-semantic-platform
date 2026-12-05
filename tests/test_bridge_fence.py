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


# -- DEC-78 diagnostic (temporary; removed once the Oracle fix is chosen) ----------------------
# The two fences did not fix ORA-00979 in CI, and Oracle is reachable from CI only. This test runs
# the DEC-67 request on Oracle as hand-made variants of the planner's SQL and reports every
# variant's outcome in its failure message, so one CI run shows which shape Oracle accepts.
# "fenced" variants start from the planner's current SQL (ROWNUM > 0 on the bridge and on the
# aggregate that joins it), "plain" ones from the SQL without the fences (as on main).

_DIAG_BRIDGE_OUT = (
    "CAST(TRUNC(payments.paid_at, 'DD') AS TIMESTAMP) AS payments__paid_at__day,\n"
    "      orders.order_id AS cosmos_bridge_key"
)


def _diag_replace(sql: str, old: str, new: str, count: int | None = None) -> str:
    found = sql.count(old)
    if not found or (count is not None and found != count):
        raise ValueError(f"expected {count or 'some'} of {old!r}, found {found}")
    return sql.replace(old, new)


def _diag_rename(sql: str) -> str:
    """1: the bridge's output column is `cosmos_bridge_value`, not the aggregate's column name."""
    sql = _diag_replace(
        sql,
        _DIAG_BRIDGE_OUT,
        _DIAG_BRIDGE_OUT.replace("AS payments__paid_at__day", "AS cosmos_bridge_value"),
        1,
    )
    return _diag_replace(sql, "bridge.payments__paid_at__day", "bridge.cosmos_bridge_value", 2)


def _diag_group_by_expression(sql: str) -> str:
    """2: `orders_agg` selects and groups by the day expression over the bridge's column."""
    return _diag_replace(
        sql,
        "bridge.payments__paid_at__day",
        "CAST(TRUNC(bridge.payments__paid_at__day, 'DD') AS TIMESTAMP)",
        2,
    )


def _diag_read_once(sql: str) -> str:
    """3: `orders_agg` is read once, by a copy; the window, the spine and the final select read
    the copy."""
    head, rest = sql.split("), revenue_rolling_7_days_window AS (", 1)
    copy = (
        "), orders_agg_copy AS (\n  SELECT payments__paid_at__day, revenue, discounts"
        " FROM orders_agg\n), revenue_rolling_7_days_window AS ("
    )
    rest = rest.replace("FROM orders_agg", "FROM orders_agg_copy")
    rest = rest.replace("JOIN orders_agg", "JOIN orders_agg_copy")
    rest = rest.replace("orders_agg.", "orders_agg_copy.")
    out = head + copy + rest
    if out.count("FROM orders_agg\n") != 1 or "JOIN orders_agg\n" in out:
        raise ValueError("orders_agg is not read exactly once")
    return out


def _diag_hint(hint: str):
    def variant(sql: str) -> str:
        return _diag_replace(
            sql,
            "WITH orders_agg AS (\n  SELECT\n",
            f"WITH orders_agg AS (\n  SELECT /*+ {hint} */\n",
            1,
        )

    return variant


def _diag_statement_hint(hint: str):
    """A hint on the final select, for the whole statement."""

    def variant(sql: str) -> str:
        return _diag_replace(
            sql, "\nSELECT\n  dimensions.", f"\nSELECT /*+ {hint} */\n  dimensions.", 1
        )

    return variant


_DIAG_PROBES = {
    "7 NO_QUERY_TRANSFORMATION on the statement": _diag_statement_hint("NO_QUERY_TRANSFORMATION"),
    "8 OPT_PARAM aggr group-by elimination off": _diag_statement_hint(
        "OPT_PARAM('_optimizer_aggr_groupby_elim' 'false')"
    ),
}


_DIAG_VARIANTS = {
    "1 rename the bridge column": _diag_rename,
    "2 group orders_agg by the expression": _diag_group_by_expression,
    "3 read orders_agg once (copy)": _diag_read_once,
    "4 INLINE hint on orders_agg": _diag_hint("INLINE"),
    "6 MATERIALIZE hint on orders_agg": _diag_hint("MATERIALIZE"),
}


def _diag_variants(fenced: str, plain: str) -> dict[str, str]:
    variants = {"0 planner (fenced)": fenced, "5 pre-fence (main)": plain}
    for name, make in _DIAG_VARIANTS.items():
        for base_name, base in (("plain", plain), ("fenced", fenced)):
            try:
                variants[f"{name} [{base_name}]"] = make(base)
            except ValueError as exc:
                variants[f"{name} [{base_name}]"] = f"-- transform failed: {exc}"
    for name, make in _DIAG_PROBES.items():
        try:
            variants[f"{name} [plain]"] = make(plain)
        except ValueError as exc:
            variants[f"{name} [plain]"] = f"-- transform failed: {exc}"
    return variants


def _diag_sql(graph, connector, monkeypatch) -> tuple[str, str]:
    from cosmos_semantic import dialects

    def plan() -> str:
        schema_map = connector.config.schema_map
        return Planner(graph, "oracle", schema_map).plan(DEC67, NORTHEAST).sql

    fenced = plan()
    with monkeypatch.context() as m:
        m.setattr(dialects, "fence", lambda select, dialect: select)
        plain = plan()
    return fenced, plain


def test_dec78_variants_transform(graph, duckdb_connector, monkeypatch):
    """The variants apply to the planner's Oracle SQL (checked without a database)."""
    fenced, plain = _diag_sql(graph, duckdb_connector, monkeypatch)
    assert "ROWNUM" in fenced and "ROWNUM" not in plain
    variants = _diag_variants(fenced, plain)
    assert len(variants) == 14
    assert not [n for n, s in variants.items() if s.startswith("-- transform failed")], variants


def test_dec78_oracle_diagnostic(graph, oracle_connector, duckdb_connector, monkeypatch):
    from tests.test_cross_db import _equal, _rows

    expected_plan = Planner(graph, "duckdb").plan(DEC67, NORTHEAST)
    columns = [c.name for c in expected_plan.columns]
    expected = _rows(duckdb_connector.execute(expected_plan.sql, max_rows=50_000), columns)
    variants = _diag_variants(*_diag_sql(graph, oracle_connector, monkeypatch))

    outcomes = {}
    for name, sql in variants.items():
        if sql.startswith("-- transform failed"):
            outcomes[name] = sql
            continue
        try:
            table = oracle_connector._run(sql, 50_001)
        except Exception as exc:  # every driver error is the result
            outcomes[name] = "ERROR " + " ".join(str(exc).split())[:400]
            continue
        rows = _rows(table, columns)
        same = _equal(expected, rows)
        outcomes[name] = f"OK {len(rows)} rows, {'same' if same else 'DIFFERENT'} numbers as DuckDB"
    report = "\n".join(f"DEC78 | {name}: {outcome}" for name, outcome in outcomes.items())
    print(report)
    for name, sql in variants.items():
        print(f"DEC78-SQL | {name}\n{sql}\n")
    pytest.fail(f"DEC-78 diagnostic (expected to fail; read the outcomes):\n{report}")
