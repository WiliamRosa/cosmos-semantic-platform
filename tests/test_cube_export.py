"""Cube export of metrics whose filter reads a predicate business rule (DEC-93): the filter
carries the rule's current version bound to the cube's columns, in parentheses, the rule is a
segment of that cube, and `cosmos import cube` reads both back with the same numbers as the
original on every database available. Classification and derived rules stay refused."""

from __future__ import annotations

import datetime as dt
import math
from pathlib import Path

import pytest
import yaml

from cosmos_semantic.compiler import compile_project
from cosmos_semantic.errors import MetricLossError
from cosmos_semantic.interchange import dump_project, import_model
from cosmos_semantic.interchange.cube import export_cube
from cosmos_semantic.planner import Planner, QueryRequest
from cosmos_semantic.spec import Project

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
CHANGE = dt.date(2026, 7, 1)  # active_customer went from 60 to 90 days on this date
# Two predicate rules on `orders`: one over a raw column and a dimension, with a quoted string;
# one over a boolean dimension and a dimension. Each is read under NOT and next to another
# condition, so a missing pair of parentheses around the expansion changes the rows.
ORDER_RULES = [
    {
        "name": "big_or_canceled",
        "kind": "predicate",
        "owner": "sales-leadership",
        "effective_from": "2026-01-01",
        "description": "Order of 1000 or more, or canceled",
        "inputs": {"amount": "number", "state": "categorical"},
        "logic": "{amount} >= 1000 OR {state} IN ('canceled', 'it''s')",
        "applies_to": [{"model": "orders", "bind": {"amount": "amount", "state": "status"}}],
    },
    {
        "name": "discounted_or_canceled",
        "kind": "predicate",
        "owner": "sales-leadership",
        "effective_from": "2026-01-01",
        "inputs": {"discounted": "boolean", "state": "categorical"},
        "logic": "{discounted} OR {state} = 'canceled'",
        "applies_to": [
            {"model": "orders", "bind": {"discounted": "has_discount", "state": "status"}}
        ],
    },
]
RULE_METRICS = [
    # The e-commerce example's rule, under each spelling.
    {
        "name": "active_customer_count",
        "type": "simple",
        "measure": "customer_count",
        "filter": "{rule.active_customer}",
    },
    {
        "name": "inactive_customer_count",
        "type": "simple",
        "measure": "customer_count",
        "filter": "NOT {customers.active_customer}",
    },
    {
        "name": "active_customers_not_x",
        "type": "simple",
        "measure": "customer_count",
        "filter": "{active_customer} AND {segment} <> 'x'",
    },
    {
        "name": "small_open_revenue",
        "type": "simple",
        "measure": "revenue",
        "filter": "NOT {rule.big_or_canceled} AND {status} <> 'pending'",
    },
    {
        "name": "full_price_open_orders",
        "type": "simple",
        "measure": "order_count",
        "filter": "NOT {rule.discounted_or_canceled} AND {status} <> 'pending'",
    },
    {
        "name": "discounted_or_canceled_revenue",
        "type": "simple",
        "measure": "revenue",
        "filter": "{rule.discounted_or_canceled}",
    },
]
REFUSED_METRICS = [
    # A classification and a derived rule of the example: not exported yet.
    {
        "name": "large_order_revenue",
        "type": "simple",
        "measure": "revenue",
        "filter": "{rule.order_size_band} = 'Large'",
    },
    {
        "name": "net_big_orders",
        "type": "simple",
        "measure": "order_count",
        "filter": "{order_net_value} > 1000",
    },
]
REFUSALS = {
    "large_order_revenue": (
        "its filter uses the classification business rule `rule.order_size_band`; only "
        "predicate rules are exported in filters"
    ),
    "net_big_orders": (
        "its filter uses the derived business rule `order_net_value`; only predicate rules are "
        "exported in filters"
    ),
}


def with_rule_metrics(project: Project) -> Project:
    """The example without its policies (so dbt, which does not carry them, can export it
    too), with the rules and metrics above."""
    data = project.model_dump(mode="json")
    for model in data["semantic_models"]:
        model["row_filters"] = []
        for dim in model["dimensions"]:
            dim["sensitivity"] = None
    data["user_context"] = {}
    data["business_rules"] += ORDER_RULES
    data["metrics"] += RULE_METRICS + REFUSED_METRICS
    return Project.model_validate(data)


def rows(graph, connector, request: QueryRequest):
    plan = Planner(graph, connector.dialect, connector.config.schema_map).plan(request)
    out = connector.execute(plan.sql).to_pylist()
    return sorted(
        (
            tuple(round(float(v), 4) if isinstance(v, int | float) else v for v in r.values())
            for r in out
        ),
        key=str,
    )


def same(a, b):
    assert len(a) == len(b), (a, b)
    for x, y in zip(a, b, strict=True):
        for u, v in zip(x, y, strict=True):
            if isinstance(u, float):
                assert math.isclose(u, v, rel_tol=1e-6), (x, y)
            else:
                assert u == v, (x, y)


def _round_trip(project: Project, tmp_path: Path):
    exported = export_cube(project, allow_metric_loss=True)
    path = tmp_path / "cube" / "model.yml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(exported.text, encoding="utf-8")
    back = import_model("cube", path)
    # The re-imported model is a valid v1 model on its own.
    Project.model_validate(yaml.safe_load(dump_project(back.project)))
    return exported, back


def test_cube_export_writes_predicate_rules(graph, tmp_path):
    project = with_rule_metrics(graph.project)
    with pytest.raises(MetricLossError) as exc:
        export_cube(project)
    for name, reason in REFUSALS.items():
        assert f"{name}: {reason}" in str(exc.value)
    exported, back = _round_trip(project, tmp_path)
    doc = yaml.safe_load(exported.text)
    cubes = {c["name"]: c for c in doc["cubes"]}
    measures = {m["name"]: m for c in doc["cubes"] for m in c.get("measures", [])}
    # The current version (90 days), bound to the cube's column, in parentheses.
    active = "({CUBE}.last_order_at) >= CURRENT_DATE - INTERVAL '90' DAY"
    assert measures["active_customer_count"]["filters"] == [{"sql": f"({active})"}]
    assert measures["inactive_customer_count"]["filters"] == [{"sql": f"NOT ({active})"}]
    assert measures["active_customers_not_x"]["filters"] == [
        {"sql": f"({active}) AND {{CUBE}}.segment <> 'x'"}
    ]
    big = "({CUBE}.amount) >= 1000 OR ({CUBE}.status) IN ('canceled', 'it''s')"
    assert measures["small_open_revenue"]["filters"] == [
        {"sql": f"NOT ({big}) AND {{CUBE}}.status <> 'pending'"}
    ]
    discounted = "({CUBE}.discount > 0) OR ({CUBE}.status) = 'canceled'"
    assert measures["full_price_open_orders"]["filters"] == [
        {"sql": f"NOT ({discounted}) AND {{CUBE}}.status <> 'pending'"}
    ]
    for name in REFUSALS:
        assert name not in measures
    # Each rule is a segment of the cube its metrics are on.
    assert cubes["customers"]["segments"] == [
        {
            "name": "active_customer",
            "sql": active,
            "description": "Customer with a purchase in the last 90 days",
        }
    ]
    assert cubes["orders"]["segments"] == [
        {
            "name": "big_or_canceled",
            "sql": big,
            "description": "Order of 1000 or more, or canceled",
        },
        {"name": "discounted_or_canceled", "sql": discounted},
    ]
    # A warning names each exported rule and says its history is not carried.
    assert (
        exported.warnings.count(
            "business_rules.active_customer: exported with its current version (effective_from "
            "2026-07-01) as the segment `active_customer` of the cube customers and in the filter "
            "of 3 metrics (active_customer_count, inactive_customer_count, active_customers_not_x); "
            "its history (1 earlier version) is not carried: Cube applies this version to every "
            "date, where Cosmos applies the version in effect on each query's `rules_as_of`. Its "
            "logic is written as Cosmos reads rules (PostgreSQL syntax), and Cube passes it to the "
            "database as written; it reads the clock, which in Cube follows the database, not the "
            "query's `as_of`"
        )
        == 1
    )
    assert (
        "business_rules.big_or_canceled: exported with its current version (effective_from "
        "2026-01-01) as the segment `big_or_canceled` of the cube orders and in the filter of 1 "
        "metric (small_open_revenue); it has no history to carry: Cube applies"
    ) in "\n".join(exported.warnings)
    assert (
        "business_rules: not exported to Cube yet (2 in the project that no exported metric's "
        "filter reads: order_size_band, order_net_value)"
    ) in exported.warnings
    for name, reason in REFUSALS.items():
        assert f"metrics.{name}: {reason}; it is not exported to Cube" in exported.warnings
    # The segments come back as the rules, bound to the same columns.
    rules = {r.name: r for r in back.project.business_rules}
    assert set(rules) == {"active_customer", "big_or_canceled", "discounted_or_canceled"}
    rule = rules["active_customer"]
    assert rule.kind == "predicate"
    assert rule.logic == "({last_order_at}) >= CURRENT_DATE - INTERVAL '90' DAY"
    assert rule.inputs == {"last_order_at": "time"}
    assert [(b.model, b.bind) for b in rule.applies_to] == [
        ("customers", {"last_order_at": "last_order_at"})
    ]
    assert rule.description == "Customer with a purchase in the last 90 days"
    assert rules["big_or_canceled"].applies_to[0].bind == {"amount": "amount", "status": "status"}
    assert "cubes.customers.segments.active_customer: became rule `active_customer`" in "\n".join(
        back.warnings
    )


def test_cube_import_merges_one_segment_on_several_cubes(tmp_path):
    """A rule used on two cubes is one segment on each; the import reads them as one rule with
    two bindings, and a segment of the same name with other SQL is skipped with a warning."""

    def cube(name: str, sql: str) -> dict:
        return {
            "name": name,
            "sql_table": f"public.{name}",
            "dimensions": [
                {"name": "id", "sql": "{CUBE}.id", "type": "number", "primary_key": True},
                {"name": "state", "sql": "{CUBE}.state", "type": "string"},
            ],
            "segments": [{"name": "open", "sql": sql}],
        }

    path = tmp_path / "cube" / "model.yml"
    path.parent.mkdir()
    doc = {
        "cubes": [
            cube("a", "{CUBE}.state = 'open'"),
            cube("b", "{CUBE}.state = 'open'"),
            cube("c", "{CUBE}.state <> 'closed'"),
        ]
    }
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    result = import_model("cube", path)
    (rule,) = result.project.business_rules
    assert [b.model for b in rule.applies_to] == ["a", "b"]
    assert (
        "cubes.c.segments.open: a segment of another cube has this name with other SQL; skipped"
    ) in result.warnings
    compile_project(result.project)


@pytest.mark.parametrize("source", SOURCES)
def test_cube_export_predicate_rules_same_numbers(graph, tmp_path, source, request):
    """Exported to Cube and imported back, the metrics that read a predicate rule return the
    original's numbers, by a dimension too, as of today and of a date after the rule's current
    version took effect; replayed before it, Cosmos applies the earlier version, which the
    export does not carry, unless `rules_as_of` asks for the current one. The rule read back
    from the segment gives the original's numbers as a filter and as a grouping."""
    connector = request.getfixturevalue(source)
    # The export drops the model's time zone, with a warning (MetricFlow and Cube have none), so
    # the copy reads "today" in UTC (Planner.now). Compare it with the original without one either:
    # with it, the two disagree every day between midnight UTC and midnight in that zone.
    original = compile_project(
        with_rule_metrics(graph.project).model_copy(update={"timezone": None})
    )
    _, back = _round_trip(original.project, tmp_path)
    other = compile_project(back.project)
    today = dt.date.today()
    before = CHANGE - dt.timedelta(days=10)
    dates = [{}, {"as_of": today}, {"as_of": CHANGE + dt.timedelta(days=10)}]
    dates.append({"as_of": before, "rules_as_of": CHANGE})
    queries = [
        QueryRequest(metrics=["active_customer_count", "inactive_customer_count"]),
        QueryRequest(metrics=["active_customer_count"], dimensions=["customers.segment"]),
        QueryRequest(metrics=["active_customers_not_x"], dimensions=["customers.region"]),
        QueryRequest(metrics=["small_open_revenue", "full_price_open_orders"]),
        QueryRequest(
            metrics=["small_open_revenue", "discounted_or_canceled_revenue"],
            dimensions=["orders.status"],
        ),
    ]
    for query in queries:
        for when in dates:
            replay = query.model_copy(update=when)
            same(rows(original, connector, replay), rows(other, connector, replay))
    # Before the change, Cosmos applies the 60-day version; the export has only the 90-day one.
    old = QueryRequest(metrics=["active_customer_count"], as_of=before)
    assert rows(original, connector, old) != rows(other, connector, old)
    # The rules read back from the segments, as a filter and as a grouping.
    for query in (
        QueryRequest(metrics=["customer_count"], filters=["{rule.active_customer}"]),
        QueryRequest(metrics=["customer_count"], dimensions=["customers.active_customer"]),
        QueryRequest(metrics=["revenue"], filters=["NOT {rule.big_or_canceled}"]),
        QueryRequest(metrics=["order_count"], dimensions=["orders.discounted_or_canceled"]),
    ):
        same(rows(original, connector, query), rows(other, connector, query))


def test_cube_export_predicate_rules_hand_written_sql(graph, tmp_path, duckdb_connector):
    """The re-imported metrics against hand-written SQL on DuckDB."""
    _, back = _round_trip(with_rule_metrics(graph.project), tmp_path)
    other = compile_project(back.project)
    # The copy has no time zone, so the engine's "today" is the UTC date (Planner.now).
    today = dt.datetime.now(dt.UTC).date()
    want = duckdb_connector.execute(
        "SELECT COUNT(DISTINCT customer_id) AS n FROM public.customers "
        f"WHERE last_order_at >= DATE '{today}' - INTERVAL 90 DAY"
    ).to_pylist()[0]["n"]
    got = rows(other, duckdb_connector, QueryRequest(metrics=["active_customer_count"]))
    assert got == [(float(want),)]
    assert want > 0
    # A metric filter restricts the measure, not the groups: every status is a row.
    sql = (
        "SELECT status, SUM(CASE WHEN NOT (amount >= 1000 OR status IN ('canceled', 'it''s')) "
        "AND status <> 'pending' THEN amount END) AS v FROM public.orders GROUP BY status"
    )
    want = sorted(
        (r["status"], None if r["v"] is None else round(float(r["v"]), 4))
        for r in duckdb_connector.execute(sql).to_pylist()
    )
    request = QueryRequest(metrics=["small_open_revenue"], dimensions=["orders.status"])
    assert rows(other, duckdb_connector, request) == want
    assert [v for _, v in want if v is not None]
