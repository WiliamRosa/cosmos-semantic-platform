"""`explain_change` (DEC-63): the change of a metric between two periods, split by the values
of each dimension, over MCP and REST.

The reference case is revenue by region in two whole months, checked against hand-written
SQL, with a region present in only one of them."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from cosmos_semantic.api import create_app
from cosmos_semantic.auth import Authenticator, AuthSettings, DevKey
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.connectors import ConnectionsFile, DataSourceConfig
from cosmos_semantic.engine import Engine
from cosmos_semantic.mcp_server import build_mcp
from cosmos_semantic.service import SemanticService
from cosmos_semantic.spec import Project


def _months() -> tuple[dict[str, str], dict[str, str]]:
    """The two whole months before the current one (the demo data is anchored to today)."""
    first = dt.date.today().replace(day=1)
    after_end = first - dt.timedelta(days=1)
    after_start = after_end.replace(day=1)
    before_end = after_start - dt.timedelta(days=1)
    before_start = before_end.replace(day=1)
    return (
        {"start": before_start.isoformat(), "end": before_end.isoformat()},
        {"start": after_start.isoformat(), "end": after_end.isoformat()},
    )


BEFORE, AFTER = _months()
# West is left out of the first month, so it is present in the second one only.
ONLY_AFTER = f"{{customers.region}} <> 'West' OR {{orders.ordered_at}} >= '{AFTER['start']}'"


def _service(graph, duckdb_connector) -> SemanticService:
    engine = Engine(graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")}))
    engine._connectors["local"] = duckdb_connector
    return SemanticService(engine)


@pytest.fixture(scope="module")
def open_graph(graph):
    """The e-commerce model without the region row filter, so every region is visible."""
    data = graph.project.model_dump(mode="json")
    for model in data["semantic_models"]:
        model["row_filters"] = []
    return compile_project(Project.model_validate(data))


def _clients(graph, duckdb_connector):
    service = _service(graph, duckdb_connector)
    settings = AuthSettings(
        dev_keys={"midwest": DevKey(subject="analyst@example.com", user={"region": "Midwest"})}
    )
    authenticator = Authenticator(settings, graph.project.user_context)
    return TestClient(create_app(service, authenticator)), build_mcp(service, authenticator)


@pytest.fixture(scope="module")
def open_clients(open_graph, duckdb_connector):
    return _clients(open_graph, duckdb_connector)


@pytest.fixture(scope="module")
def filtered_clients(graph, duckdb_connector):
    return _clients(graph, duckdb_connector)


def call(server, tool: str, **arguments):
    async def run():
        async with Client(server) as client:
            return await client.call_tool(tool, arguments)

    result = asyncio.run(run())
    if result.structured_content is not None:
        return result.structured_content
    return json.loads(result.content[0].text)


def rest(client, **body):
    response = client.post("/v1/explain-change", headers={"X-API-Key": "midwest"}, json=body)
    return response.status_code, response.json()


def both(clients, monkeypatch, **body) -> list[dict]:
    """The same request through REST and MCP; both must succeed."""
    client, server = clients
    monkeypatch.setenv("COSMOS_API_KEY", "midwest")
    status, over_rest = rest(client, **body)
    assert status == 200, over_rest
    over_mcp = call(server, "explain_change", **body)
    assert "error" not in over_mcp, over_mcp
    return [over_rest, over_mcp]


def hand_written(connector, period: dict[str, str], extra: str = "") -> dict[str, float]:
    """Revenue by region in a period, written by hand."""
    sql = f"""
        SELECT c.region, SUM(o.amount) AS revenue
        FROM public.orders AS o
        LEFT JOIN public.customers AS c ON o.customer_id = c.customer_id
        WHERE CAST(o.ordered_at AS DATE) BETWEEN DATE '{period["start"]}' AND DATE '{period["end"]}'
          {extra}
        GROUP BY c.region
    """
    return {row["region"]: row["revenue"] for row in connector.execute(sql).to_pylist()}


def test_revenue_by_region_matches_hand_written_sql(open_clients, duckdb_connector, monkeypatch):
    only_after = f"AND (c.region <> 'West' OR o.ordered_at >= TIMESTAMP '{AFTER['start']}')"
    before = hand_written(duckdb_connector, BEFORE, only_after)
    after = hand_written(duckdb_connector, AFTER, only_after)
    assert "West" not in before and "West" in after  # a region present in one month only
    regions = set(before) | set(after)
    for result in both(
        open_clients,
        monkeypatch,
        metric="revenue",
        before=BEFORE,
        after=AFTER,
        dimensions=["customers.region"],
        filters=[ONLY_AFTER],
    ):
        assert result["metric"] == "revenue" and result["time_dimension"] == "orders.ordered_at"
        assert result["before"] == BEFORE | {"value": pytest.approx(sum(before.values()))}
        assert result["after"] == AFTER | {"value": pytest.approx(sum(after.values()))}
        (split,) = result["breakdowns"]
        assert split["dimension"] == "customers.region" and split["other"] is None
        assert split["value_count"] == len(regions)
        got = {v["value"]: v for v in split["values"]}
        assert set(got) == regions
        for region in regions:
            b, a = before.get(region, 0.0), after.get(region, 0.0)
            assert got[region]["before"] == b
            assert got[region]["after"] == a
            assert got[region]["change"] == float(Fraction(a) - Fraction(b))
        assert got["West"]["present_in"] == ["after"] and got["West"]["before"] == 0
        assert all(got[r]["present_in"] == ["before", "after"] for r in regions - {"West"})
        # Ranked by the size of the contribution, largest first.
        sizes = [abs(v["change"]) for v in split["values"]]
        assert sizes == sorted(sizes, reverse=True)
        # The contributions add up exactly to the total change (in exact arithmetic; the
        # returned numbers are each rounded to a float once).
        exact = sum(Fraction(after.get(r, 0.0)) - Fraction(before.get(r, 0.0)) for r in regions)
        assert float(exact) == result["change"]
        assert sum(v["share_of_change"] for v in split["values"]) == pytest.approx(1.0)
        evidence = result["evidence"]
        assert evidence["checks"]["contributions_sum_to_total"] is True
        assert evidence["checks"]["by_dimension"] == {"customers.region": True}
        ids = evidence["query_ids"]
        assert ids["before"] != ids["after"]
        assert evidence["queries"]["before"]["query_id"] == ids["before"]
        assert evidence["queries"]["after"]["query_id"] == ids["after"]
        # The same filters in both period queries, plus each one's own period.
        for side, period in (("before", BEFORE), ("after", AFTER)):
            filters = evidence["queries"][side]["request"]["filters"]
            assert filters[0] == ONLY_AFTER
            assert {
                "dimension": "orders.ordered_at__day",
                "op": ">=",
                "value": period["start"],
            } in (filters)
        assert evidence["metric"]["formula"] == "SUM(orders.amount)"


def test_counts_split_by_several_dimensions_with_other(open_clients, monkeypatch):
    for result in both(
        open_clients,
        monkeypatch,
        metric="order_count",
        before=BEFORE,
        after=AFTER,
        dimensions=["customers.state", "orders.status"],
        limit=3,
    ):
        change = result["change"]
        assert isinstance(change, int)
        assert change == result["after"]["value"] - result["before"]["value"]
        for split in result["breakdowns"]:
            assert len(split["values"]) == 3
            other = split["other"]
            if split["dimension"] == "customers.state":
                assert other["values"] == split["value_count"] - 3
            listed = sum(v["change"] for v in split["values"])
            assert listed + (other["change"] if other else 0) == change
            sizes = [abs(v["change"]) for v in split["values"]]
            assert sizes == sorted(sizes, reverse=True)
        assert result["evidence"]["checks"]["contributions_sum_to_total"] is True


def test_simple_metric_with_a_filter_is_explained(open_clients, monkeypatch):
    (result, _) = both(
        open_clients,
        monkeypatch,
        metric="completed_revenue",
        before=BEFORE,
        after=AFTER,
        dimensions=["orders.status"],
    )
    assert [v["value"] for v in result["breakdowns"][0]["values"]] == ["completed"]


def test_row_filters_apply_to_both_periods(filtered_clients, duckdb_connector, monkeypatch):
    before = hand_written(duckdb_connector, BEFORE, "AND c.region = 'Midwest'")
    after = hand_written(duckdb_connector, AFTER, "AND c.region = 'Midwest'")
    for result in both(
        filtered_clients,
        monkeypatch,
        metric="revenue",
        before=BEFORE,
        after=AFTER,
        dimensions=["customers.region"],
    ):
        values = result["breakdowns"][0]["values"]
        assert [v["value"] for v in values] == ["Midwest"]
        assert values[0]["before"] == before["Midwest"]
        assert values[0]["after"] == after["Midwest"]
        evidence = result["evidence"]
        for side in ("before", "after"):
            applied = evidence["queries"][side]["policies"]["row_filters"]
            assert applied[0]["name"] == "by_region"
            assert applied[0]["user_fields"] == {"region": "Midwest"}
        assert evidence["policies"]["row_filters"][0]["user_fields"] == {"region": "Midwest"}


@pytest.mark.parametrize(
    ("metric", "reason"),
    [
        ("average_order_value", "ratio"),
        ("discount_rate", "ratio"),
        ("avg_quantity", "average"),
        ("buyers", "distinct count"),
        ("smallest_order", "minimum"),
        ("max_order_value", "maximum"),
        ("net_revenue", "derived metric"),
        ("revenue_year_to_date", "cumulative metric"),
    ],
)
def test_non_additive_metrics_are_refused(open_clients, monkeypatch, metric, reason):
    client, server = open_clients
    monkeypatch.setenv("COSMOS_API_KEY", "midwest")
    body = {"metric": metric, "before": BEFORE, "after": AFTER, "dimensions": ["orders.status"]}
    status, detail = rest(client, **body)
    assert status == 400 and detail["error"] == "QueryError"
    assert "cannot be split into contributions" in detail["detail"]
    assert reason in detail["detail"]
    refused = call(server, "explain_change", **body)
    assert refused == detail


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"metric": "nope"}, "does not exist"),
        ({"dimensions": []}, "at least one dimension"),
        ({"dimensions": ["orders.nope"]}, "does not exist"),
        ({"dimensions": ["orders.ordered_at__month"]}, "time dimension"),
        ({"dimensions": ["orders.status", "status"]}, "named twice"),
        ({"before": {"start": AFTER["end"], "end": AFTER["start"]}}, "starts after it ends"),
        ({"limit": 0}, "at least 1"),
        ({"time_dimension": "orders.status"}, "not a time dimension"),
        ({"time_dimension": "orders.ordered_at__month"}, "without a grain"),
        ({"metric": "line_count"}, "name the `time_dimension`"),
        ({"dimensions": ["products.category"]}, "would not add up"),
    ],
)
def test_invalid_requests_are_refused(open_clients, monkeypatch, change, message):
    client, server = open_clients
    monkeypatch.setenv("COSMOS_API_KEY", "midwest")
    body = {"metric": "revenue", "before": BEFORE, "after": AFTER, "dimensions": ["orders.status"]}
    body |= change
    status, detail = rest(client, **body)
    assert status == 400, detail
    assert message in detail["detail"]
    assert call(server, "explain_change", **body) == detail


def test_paid_value_with_its_time_dimension(open_clients, monkeypatch):
    for result in both(
        open_clients,
        monkeypatch,
        metric="paid_value",
        before=BEFORE,
        after=AFTER,
        dimensions=["payments.method"],
        time_dimension="payments.paid_at",
    ):
        assert result["time_dimension"] == "payments.paid_at"
        assert result["evidence"]["checks"]["contributions_sum_to_total"] is True


def test_agents_cannot_split_by_personal_data(open_clients, monkeypatch):
    _, server = open_clients
    monkeypatch.setenv("COSMOS_API_KEY", "midwest")
    result = call(
        server,
        "explain_change",
        metric="order_count",
        before=BEFORE,
        after=AFTER,
        dimensions=["customers.health_plan"],
    )
    assert result["error"] == "PolicyError"


def test_requires_credentials(open_clients):
    client, _ = open_clients
    body = {"metric": "revenue", "before": BEFORE, "after": AFTER, "dimensions": ["orders.status"]}
    assert client.post("/v1/explain-change", json=body).status_code == 401
    extra = client.post(
        "/v1/explain-change", headers={"X-API-Key": "midwest"}, json=body | {"sql": "x"}
    )
    assert extra.status_code == 422
