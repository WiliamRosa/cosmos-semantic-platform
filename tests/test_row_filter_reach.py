"""Row filters that do not reach a metric (DEC-83, DEC-91).

A row filter applies only where its model takes part in the query: a caller restricted to the
Northeast by the `customers` filter who asks for revenue alone gets every region's revenue.
The evidence lists such filters in `policies.row_filters_not_applied` with a caveat, the
freshness entries list the filters that reach their model only through a join, and
`cosmos validate` warns about the models with measures that have the gap. Numbers and SQL do
not change: they are checked against hand-written SQL on every configured database."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cosmos_semantic import evidence
from cosmos_semantic.cli import app
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.connectors import ConnectionsFile
from cosmos_semantic.engine import Engine
from cosmos_semantic.evidence import row_filter_gaps, sql_hash
from cosmos_semantic.expressions import remap_sql
from cosmos_semantic.loader import load_project
from cosmos_semantic.planner import Principal, QueryRequest
from cosmos_semantic.service import SemanticService
from cosmos_semantic.spec import (
    DerivedMetric,
    Freshness,
    RowFilter,
    SimpleMetric,
    UserContextField,
)
from tests.conftest import EXAMPLE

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
NORTHEAST = Principal(user={"region": "Northeast"}, channel="api", subject="ana@example.com")
UNRESTRICTED = Principal(user={}, channel="api", subject="ops@example.com")
REVENUE = QueryRequest(metrics=["revenue"])
BY_REGION = QueryRequest(metrics=["revenue"], dimensions=["customers.region"])
NOT_APPLIED = {"model": "customers", "name": "by_region", "user_fields": {"region": "Northeast"}}


def _service(graph, connector, tmp_path=None) -> SemanticService:
    engine = Engine(graph, ConnectionsFile(data_sources={"src": connector.config}))
    engine._connectors["src"] = connector
    return SemanticService(engine, audit_path=tmp_path / "audit.jsonl" if tmp_path else None)


def _scalar(connector, sql: str):
    sql = remap_sql(sql, connector.dialect, connector.config.schema_map)
    return next(iter(connector.execute(sql).to_pylist()[0].values()))


def _project(orders_filter: bool = False, freshness: bool = False):
    project = load_project(EXAMPLE)
    for model in project.semantic_models:
        if model.name == "orders" and orders_filter:
            # The documented fix: the filter declared on the fact model.
            model.row_filters.append(
                RowFilter(name="by_customer_region", filter="{customers.region} = $user.region")
            )
        if model.name == "orders" and freshness:
            next(d for d in model.dimensions if d.name == "ordered_at").freshness = Freshness(
                max_age="1 day"
            )
    return project


# -- the evidence ----------------------------------------------------------------------


@pytest.mark.parametrize("source", SOURCES)
def test_revenue_alone_lists_the_filter_that_does_not_reach_it(source, graph, request, tmp_path):
    connector = request.getfixturevalue(source)
    service = _service(graph, connector, tmp_path)
    result = service.query(REVENUE, NORTHEAST)
    ev = result["evidence"]
    assert ev["policies"]["row_filters"] == []
    assert ev["policies"]["row_filters_not_applied"] == [NOT_APPLIED]
    [caveat] = [c for c in ev["caveats"] if c.startswith("row_filter_not_applied")]
    assert "`customers.by_region`" in caveat and "does not restrict this answer" in caveat
    # The number is every region's revenue, as before: hand-written SQL, same SQL as for a
    # caller without claims, whose list is empty.
    every = _scalar(connector, "SELECT SUM(amount) FROM public.orders")
    assert result["rows"][0]["revenue"] == pytest.approx(float(every))
    plain = service.query(REVENUE, UNRESTRICTED)
    assert plain["evidence"]["policies"]["row_filters_not_applied"] == []
    assert not any(c.startswith("row_filter_not_applied") for c in plain["evidence"]["caveats"])
    assert ev["sql"] == plain["evidence"]["sql"]
    assert ev["sql"]["hash"] == sql_hash(service.compile(REVENUE, NORTHEAST).sql)
    assert ev["result"]["hash"] == plain["evidence"]["result"]["hash"]


@pytest.mark.parametrize("source", SOURCES)
def test_grouping_by_the_filtered_model_lists_nothing(source, graph, request, tmp_path):
    connector = request.getfixturevalue(source)
    result = _service(graph, connector, tmp_path).query(BY_REGION, NORTHEAST)
    ev = result["evidence"]
    assert [f["name"] for f in ev["policies"]["row_filters"]] == ["by_region"]
    assert ev["policies"]["row_filters_not_applied"] == []
    assert not any(c.startswith("row_filter_not_applied") for c in ev["caveats"])
    [row] = result["rows"]
    own = _scalar(
        connector,
        "SELECT SUM(o.amount) FROM public.orders o JOIN public.customers c "
        "ON o.customer_id = c.customer_id WHERE c.region = 'Northeast'",
    )
    assert row["customers__region"] == "Northeast"
    assert row["revenue"] == pytest.approx(float(own))


def test_the_list_names_only_the_callers_own_filters(duckdb_connector):
    """A filter on a claim the caller does not carry, and a filter without `$user` fields,
    are not named: the list reveals no other user's policy."""
    project = load_project(EXAMPLE)
    project.user_context["department"] = UserContextField(claim="dept", required=False)
    for model in project.semantic_models:
        if model.name == "products":
            model.row_filters.append(
                RowFilter(name="by_department", filter="{category} = $user.department")
            )
        if model.name == "sellers":
            model.row_filters.append(RowFilter(name="active", filter="{state} IS NOT NULL"))
    service = _service(compile_project(project), duckdb_connector)
    ev = service.query(REVENUE, NORTHEAST)["evidence"]
    assert ev["policies"]["row_filters_not_applied"] == [NOT_APPLIED]
    sales = Principal(user={"region": "Northeast", "department": "toys"}, channel="api")
    ev = service.query(REVENUE, sales)["evidence"]
    assert ev["policies"]["row_filters_not_applied"] == [
        NOT_APPLIED,
        {"model": "products", "name": "by_department", "user_fields": {"department": "toys"}},
    ]
    assert "toys" not in json.dumps(service.query(REVENUE, NORTHEAST)["evidence"])


def test_the_documented_fix_restricts_revenue_alone(duckdb_connector):
    service = _service(compile_project(_project(orders_filter=True)), duckdb_connector)
    result = service.query(REVENUE, NORTHEAST)
    ev = result["evidence"]
    assert ev["policies"]["row_filters_not_applied"] == []
    assert {f["name"] for f in ev["policies"]["row_filters"]} == {
        "by_customer_region",
        "by_region",
    }
    own = _scalar(
        duckdb_connector,
        "SELECT SUM(o.amount) FROM public.orders o JOIN public.customers c "
        "ON o.customer_id = c.customer_id WHERE c.region = 'Northeast'",
    )
    assert result["rows"][0]["revenue"] == pytest.approx(float(own))


# -- partial reach (DEC-100) -----------------------------------------------------------

SMB_AND_PAID = QueryRequest(metrics=["smb_revenue", "paid_value"])
PARTIAL = {
    "model": "customers",
    "name": "by_region",
    "user_fields": {"region": "Northeast"},
    "metrics_not_restricted": ["paid_value"],
    "models_not_restricted": ["payments"],
}


def _partial_project():
    """The example with `smb_revenue` (revenue of SMB customers, so `orders` joins
    `customers`) and `smb_gap` (SMB revenue minus every payment, over both models)."""
    project = load_project(EXAMPLE)
    project.metrics.append(
        SimpleMetric(
            name="smb_revenue",
            type="simple",
            measure="revenue",
            filter="{customers.segment} = 'SMB'",
        )
    )
    project.metrics.append(
        DerivedMetric(name="smb_gap", type="derived", expr="{smb_revenue} - {paid_value}")
    )
    return project


@pytest.mark.parametrize("source", SOURCES)
def test_a_filter_that_reaches_one_fact_lists_the_metrics_it_misses(source, request, tmp_path):
    connector = request.getfixturevalue(source)
    service = _service(compile_project(_partial_project()), connector, tmp_path)
    result = service.query(SMB_AND_PAID, NORTHEAST)
    ev = result["evidence"]
    assert [(f["name"], f["applied_in"]) for f in ev["policies"]["row_filters"]] == [
        ("by_region", ["orders_agg"])
    ]
    assert ev["policies"]["row_filters_not_applied"] == []
    assert ev["policies"]["row_filters_partially_applied"] == [PARTIAL]
    [caveat] = [c for c in ev["caveats"] if c.startswith("row_filter_partially_applied")]
    assert "`customers.by_region`" in caveat and "only part of this answer" in caveat
    assert "does not restrict `paid_value`" in caveat and "`payments`" in caveat
    # Hand-written SQL: the SMB revenue is the caller's region only, the paid value every
    # region's, as before.
    [row] = result["rows"]
    smb = _scalar(
        connector,
        "SELECT SUM(o.amount) FROM public.orders o JOIN public.customers c "
        "ON o.customer_id = c.customer_id WHERE c.segment = 'SMB' AND c.region = 'Northeast'",
    )
    paid = _scalar(connector, "SELECT SUM(value) FROM public.payments")
    assert row["smb_revenue"] == pytest.approx(float(smb))
    assert row["paid_value"] == pytest.approx(float(paid))
    # The SMB revenue alone is restricted whole: nothing is partial.
    alone = service.query(QueryRequest(metrics=["smb_revenue"]), NORTHEAST)["evidence"]
    assert alone["policies"]["row_filters_partially_applied"] == []
    assert not any(c.startswith("row_filter_partially_applied") for c in alone["caveats"])


def test_the_reach_check_changes_no_sql_or_number(duckdb_connector, monkeypatch):
    """The entries are read from the trace after compiling: SQL, `sql_hash` and the result
    are those of the same envelope built without the check."""
    service = _service(compile_project(_partial_project()), duckdb_connector)
    ev = service.query(SMB_AND_PAID, NORTHEAST)["evidence"]
    monkeypatch.setattr(evidence, "row_filters_partially_applied", lambda *a: [])
    before = service.query(SMB_AND_PAID, NORTHEAST)["evidence"]
    assert before["policies"]["row_filters_partially_applied"] == []
    assert ev["sql"] == before["sql"]
    assert ev["sql"]["hash"] == sql_hash(service.compile(SMB_AND_PAID, NORTHEAST).sql)
    assert ev["result"] == before["result"]
    assert [c for c in ev["caveats"] if not c.startswith("row_filter_partially")] == [
        c for c in before["caveats"]
    ]


def test_a_derived_metric_over_both_facts_is_listed(duckdb_connector):
    service = _service(compile_project(_partial_project()), duckdb_connector)
    ev = service.query(QueryRequest(metrics=["smb_gap"]), NORTHEAST)["evidence"]
    assert ev["policies"]["row_filters_partially_applied"] == [
        PARTIAL | {"metrics_not_restricted": ["smb_gap"]}
    ]
    ev = service.query(QueryRequest(metrics=["smb_revenue", "smb_gap"]), NORTHEAST)["evidence"]
    [entry] = ev["policies"]["row_filters_partially_applied"]
    assert entry["metrics_not_restricted"] == ["smb_gap"]


def test_a_filter_that_reaches_every_fact_or_none_is_not_partial(duckdb_connector):
    service = _service(compile_project(_partial_project()), duckdb_connector)
    by_region = QueryRequest(metrics=["smb_revenue", "paid_value"], dimensions=["customers.region"])
    ev = service.query(by_region, NORTHEAST)["evidence"]
    assert {tuple(f["applied_in"]) for f in ev["policies"]["row_filters"]} == {
        ("orders_agg", "payments_agg")
    }
    assert ev["policies"]["row_filters_partially_applied"] == []
    # Reaching no fact at all is DEC-83's `row_filters_not_applied`, not a partial reach.
    ev = service.query(QueryRequest(metrics=["revenue", "paid_value"]), NORTHEAST)["evidence"]
    assert ev["policies"]["row_filters_not_applied"] == [NOT_APPLIED]
    assert ev["policies"]["row_filters_partially_applied"] == []


def test_a_filter_applied_through_a_bridge_counts_for_its_base(graph, duckdb_connector):
    """By product category, `customer_records` reads `customers` (filtered, also in its
    bridge) and revenue reads `orders` through `order_items`, which never joins `customers`."""
    service = _service(graph, duckdb_connector)
    request = QueryRequest(
        metrics=["revenue", "customer_records"], dimensions=["products.category"]
    )
    ev = service.query(request, NORTHEAST)["evidence"]
    assert ev["policies"]["row_filters_partially_applied"] == [
        PARTIAL | {"metrics_not_restricted": ["revenue"], "models_not_restricted": ["orders"]}
    ]


DAY = ["orders.ordered_at__day"]
SINCE = ["{orders.ordered_at__day} >= '2026-01-01'"]


@pytest.mark.parametrize(
    ("metric", "dimensions", "filters", "missed"),
    [
        # Reach is per CTE, not per model: the earlier month is aggregated in its own CTE,
        # without the join `smb_revenue` adds to `orders_agg`.
        ("revenue_prev_month", ["orders.ordered_at__month"], [], ["orders"]),
        # A distinct-count window reads the buyers of each day from a facts CTE of its own.
        ("active_customers_30d", DAY, [], ["orders"]),
        ("active_customers_30d", DAY, SINCE, ["orders"]),
        # With a filter on the day, the window and the year to date read look-back and
        # period-start CTEs of their own.
        ("revenue_rolling_7_days", DAY, SINCE, ["orders"]),
        ("revenue_year_to_date", DAY, SINCE, ["orders"]),
        ("item_revenue", [], [], ["order_items"]),
        ("collection_gap", [], [], ["payments"]),
        # Read from the restricted `orders_agg` itself: nothing is partial.
        ("revenue", [], [], None),
        ("revenue_rolling_7_days", DAY, [], None),
        ("revenue_year_to_date", DAY, [], None),
    ],
)
def test_reach_is_decided_per_cte(duckdb_connector, metric, dimensions, filters, missed):
    service = _service(compile_project(_partial_project()), duckdb_connector)
    request = QueryRequest(metrics=["smb_revenue", metric], dimensions=dimensions, filters=filters)
    ev = service.query(request, NORTHEAST)["evidence"]
    partial = ev["policies"]["row_filters_partially_applied"]
    if missed is None:
        assert partial == []
        return
    assert partial == [
        PARTIAL | {"metrics_not_restricted": [metric], "models_not_restricted": missed}
    ]
    [caveat] = [c for c in ev["caveats"] if c.startswith("row_filter_partially_applied")]
    assert f"does not restrict `{metric}`" in caveat and f"`{missed[0]}`" in caveat
    assert "Declare the filter on" not in caveat


@pytest.mark.parametrize(
    "dialect",
    [
        "duckdb",
        "postgres",
        "sqlserver",
        "mysql",
        "mariadb",
        "oracle",
        "databricks",
        "snowflake",
        "bigquery",
        "trino",
    ],
)
def test_the_ctes_are_read_from_every_dialects_sql(dialect):
    graph = compile_project(_partial_project())
    engine = Engine(graph, ConnectionsFile(data_sources={"src": {"type": dialect}}))
    request = QueryRequest(
        metrics=["smb_revenue", "revenue_prev_month"], dimensions=["orders.ordered_at__month"]
    )
    compiled = engine.compile(request, NORTHEAST)
    leaves = {"smb_revenue": {"revenue"}, "revenue_prev_month": {"revenue"}}
    assert evidence.row_filters_partially_applied(
        graph, leaves, compiled.trace.row_filters, compiled.sql, compiled.dialect
    ) == [
        PARTIAL
        | {"metrics_not_restricted": ["revenue_prev_month"], "models_not_restricted": ["orders"]}
    ]


def test_unknown_ctes_and_bridges_count_as_not_restricted(graph):
    applied = [
        {
            "model": "customers",
            "name": "by_region",
            "filter": "f",
            "user_fields": {"region": "Northeast"},
            "applied_in": "orders_agg",
        },
    ]
    leaves = {"revenue": {"revenue"}, "paid_value": {"paid_value"}}
    # SQL that cannot be read: every metric is listed, never an empty list.
    [entry] = evidence.row_filters_partially_applied(graph, leaves, applied, "SELECT (", "duckdb")
    assert entry["metrics_not_restricted"] == ["revenue", "paid_value"]
    # A metric whose projection is not found counts every aggregate CTE of its models.
    sql = (
        "WITH orders_agg AS (SELECT 1 AS revenue), orders_agg_offset_1_month AS "
        "(SELECT 1 AS revenue) SELECT orders_agg.revenue AS revenue, 2 AS other"
    )
    [entry] = evidence.row_filters_partially_applied(
        graph, {"revenue": {"revenue"}, "x": {"revenue"}}, applied, sql, "duckdb"
    )
    assert entry["metrics_not_restricted"] == ["x"]
    # A filter applied only in a bridge, which is left-joined to the facts, does not count
    # as restricting them: the metrics reading that CTE are listed.
    bridged = [applied[0] | {"applied_in": "orders_agg bridge via order_items"}]
    sql = "WITH orders_agg AS (SELECT 1 AS revenue) SELECT orders_agg.revenue AS revenue"
    [entry] = evidence.row_filters_partially_applied(
        graph, {"revenue": {"revenue"}}, bridged, sql, "duckdb"
    )
    assert entry["metrics_not_restricted"] == ["revenue"]
    assert entry["models_not_restricted"] == ["orders"]


@pytest.mark.parametrize("failure", [RecursionError, ValueError])
def test_sql_the_parser_cannot_follow_lists_every_metric(graph, monkeypatch, failure):
    applied = [
        {
            "model": "customers",
            "name": "by_region",
            "filter": "f",
            "user_fields": {"region": "Northeast"},
            "applied_in": "orders_agg",
        },
    ]
    leaves = {"revenue": {"revenue"}, "paid_value": {"paid_value"}}

    def parse_one(*args, **kwargs):
        raise failure("cannot parse")

    monkeypatch.setattr(evidence.sqlglot, "parse_one", parse_one)
    [entry] = evidence.row_filters_partially_applied(graph, leaves, applied, "SELECT 1", "duckdb")
    assert entry["metrics_not_restricted"] == ["revenue", "paid_value"]


def test_sql_nested_too_deeply_fails_closed(graph):
    applied = [
        {
            "model": "customers",
            "name": "by_region",
            "filter": "f",
            "user_fields": {"region": "Northeast"},
            "applied_in": "orders_agg",
        },
    ]
    deep = "SELECT " + "(" * 2000 + "1" + ")" * 2000 + " AS revenue"
    [entry] = evidence.row_filters_partially_applied(
        graph, {"revenue": {"revenue"}}, applied, deep, "duckdb"
    )
    assert entry["metrics_not_restricted"] == ["revenue"]


def test_long_chain_of_ctes_is_followed_without_recursion(graph):
    """The walk from a metric's projection down to its aggregation CTE is iterative: a chain
    of CTEs longer than Python's recursion limit is followed to the aggregate, and a CTE read
    by many others does not multiply the work."""
    applied = [
        {
            "model": "customers",
            "name": "by_region",
            "filter": "f",
            "user_fields": {"region": "Northeast"},
            "applied_in": "orders_agg",
        },
    ]
    depth = 3000
    chain = [
        "orders_agg AS (SELECT 1 AS revenue)",
        "orders_agg_offset_1_month AS (SELECT 1 AS revenue)",
        "w0 AS (SELECT revenue FROM orders_agg_offset_1_month)",
    ]
    chain += [f"w{i} AS (SELECT revenue FROM w{i - 1})" for i in range(1, depth)]
    sql = f"WITH {', '.join(chain)} SELECT orders_agg.revenue AS revenue, w{depth - 1}.revenue AS x"
    # The chain behind x ends at an aggregate the filter did not restrict: x is listed.
    [entry] = evidence.row_filters_partially_applied(
        graph, {"revenue": {"revenue"}, "x": {"revenue"}}, applied, sql, "duckdb"
    )
    assert entry["metrics_not_restricted"] == ["x"]
    # The same chain ending at the restricted aggregate: nothing is listed.
    sql = sql.replace("FROM orders_agg_offset_1_month", "FROM orders_agg")
    assert (
        evidence.row_filters_partially_applied(
            graph, {"revenue": {"revenue"}, "x": {"revenue"}}, applied, sql, "duckdb"
        )
        == []
    )
    # A diamond of CTEs, each reading the two before it, ends at the same aggregate.
    diamond = ["orders_agg AS (SELECT 1 AS revenue)", "d0 AS (SELECT revenue FROM orders_agg)"]
    diamond.append("d1 AS (SELECT d0.revenue FROM d0, orders_agg)")
    diamond += [f"d{i} AS (SELECT d{i - 1}.revenue FROM d{i - 1}, d{i - 2})" for i in range(2, 60)]
    sql = f"WITH {', '.join(diamond)} SELECT d59.revenue AS revenue"
    assert (
        evidence.row_filters_partially_applied(
            graph, {"revenue": {"revenue"}}, applied, sql, "duckdb"
        )
        == []
    )


# -- freshness (DEC-91) ----------------------------------------------------------------


def test_freshness_lists_filters_that_reach_its_model_only_through_a_join(duckdb_connector):
    service = _service(compile_project(_project(freshness=True)), duckdb_connector)
    ev = service.query(BY_REGION, NORTHEAST)["evidence"]
    [entry] = ev["freshness"]
    assert entry["model"] == "orders"
    assert entry["row_filters_not_applied"] == [NOT_APPLIED]
    assert any(
        "data_through of `orders` is checked under its own row filters only" in c
        and "`customers.by_region`" in c
        for c in ev["caveats"]
    )
    # Revenue alone applies no row filter: nothing is missing from its freshness query, and
    # the answer-level list already names the filter.
    ev = service.query(REVENUE, NORTHEAST)["evidence"]
    [entry] = ev["freshness"]
    assert "row_filters_not_applied" not in entry
    assert ev["policies"]["row_filters_not_applied"] == [NOT_APPLIED]
    # With the filter on orders, the freshness query applies it as well.
    fixed = _service(
        compile_project(_project(orders_filter=True, freshness=True)), duckdb_connector
    )
    ev = fixed.query(BY_REGION, NORTHEAST)["evidence"]
    assert "row_filters_not_applied" not in ev["freshness"][0]


# -- cosmos validate -------------------------------------------------------------------


def test_validate_warns_about_models_the_filter_does_not_reach(graph):
    gaps = {i.location: i for i in row_filter_gaps(graph)}
    assert set(gaps) == {
        "semantic_models.orders",
        "semantic_models.order_items",
        "semantic_models.payments",
    }
    orders = gaps["semantic_models.orders"]
    assert orders.severity == "warning"
    assert "`customers`" in orders.message and "`by_region`" in orders.message
    assert '"{customers.region} = $user.region"' in orders.message
    assert "docs/architecture.md" in orders.message


def test_validate_is_quiet_when_the_fact_model_declares_its_own_filter():
    gaps = {i.location for i in row_filter_gaps(compile_project(_project(orders_filter=True)))}
    assert "semantic_models.orders" not in gaps
    # A query on payments alone still does not join orders, so it still has the gap.
    assert "semantic_models.payments" in gaps


def test_validate_prints_the_warnings_and_passes(tmp_path, monkeypatch):
    shutil.copytree(EXAMPLE, tmp_path / "semantic")
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["validate", "-m", "semantic", "--json"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["ok"] is True
    [orders] = [i for i in report["issues"] if i["member"] == "semantic_models.orders"]
    assert orders["severity"] == "warning"
    assert orders["file"] == "semantic/sales.yml" and orders["line"]
    text = CliRunner().invoke(app, ["validate", "-m", str(Path("semantic"))])
    assert text.exit_code == 0
    assert "[warning] semantic_models.orders: joins `customers`" in text.output
