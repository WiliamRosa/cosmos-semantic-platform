"""`explain_change` for ratios and averages (DEC-84): the change split per value into a rate
effect and a mix effect, the midpoint shift-share, over MCP and REST.

The reference cases are the average order value (a ratio of `sum` over `count`) and the
average quantity per item line (an `avg` measure) by region in two whole months, checked
against hand-written SQL and an independent computation of the decomposition, on every
database that is configured (DuckDB always; the others when their environment variables are
set), with a region present in only one of the months."""

from __future__ import annotations

import datetime as dt
from fractions import Fraction

import pytest

from cosmos_semantic.compiler import compile_project
from cosmos_semantic.expressions import remap_sql
from cosmos_semantic.service import ChangeRequest
from cosmos_semantic.spec import Project
from tests.test_explain_change import (
    AFTER,
    BEFORE,
    MIDWEST,
    ONLY_AFTER,
    ONLY_AFTER_SQL,
    REGION_KNOWN,
    SOURCES,
    _clients,
    _service,
    both,
    call,
    rest,
)


@pytest.fixture(scope="module")
def ratio_graph(graph):
    """The e-commerce model without the region row filter, with the parts of `avg_quantity`
    (its `sum` already exists as `items_sold`; `quantity_lines` counts the non-null
    quantities) and ratios this slice refuses."""
    data = graph.project.model_dump(mode="json")
    for model in data["semantic_models"]:
        model["row_filters"] = []
        if model["name"] == "order_items":
            model["measures"].append({"name": "quantity_lines", "agg": "count", "expr": "quantity"})
    data["metrics"] += [
        {
            "name": "completed_order_value",
            "type": "ratio",
            "numerator": "revenue",
            "denominator": "order_count",
            "filter": "{status} = 'completed'",
        },
        {
            "name": "paid_share",
            "type": "ratio",
            "numerator": "paid_value",
            "denominator": "revenue",
        },
        {
            "name": "orders_per_buyer_ratio",
            "type": "ratio",
            "numerator": "order_count",
            "denominator": "buyers",
        },
        {
            "name": "completed_avg_quantity",
            "type": "simple",
            "measure": "avg_quantity",
            "filter": "{orders.status} = 'completed'",
        },
    ]
    return compile_project(Project.model_validate(data))


@pytest.fixture(scope="module")
def ratio_clients(ratio_graph, duckdb_connector):
    return _clients(ratio_graph, duckdb_connector)


@pytest.fixture(scope="module")
def filtered_clients(graph, duckdb_connector):
    return _clients(graph, duckdb_connector)


# Numerator and denominator by region, written by hand, per case.
CASES = {
    "average_order_value": {
        "select": "SUM(o.amount) AS n, COUNT(*) AS d",
        "from": "public.orders o",
        "time_dimension": None,
    },
    "avg_quantity": {
        "select": "SUM(i.quantity) AS n, COUNT(i.quantity) AS d",
        "from": "public.order_items i JOIN public.orders o ON o.order_id = i.order_id",
        "time_dimension": "orders.ordered_at",
    },
}


def hand_written(connector, case: str, period: dict[str, str], extra: str = "") -> dict:
    """Numerator and denominator by region in a period, written by hand: the days as DATE
    literals (a text literal on SQL Server), and no `AS` before a table alias."""

    def day(value: str) -> str:
        return f"'{value}'" if connector.dialect == "tsql" else f"DATE '{value}'"

    end = (dt.date.fromisoformat(period["end"]) + dt.timedelta(days=1)).isoformat()
    extra = extra.format(after_start=day(AFTER["start"]))
    sql = (
        f"SELECT c.region, {CASES[case]['select']} FROM {CASES[case]['from']} "
        "LEFT JOIN public.customers c ON o.customer_id = c.customer_id "
        f"WHERE o.ordered_at >= {day(period['start'])} AND o.ordered_at < {day(end)} {extra} "
        "GROUP BY c.region"
    )
    sql = remap_sql(sql, connector.dialect, connector.config.schema_map)
    rows = (tuple(r.values()) for r in connector.execute(sql).to_pylist())
    return {region: (Fraction(float(n)), Fraction(int(d))) for region, n, d in rows}


def expected_effects(before: dict, after: dict) -> dict:
    """The midpoint shift-share, computed independently of the service: per region, its part
    of the metric in each period (``n / D``), and the rate and mix effects. A region present
    in one period only is all mix."""
    totals = [sum(d for _n, d in side.values()) for side in (before, after)]
    out = {}
    for region in set(before) | set(after):
        (n0, d0), (n1, d1) = before.get(region, (0, 0)), after.get(region, (0, 0))
        s0, s1 = d0 / totals[0], d1 / totals[1]
        c0, c1 = n0 / totals[0], n1 / totals[1]
        if d0 and d1:
            r0, r1 = n0 / d0, n1 / d1
            rate, mix = (s0 + s1) / 2 * (r1 - r0), (r0 + r1) / 2 * (s1 - s0)
        else:
            rate, mix = 0, c1 - c0
        out[region] = {
            "before": c0,
            "after": c1,
            "rate": rate,
            "mix": mix,
            "share_before": s0,
            "share_after": s1,
            "rate_before": n0 / d0 if d0 else None,
            "rate_after": n1 / d1 if d1 else None,
        }
    return out


def _close(value, expected) -> None:
    if expected is None:
        assert value is None
    else:
        assert value == pytest.approx(float(expected), rel=1e-9, abs=1e-9)


@pytest.mark.parametrize("case", sorted(CASES))
@pytest.mark.parametrize("source", SOURCES)
def test_rate_and_mix_match_hand_written_sql(source, case, ratio_graph, request):
    connector = request.getfixturevalue(source)
    service = _service(ratio_graph, connector)
    before = hand_written(connector, case, BEFORE, ONLY_AFTER_SQL)
    after = hand_written(connector, case, AFTER, ONLY_AFTER_SQL)
    assert "West" not in before and "West" in after  # a region present in one month only
    expected = expected_effects(before, after)
    result = service.explain_change(
        ChangeRequest(
            metric=case,
            before=BEFORE,
            after=AFTER,
            dimensions=["customers.region"],
            filters=[ONLY_AFTER],
            time_dimension=CASES[case]["time_dimension"],
        ),
        MIDWEST,
    )

    parts = {"average_order_value": ("revenue", "order_count")}
    parts["avg_quantity"] = ("items_sold", "quantity_lines")
    assert result["decomposition"] == {
        "kind": "ratio" if case == "average_order_value" else "average",
        "method": "midpoint_shift_share",
        "numerator": parts[case][0],
        "denominator": parts[case][1],
    }
    # The periods' values are the metric as `query` returns it: the hand-written N / D.
    for side, period in (("before", before), ("after", after)):
        n = sum(v[0] for v in period.values())
        d = sum(v[1] for v in period.values())
        _close(result[side]["value"], n / d)
    (split,) = result["breakdowns"]
    assert split["other"] is None and split["value_count"] == len(expected)
    got = {v["value"]: v for v in split["values"]}
    assert set(got) == set(expected)
    for region, want in expected.items():
        item = got[region]
        _close(item["before"], want["before"])
        _close(item["after"], want["after"])
        _close(item["change"], want["after"] - want["before"])
        effects = item["effects"]
        for key in ("rate", "mix", "share_before", "share_after", "rate_before", "rate_after"):
            _close(effects[key], want[key])
        # Rate and mix add up to the value's contribution.
        assert effects["rate"] + effects["mix"] == pytest.approx(item["change"], abs=1e-12)
    assert got["West"]["present_in"] == ["after"]
    assert got["West"]["effects"]["rate"] == 0 and got["West"]["effects"]["rate_before"] is None
    sizes = [abs(v["change"]) for v in split["values"]]
    assert sizes == sorted(sizes, reverse=True)
    # Each dimension's effects add up to the change, and so do the contributions.
    assert split["effects"]["rate"] + split["effects"]["mix"] == pytest.approx(
        result["change"], rel=1e-9
    )
    assert sum(v["change"] for v in split["values"]) == pytest.approx(result["change"], rel=1e-9)

    evidence = result["evidence"]
    checks = evidence["checks"]
    assert checks["contributions_sum_to_total"] is True
    assert checks["contributions"]["relative_tolerance"] == 1e-9
    assert any("rate effect" in c for c in evidence["caveats"])
    assert set(evidence["query_ids"]) == {"before", "after", "before_total", "after_total"}
    # Ordinary governed queries: the grid reads the metric, its numerator and denominator.
    grid = evidence["queries"]["before"]["request"]
    assert grid["metrics"] == [case, *parts[case]]
    assert evidence["queries"]["before_total"]["request"]["metrics"] == [case]
    assert evidence["metric"]["name"] == case


def test_rest_and_mcp_return_the_service_answer(ratio_clients, monkeypatch):
    body = {
        "metric": "average_order_value",
        "before": BEFORE,
        "after": AFTER,
        "dimensions": ["customers.region", "orders.status"],
        "filters": [ONLY_AFTER],
        "limit": 1,
    }
    over_rest, over_mcp = both(ratio_clients, monkeypatch, **body)
    assert {k: v for k, v in over_rest.items() if k != "evidence"} == {
        k: v for k, v in over_mcp.items() if k != "evidence"
    }
    for split in over_rest["breakdowns"]:
        (top,) = split["values"]
        other = split["other"]
        assert other["values"] == split["value_count"] - 1
        # `other` carries the summed effects of the values past the limit.
        assert other["effects"]["rate"] + other["effects"]["mix"] == pytest.approx(
            other["change"], abs=1e-12
        )
        listed = top["change"] + other["change"]
        assert listed == pytest.approx(over_rest["change"], rel=1e-9)
        total = top["effects"]["rate"] + top["effects"]["mix"] + other["change"]
        assert total == pytest.approx(over_rest["change"], rel=1e-9)
    assert over_rest["evidence"]["checks"]["contributions_sum_to_total"] is True


def test_additive_answers_have_no_effects(ratio_clients, monkeypatch):
    for result in both(
        ratio_clients,
        monkeypatch,
        metric="revenue",
        before=BEFORE,
        after=AFTER,
        dimensions=["orders.status"],
    ):
        assert "decomposition" not in result
        assert all("effects" not in v for v in result["breakdowns"][0]["values"])
        assert "effects" not in result["breakdowns"][0]


def test_row_filters_apply_to_the_parts(filtered_clients, monkeypatch):
    """Only the Midwest is visible: its share of the denominator is the whole of it in both
    periods, so the whole change is rate."""
    for result in both(
        filtered_clients,
        monkeypatch,
        metric="average_order_value",
        before=BEFORE,
        after=AFTER,
        dimensions=["customers.region"],
        filters=[REGION_KNOWN],
    ):
        (only,) = result["breakdowns"][0]["values"]
        assert only["value"] == "Midwest"
        effects = only["effects"]
        assert effects["share_before"] == effects["share_after"] == 1
        assert effects["mix"] == 0
        assert effects["rate"] == pytest.approx(result["change"], rel=1e-9)
        for envelope in result["evidence"]["queries"].values():
            assert envelope["policies"]["row_filters"][0]["user_fields"] == {"region": "Midwest"}
        assert result["evidence"]["checks"]["contributions_sum_to_total"] is True


def test_a_period_without_a_denominator_is_refused(ratio_clients, monkeypatch):
    client, server = ratio_clients
    monkeypatch.setenv("COSMOS_API_KEY", "midwest")
    body = {
        "metric": "average_order_value",
        "before": {"start": "1990-01-01", "end": "1990-01-31"},
        "after": AFTER,
        "dimensions": ["orders.status"],
    }
    status, detail = rest(client, **body)
    assert status == 400 and "no value in the `before` period" in detail["detail"]
    assert call(server, "explain_change", **body) == detail


@pytest.mark.parametrize(
    ("metric", "reason"),
    [
        ("buyers", "distinct count"),
        ("completed_order_value", "a ratio with a filter of its own"),
        ("paid_share", "different models"),
        ("orders_per_buyer_ratio", "`buyers` is not one"),
        ("completed_avg_quantity", "an average with a metric filter"),
    ],
)
def test_what_this_slice_does_not_split_is_refused(ratio_clients, monkeypatch, metric, reason):
    client, server = ratio_clients
    monkeypatch.setenv("COSMOS_API_KEY", "midwest")
    body = {"metric": metric, "before": BEFORE, "after": AFTER, "dimensions": ["orders.status"]}
    status, detail = rest(client, **body)
    assert status == 400 and detail["error"] == "QueryError"
    assert "cannot be split into contributions" in detail["detail"]
    assert reason in detail["detail"]
    assert call(server, "explain_change", **body) == detail
