"""dbt export of metrics whose filter reads a predicate business rule (DEC-93): the filter
carries the rule's current version with each input as the ``Dimension()`` it is bound to, in
parentheses, and `cosmos import dbt` reads it back with the same numbers as the original on
every database available. Classification and derived rules, inputs bound to a column that is
not a dimension, and time inputs that MetricFlow's day truncation could change stay refused."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
import yaml

from cosmos_semantic.compiler import compile_project
from cosmos_semantic.errors import MetricLossError
from cosmos_semantic.interchange import dump_project, import_model
from cosmos_semantic.interchange.dbt import _day_safe, export_dbt
from cosmos_semantic.planner import QueryRequest
from cosmos_semantic.spec import Project

from .test_cube_export import CHANGE, REFUSALS, SOURCES, rows, same, with_rule_metrics

DBT_METRICS = [
    # A filter on another model's rule: MetricFlow reaches it through the entity.
    {
        "name": "active_customer_revenue",
        "type": "simple",
        "measure": "revenue",
        "filter": "{rule.active_customer} AND {status} = 'completed'",
    },
    {
        "name": "active_customer_aov",
        "type": "ratio",
        "numerator": "revenue",
        "denominator": "order_count",
        "filter": "{rule.active_customer}",
    },
]
DBT_REFUSALS = {
    **REFUSALS,
    "small_open_revenue": (
        "its filter uses the business rule `rule.big_or_canceled`, whose input `amount` is "
        "bound to `amount`, not a dimension of `orders` that MetricFlow can filter by"
    ),
}


def _project(project: Project) -> Project:
    data = with_rule_metrics(project).model_dump(mode="json")
    data["metrics"] += DBT_METRICS
    return Project.model_validate(data)


def _round_trip(project: Project, tmp_path: Path):
    exported = export_dbt(project, allow_metric_loss=True)
    path = tmp_path / "dbt" / "semantic_models.yml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(exported.text, encoding="utf-8")
    back = import_model("dbt", path, schema="public")
    Project.model_validate(yaml.safe_load(dump_project(back.project)))
    return exported, back


def test_dbt_export_writes_predicate_rules(graph, tmp_path):
    project = _project(graph.project)
    with pytest.raises(MetricLossError) as exc:
        export_dbt(project)
    for name, reason in DBT_REFUSALS.items():
        assert f"{name}: {reason}" in str(exc.value)
    exported, back = _round_trip(project, tmp_path)
    doc = yaml.safe_load(exported.text)
    metrics = {m["name"]: m for m in doc["metrics"]}
    # The current version (90 days); the time input read by day, which keeps `>=` exact.
    active = (
        "({{ Dimension('customer__last_order_at').grain('day') }}) >= CURRENT_DATE - "
        "INTERVAL '90' DAY"
    )
    assert metrics["active_customer_count"]["filter"] == f"({active})"
    assert metrics["inactive_customer_count"]["filter"] == f"NOT ({active})"
    assert metrics["active_customers_not_x"]["filter"] == (
        f"({active}) AND {{{{ Dimension('customer__segment') }}}} <> 'x'"
    )
    assert metrics["active_customer_revenue"]["filter"] == (
        f"({active}) AND {{{{ Dimension('order__status') }}}} = 'completed'"
    )
    assert metrics["active_customer_aov"]["filter"] == f"({active})"
    assert metrics["full_price_open_orders"]["filter"] == (
        "NOT (({{ Dimension('order__has_discount') }}) OR ({{ Dimension('order__status') }}) = "
        "'canceled') AND {{ Dimension('order__status') }} <> 'pending'"
    )
    for name in DBT_REFUSALS:
        assert name not in metrics
        assert f"metrics.{name}: {DBT_REFUSALS[name]}; it is not exported to dbt" in (
            exported.warnings
        )
    assert (
        "business_rules.active_customer: exported with its current version (effective_from "
        "2026-07-01) in the filter of 5 metrics (active_customer_count, inactive_customer_count, "
        "active_customers_not_x, active_customer_revenue, active_customer_aov); its history (1 "
        "earlier version) is not carried: dbt applies this version to every date, where Cosmos "
        "applies the version in effect on each query's `rules_as_of`. Its logic is written as "
        "Cosmos reads rules (PostgreSQL syntax), and dbt passes it to the database as written; "
        "it reads the clock, which in dbt follows the database, not the query's `as_of`"
    ) in exported.warnings
    assert (
        "business_rules: not exported to dbt yet (3 in the project that no exported metric's "
        "filter reads: order_size_band, order_net_value, big_or_canceled)"
    ) in exported.warnings
    # The filters come back over the bound dimensions; dbt has no rules to bring back.
    back_metrics = {m.name: m for m in back.project.metrics}
    assert back_metrics["active_customer_count"].filter == (
        "(({customers.last_order_at}) >= CURRENT_DATE - INTERVAL '90' DAY)"
    )
    assert back.project.business_rules == []


@pytest.mark.parametrize(
    "logic,safe",
    [
        ("{t} >= CURRENT_DATE - INTERVAL '90' DAY", True),
        ("{t} < CURRENT_DATE + INTERVAL '1 month'", True),
        ("CURRENT_DATE - INTERVAL '7' DAY <= {t} AND {t} < CURRENT_DATE", True),
        ("({t}) >= DATE '2026-01-01' AND {x} = 'a'", True),
        ("{t} > CURRENT_DATE - INTERVAL '90' DAY", False),
        ("{t} <= CURRENT_DATE", False),
        ("{t} = CURRENT_DATE", False),
        ("{t} BETWEEN DATE '2026-01-01' AND DATE '2026-02-01'", False),
        ("{t} >= CURRENT_TIMESTAMP - INTERVAL '1' DAY", False),
        ("{t} >= CURRENT_DATE - INTERVAL '6' HOUR", False),
        ("{t} >= {x}", False),
        ("CAST({t} AS DATE) >= CURRENT_DATE", False),
        ("{x} = 'a'", False),
    ],
)
def test_dbt_day_truncation_is_exact_only_where_proven(logic, safe):
    assert _day_safe(logic, "t") is safe


def test_dbt_export_refuses_a_time_input_that_truncation_changes(graph):
    data = _project(graph.project).model_dump(mode="json")
    rule = next(r for r in data["business_rules"] if r["name"] == "active_customer")
    rule["logic"] = "{last_purchase} > CURRENT_DATE - INTERVAL '90' DAY"
    with pytest.raises(MetricLossError) as exc:
        export_dbt(Project.model_validate(data))
    assert (
        "active_customer_count: its filter uses the business rule `rule.active_customer`, whose "
        "input `last_purchase` reads the time dimension `last_order_at`, which MetricFlow "
        "compares truncated to the day"
    ) in str(exc.value)


@pytest.mark.parametrize("source", SOURCES)
def test_dbt_export_predicate_rules_same_numbers(graph, tmp_path, source, request):
    """Exported to dbt and imported back, the metrics that read a predicate rule return the
    original's numbers, by a dimension too, as of today and of a date after the rule's current
    version took effect; before it, only with `rules_as_of` at the current version."""
    connector = request.getfixturevalue(source)
    # The export drops the model's time zone, with a warning (MetricFlow and Cube have none), so
    # the copy reads "today" in UTC (Planner.now). Compare it with the original without one either:
    # with it, the two disagree every day between midnight UTC and midnight in that zone.
    original = compile_project(_project(graph.project).model_copy(update={"timezone": None}))
    _, back = _round_trip(original.project, tmp_path)
    other = compile_project(back.project)
    before = CHANGE - dt.timedelta(days=10)
    dates = [{}, {"as_of": dt.date.today()}, {"as_of": CHANGE + dt.timedelta(days=10)}]
    dates.append({"as_of": before, "rules_as_of": CHANGE})
    queries = [
        QueryRequest(metrics=["active_customer_count", "inactive_customer_count"]),
        QueryRequest(metrics=["active_customer_count"], dimensions=["customers.segment"]),
        QueryRequest(metrics=["active_customers_not_x"], dimensions=["customers.region"]),
        QueryRequest(metrics=["active_customer_revenue"], dimensions=["orders.status"]),
        QueryRequest(metrics=["active_customer_aov"], dimensions=["customers.segment"]),
        QueryRequest(
            metrics=["full_price_open_orders", "discounted_or_canceled_revenue"],
            dimensions=["orders.status"],
        ),
    ]
    for query in queries:
        for when in dates:
            replay = query.model_copy(update=when)
            same(rows(original, connector, replay), rows(other, connector, replay))
    old = QueryRequest(metrics=["active_customer_count"], as_of=before)
    assert rows(original, connector, old) != rows(other, connector, old)


def test_dbt_export_predicate_rules_hand_written_sql(graph, tmp_path, duckdb_connector):
    """The re-imported metrics against hand-written SQL on DuckDB."""
    _, back = _round_trip(_project(graph.project), tmp_path)
    other = compile_project(back.project)
    # The copy has no time zone, so the engine's "today" is the UTC date (Planner.now).
    today = dt.datetime.now(dt.UTC).date()
    sql = (
        f"SELECT o.status, SUM(CASE WHEN c.last_order_at >= DATE '{today}' - INTERVAL 90 DAY "
        "AND o.status = 'completed' THEN o.amount END) AS v FROM public.orders o "
        "LEFT JOIN public.customers c ON o.customer_id = c.customer_id GROUP BY o.status"
    )
    want = sorted(
        (r["status"], None if r["v"] is None else round(float(r["v"]), 4))
        for r in duckdb_connector.execute(sql).to_pylist()
    )
    request = QueryRequest(metrics=["active_customer_revenue"], dimensions=["orders.status"])
    assert rows(other, duckdb_connector, request) == want
    assert [v for _, v in want if v is not None]
    sql = (
        "SELECT COUNT(CASE WHEN NOT (discount > 0 OR status = 'canceled') AND status <> "
        "'pending' THEN 1 END) AS n FROM public.orders"
    )
    want = duckdb_connector.execute(sql).to_pylist()[0]["n"]
    request = QueryRequest(metrics=["full_price_open_orders"])
    assert rows(other, duckdb_connector, request) == [(float(want),)]
    assert want > 0


def test_dbt_export_refuses_a_rule_that_reads_a_bare_column(graph):
    """A rule whose logic reads a column directly, not through an input, would be resolved by
    MetricFlow against its own query: refused, with the column named."""
    data = _project(graph.project).model_dump(mode="json")
    data["business_rules"].append(
        {
            "name": "big_completed",
            "kind": "predicate",
            "owner": "sales-leadership",
            "effective_from": "2026-01-01",
            "inputs": {"s": "categorical"},
            "logic": "{s} = 'completed' AND amount > 100",
            "applies_to": [{"model": "orders", "bind": {"s": "status"}}],
        }
    )
    data["metrics"].append(
        {
            "name": "big_completed_orders",
            "type": "simple",
            "measure": "order_count",
            "filter": "{rule.big_completed}",
        }
    )
    project = Project.model_validate(data)
    reason = (
        "its filter uses the business rule `rule.big_completed`, whose logic reads the column "
        "`amount` directly; MetricFlow would resolve a bare column against its own query, so "
        "only inputs bound to dimensions are exported"
    )
    with pytest.raises(MetricLossError) as exc:
        export_dbt(project)
    assert f"big_completed_orders: {reason}" in str(exc.value)
    result = export_dbt(project, allow_metric_loss=True)
    assert f"metrics.big_completed_orders: {reason}; it is not exported to dbt" in result.warnings
    exported = {m["name"] for m in yaml.safe_load(result.text)["metrics"]}
    assert "big_completed_orders" not in exported


@pytest.mark.parametrize("logic", ["{s} = 'completed' AND __in_zzz > 1", "\"__in_s\" = 'x'"])
def test_dbt_export_refuses_a_column_that_looks_like_an_input(graph, logic):
    """A real column named like the export's input marker, bare or quoted, cannot pass for an
    input: logic that already contains `__in_` is refused."""
    data = _project(graph.project).model_dump(mode="json")
    data["business_rules"].append(
        {
            "name": "marked",
            "kind": "predicate",
            "owner": "sales-leadership",
            "effective_from": "2026-01-01",
            "inputs": {"s": "categorical"},
            "logic": logic,
            "applies_to": [{"model": "orders", "bind": {"s": "status"}}],
        }
    )
    data["metrics"].append(
        {
            "name": "marked_orders",
            "type": "simple",
            "measure": "order_count",
            "filter": "{rule.marked}",
        }
    )
    result = export_dbt(Project.model_validate(data), allow_metric_loss=True)
    assert (
        "metrics.marked_orders: its filter uses the business rule `rule.marked`, whose logic "
        "contains `__in_`, the prefix the export uses to tell its inputs from columns; it is not "
        "exported to dbt"
    ) in result.warnings
    assert "marked_orders" not in {m["name"] for m in yaml.safe_load(result.text)["metrics"]}


def test_dbt_bare_columns_keeps_only_declared_unquoted_markers():
    from cosmos_semantic.interchange.dbt import _bare_columns

    assert _bare_columns("{s} = 'a'", {"s"}) == []
    assert _bare_columns("\"__in_s\" = 'a'", {"s"}) == ['"__in_s"']
    assert _bare_columns("__in_zzz > 1 AND {s} = 'a'", {"s"}) == ["__in_zzz"]
    assert _bare_columns("t.__in_s = 1", {"s"}) == ["t.__in_s"]


def test_export_warns_when_the_current_version_starts_after_today(graph):
    """A current version that takes effect after today: Cosmos answers today with the earlier
    version, the export writes the future one, and the warning says so."""
    data = _project(graph.project).model_dump(mode="json")
    rule = next(r for r in data["business_rules"] if r["name"] == "active_customer")
    future = dt.date.today() + dt.timedelta(days=30)
    rule["effective_from"] = future.isoformat()
    warnings = export_dbt(Project.model_validate(data), allow_metric_loss=True).warnings
    (note,) = [w for w in warnings if w.startswith("business_rules.active_customer:")]
    assert (
        f"Its current version takes effect on {future}, after today: today's Cosmos answers "
        "still use the earlier version, while the export writes the future one"
    ) in note
    current = export_dbt(_project(graph.project), allow_metric_loss=True).warnings
    assert not any("after today" in w for w in current)


# A metric's display `format` (DEC-162, DEC-180) has no dbt field: it is written as
# `config.meta.format`, beside the owner, and `cosmos import dbt` reads it back.
DBT_FORMATS = {
    "average_order_value": {"type": "currency", "currency": "BRL", "decimals": 2},
    "completed_revenue": {"type": "currency", "currency": "USD"},
    "discount_rate": {"type": "percent", "decimals": 1},
    "revenue_rolling_7_days": {"type": "integer"},
    "revenue_mom_growth": {"type": "percent"},
}


def _with_formats(project: Project) -> Project:
    data = project.model_dump(mode="json")
    for metric in data["metrics"]:
        if metric["name"] in DBT_FORMATS:
            metric["format"] = DBT_FORMATS[metric["name"]]
    return Project.model_validate(data)


def _dbt_metrics(text: str) -> dict[str, dict]:
    return {m["name"]: m for m in yaml.safe_load(text)["metrics"]}


def test_dbt_export_writes_the_format_in_meta(graph):
    plain = export_dbt(graph.project, allow_metric_loss=True, allow_policy_loss=True)
    formatted = export_dbt(
        _with_formats(graph.project), allow_metric_loss=True, allow_policy_loss=True
    )
    before, after = _dbt_metrics(plain.text), _dbt_metrics(formatted.text)
    assert before.keys() == after.keys()
    assert DBT_FORMATS.keys() <= after.keys()
    for name, item in after.items():
        meta = (item.get("config") or {}).get("meta") or {}
        assert meta.get("format") == DBT_FORMATS.get(name), name
        # The owner stays beside it; nothing else changes.
        old_meta = (before[name].get("config") or {}).get("meta") or {}
        assert {k: v for k, v in meta.items() if k != "format"} == old_meta, name
        rest = {k: v for k, v in item.items() if k != "config"}
        assert rest == {k: v for k, v in before[name].items() if k != "config"}, name
    assert formatted.warnings == plain.warnings


def test_dbt_round_trip_keeps_the_format(graph, tmp_path):
    project = _with_formats(graph.project)
    exported = export_dbt(project, allow_metric_loss=True, allow_policy_loss=True)
    path = tmp_path / "dbt" / "semantic_models.yml"
    path.parent.mkdir()
    path.write_text(exported.text, encoding="utf-8")
    back = import_model("dbt", path, schema="public")
    Project.model_validate(yaml.safe_load(dump_project(back.project)))
    assert not any("format" in w for w in back.warnings)
    got = {m.name: m.format.metadata() for m in back.project.metrics if m.format}
    assert got == DBT_FORMATS


def test_dbt_import_skips_an_invalid_format(tmp_path):
    path = tmp_path / "dbt" / "semantic_models.yml"
    path.parent.mkdir()
    doc = {
        "semantic_models": [
            {
                "name": "orders",
                "model": "ref('orders')",
                "entities": [{"name": "order", "type": "primary", "expr": "order_id"}],
                "measures": [{"name": "revenue", "agg": "sum", "expr": "amount"}],
            }
        ],
        "metrics": [
            {
                "name": "total_revenue",
                "label": "Revenue",
                "type": "simple",
                "type_params": {"measure": "revenue"},
                "config": {"meta": {"owner": "finance", "format": {"type": "money"}}},
            },
            {
                "name": "revenue_brl",
                "label": "Revenue (BRL)",
                "type": "simple",
                "type_params": {"measure": "revenue"},
                "config": {"meta": {"format": {"type": "currency", "currency": "BRL"}}},
            },
        ],
    }
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    back = import_model("dbt", path, schema="public")
    metrics = {m.name: m for m in back.project.metrics}
    assert metrics["total_revenue"].format is None
    assert metrics["total_revenue"].owner == "finance"
    assert metrics["revenue_brl"].format.metadata() == {"type": "currency", "currency": "BRL"}
    assert any(
        w.startswith("metrics.total_revenue: `meta.format` is not a valid display format")
        for w in back.warnings
    )
