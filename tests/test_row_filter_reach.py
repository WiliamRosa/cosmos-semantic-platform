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

from cosmos_semantic.cli import app
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.connectors import ConnectionsFile
from cosmos_semantic.engine import Engine
from cosmos_semantic.evidence import row_filter_gaps, sql_hash
from cosmos_semantic.expressions import remap_sql
from cosmos_semantic.loader import load_project
from cosmos_semantic.planner import Principal, QueryRequest
from cosmos_semantic.service import SemanticService
from cosmos_semantic.spec import Freshness, RowFilter, UserContextField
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
