"""Shares of the total (DEC-79): a ratio whose denominator ignores the request's grouping.

The numbers are checked against hand-written SQL here and in reference cases A90 to A93; the
SQL of every existing reference request is pinned in ``test_fill_periods.py``."""

from __future__ import annotations

import pytest
import sqlglot
import yaml

from cosmos_semantic.compiler import compile_project
from cosmos_semantic.errors import ModelError, QueryError
from cosmos_semantic.evidence import EvidenceBuilder
from cosmos_semantic.planner import Planner, Principal, QueryRequest
from cosmos_semantic.service import _change_shape
from cosmos_semantic.spec import Project, RatioMetric

DIALECTS = [
    "duckdb",
    "postgres",
    "tsql",
    "mysql",
    "oracle",
    "databricks",
    "snowflake",
    "bigquery",
    "trino",
]
MOUNTAIN = Principal(user={"region": "Mountain"})
BY_SEGMENT = QueryRequest(metrics=["revenue_share", "revenue"], dimensions=["customers.segment"])

# Each segment's share of the revenue a Mountain user sees: the row filter on `customers`
# restricts both sides.
WITHIN_ROW_FILTER = """
SELECT c.segment AS customers__segment,
       CAST(SUM(o.amount) AS DOUBLE) / NULLIF((
         SELECT SUM(o2.amount)
         FROM public.orders o2 LEFT JOIN public.customers c2 ON c2.customer_id = o2.customer_id
         WHERE c2.region = 'Mountain'
       ), 0) AS revenue_share,
       SUM(o.amount) AS revenue
FROM public.orders o LEFT JOIN public.customers c ON c.customer_id = o.customer_id
WHERE c.region = 'Mountain'
GROUP BY c.segment
"""
# The same numerators over the revenue of every region: what a denominator that escaped the
# row filter would return.
OVER_EVERY_REGION = """
SELECT c.segment AS customers__segment,
       CAST(SUM(o.amount) AS DOUBLE) / NULLIF((SELECT SUM(amount) FROM public.orders), 0)
         AS revenue_share
FROM public.orders o LEFT JOIN public.customers c ON c.customer_id = o.customer_id
WHERE c.region = 'Mountain'
GROUP BY c.segment
"""


def _by_segment(rows):
    return {r["customers__segment"]: r for r in rows}


def test_the_row_filter_restricts_the_denominator(graph, duckdb_connector):
    """A region-restricted user gets each segment's share of what they can see, as the
    hand-written SQL computes it; the shares add up to 1, never to the user's part of the
    whole company's revenue."""
    compiled = Planner(graph, "duckdb").plan(BY_SEGMENT, MOUNTAIN)
    got = _by_segment(duckdb_connector.execute(compiled.sql).to_pylist())
    want = _by_segment(duckdb_connector.execute(WITHIN_ROW_FILTER).to_pylist())
    assert len(got) >= 2 and got.keys() == want.keys()
    for key, row in want.items():
        assert got[key]["revenue_share"] == pytest.approx(row["revenue_share"], rel=1e-9)
        assert got[key]["revenue"] == pytest.approx(row["revenue"], rel=1e-9)
    assert sum(r["revenue_share"] for r in got.values()) == pytest.approx(1.0, rel=1e-9)
    leaked = _by_segment(duckdb_connector.execute(OVER_EVERY_REGION).to_pylist())
    assert sum(r["revenue_share"] for r in leaked.values()) < 0.9
    # The row filter is applied in the denominator's own CTE.
    applied = {(f["name"], f["applied_in"]) for f in compiled.trace.row_filters}
    assert {("by_region", "orders_agg"), ("by_region", "orders_agg_total")} <= applied


def test_the_request_filters_restrict_both_sides(graph, duckdb_connector):
    request = QueryRequest(
        metrics=["revenue_share"],
        dimensions=["orders.status"],
        filters=["{orders.has_discount}"],
    )
    rows = duckdb_connector.execute(Planner(graph, "duckdb").plan(request).sql).to_pylist()
    want = duckdb_connector.execute(
        "SELECT status, CAST(SUM(amount) AS DOUBLE) / (SELECT SUM(amount) FROM public.orders "
        "WHERE discount > 0) AS share FROM public.orders WHERE discount > 0 GROUP BY status"
    ).to_pylist()
    assert {r["orders__status"]: r["revenue_share"] for r in rows} == pytest.approx(
        {r["status"]: r["share"] for r in want}, rel=1e-9
    )
    assert sum(r["revenue_share"] for r in rows) == pytest.approx(1.0, rel=1e-9)


def test_without_dimensions_the_share_is_the_whole(graph, duckdb_connector):
    rows = duckdb_connector.execute(
        Planner(graph, "duckdb").plan(QueryRequest(metrics=["revenue_share"])).sql
    ).to_pylist()
    assert rows == [{"revenue_share": pytest.approx(1.0, rel=1e-12)}]


@pytest.mark.parametrize("dialect", DIALECTS)
def test_every_dialect_plans_one_total_cross_joined(graph, dialect):
    request = QueryRequest(
        metrics=["revenue_share", "payment_count"],
        dimensions=["customers.segment", "orders.ordered_at__month"],
    )
    sql = Planner(graph, dialect).plan(request, MOUNTAIN).sql
    tree = sqlglot.parse_one(sql, read=dialect)
    totals = [c for c in tree.find_all(sqlglot.exp.CTE) if c.alias == "orders_agg_total"]
    assert len(totals) == 1 and totals[0].this.args.get("group") is None
    assert "CROSS JOIN orders_agg_total" in sql
    assert "NULLIF(orders_agg_total.revenue, 0)" in sql


def test_a_ratio_without_the_option_is_unchanged(graph):
    """No CTE of totals, and the dump (so the model hash) has no new key."""
    sql = Planner(graph, "duckdb").plan(QueryRequest(metrics=["average_order_value"])).sql
    assert "_agg_total" not in sql and "CROSS JOIN" not in sql
    ratio = RatioMetric(type="ratio", name="r", numerator="revenue", denominator="order_count")
    assert "denominator_over" not in ratio.model_dump()
    assert graph.metrics["revenue_share"].model_dump()["denominator_over"] == "all"


def test_the_evidence_names_the_dimensions_the_denominator_ignores(graph, duckdb_connector):
    compiled = Planner(graph, "duckdb").plan(BY_SEGMENT, MOUNTAIN)
    envelope = EvidenceBuilder(graph).build(
        request=BY_SEGMENT,
        compiled=compiled,
        principal=MOUNTAIN,
        data_source="demo",
        table=duckdb_connector.execute(compiled.sql),
    )
    share, revenue = envelope["metrics"]
    assert share["denominator_over"] == {"over": "all", "ignores": ["customers.segment"]}
    assert share["formula"] == "(SUM(orders.amount)) / (SUM(orders.amount) over all groups)"
    assert "denominator_over" not in revenue
    assert any(
        c.startswith("`revenue_share` is a share of the total") and "`customers.segment`" in c
        for c in envelope["caveats"]
    )


REFUSED = [
    (
        QueryRequest(
            metrics=["revenue_share"],
            dimensions=["orders.status"],
            metric_filters=["{revenue_share} > 0.1"],
        ),
        "metric_filters do not combine with shares yet",
    ),
    (
        QueryRequest(
            metrics=["revenue_share"],
            dimensions=["orders.ordered_at__day"],
            filters=[
                "{orders.ordered_at} >= CURRENT_DATE - INTERVAL '7' DAY",
                "{orders.ordered_at} < CURRENT_DATE",
            ],
            fill_periods=True,
        ),
        "fill_periods does not combine with shares yet",
    ),
    (
        QueryRequest(
            metrics=["revenue_share", "revenue_rolling_7_days"],
            dimensions=["orders.ordered_at__day"],
        ),
        "cannot be requested with cumulative metrics yet",
    ),
    (
        QueryRequest(
            metrics=["revenue_share", "revenue_prev_month"],
            dimensions=["orders.ordered_at__month"],
        ),
        "metrics that read an input at an earlier period",
    ),
    (
        QueryRequest(metrics=["revenue_share"], dimensions=["products.category"]),
        "through a one-to-many bridge",
    ),
]


@pytest.mark.parametrize(("request_", "reason"), REFUSED)
def test_the_first_slice_refuses_what_it_does_not_cover(graph, request_, reason):
    with pytest.raises(QueryError, match=reason):
        Planner(graph, "duckdb").plan(request_)


def _with_metrics(graph, *metrics) -> Project:
    data = graph.project.model_dump(mode="json")
    data["metrics"] += list(metrics)
    return Project.model_validate(yaml.safe_load(yaml.safe_dump(data)))


def test_validation_refuses_a_share_inside_another_metric(graph):
    project = _with_metrics(
        graph, {"name": "double_share", "type": "derived", "expr": "{revenue_share} * 2"}
    )
    with pytest.raises(ModelError, match="a share cannot be part of another metric yet"):
        compile_project(project)
    loose = compile_project(project, strict=False)
    with pytest.raises(QueryError, match="a share cannot be part of another metric yet"):
        Planner(loose, "duckdb").plan(QueryRequest(metrics=["double_share"]))


def test_validation_refuses_a_share_of_a_derived_metric(graph):
    share = {
        "name": "net_share",
        "type": "ratio",
        "numerator": "net_revenue",
        "denominator": "net_revenue",
        "denominator_over": "all",
    }
    with pytest.raises(ModelError, match="uses the derived metric `net_revenue`"):
        compile_project(_with_metrics(graph, share))


def test_a_share_of_ratios(graph, duckdb_connector):
    """A ratio input: each status's average order value over the overall average."""
    project = _with_metrics(
        graph,
        {
            "name": "aov_index",
            "type": "ratio",
            "numerator": "average_order_value",
            "denominator": "average_order_value",
            "denominator_over": "all",
        },
    )
    request = QueryRequest(metrics=["aov_index"], dimensions=["orders.status"])
    rows = duckdb_connector.execute(
        Planner(compile_project(project), "duckdb").plan(request).sql
    ).to_pylist()
    want = duckdb_connector.execute(
        "SELECT status, (CAST(SUM(amount) AS DOUBLE) / COUNT(*)) / (SELECT CAST(SUM(amount) AS "
        "DOUBLE) / COUNT(*) FROM public.orders) AS idx FROM public.orders GROUP BY status"
    ).to_pylist()
    assert {r["orders__status"]: r["aov_index"] for r in rows} == pytest.approx(
        {r["status"]: r["idx"] for r in want}, rel=1e-9
    )


def test_explain_change_does_not_split_a_share(graph):
    assert "share of the total" in _change_shape(graph, "revenue_share")
