"""`explain_change` (DEC-63): the change of a metric between two periods, split by the values
of each dimension, over MCP and REST.

The reference case is revenue by region in two whole months, checked against hand-written
SQL on every database that is configured (DuckDB always; the others when their environment
variables are set), with a region present in only one of the months."""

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
from cosmos_semantic.connectors import ConnectionsFile
from cosmos_semantic.engine import Engine
from cosmos_semantic.expressions import remap_sql
from cosmos_semantic.mcp_server import build_mcp
from cosmos_semantic.planner import Principal, QueryRequest
from cosmos_semantic.service import ChangeRequest, SemanticService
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
# West is left out of the first month, so it is present in the second one only. A DATE
# literal: Trino does not compare the column itself (no grain) with text.
ONLY_AFTER = f"{{customers.region}} <> 'West' OR {{orders.ordered_at}} >= DATE '{AFTER['start']}'"
ONLY_AFTER_SQL = "AND (c.region <> 'West' OR o.ordered_at >= {after_start})"
REGION_KNOWN = {"dimension": "customers.region", "op": "is not null"}
MIDWEST = Principal(user={"region": "Midwest"}, channel="api", subject="analyst@example.com")


def _service(graph, connector) -> SemanticService:
    engine = Engine(graph, ConnectionsFile(data_sources={"db": connector.config}))
    engine._connectors["db"] = connector
    return SemanticService(engine, audit_path=None)


@pytest.fixture(scope="module")
def open_graph(graph):
    """The e-commerce model without the region row filter, so every region is visible, with
    a personal time dimension (`customers.birth_date`) and a count with a metric filter."""
    data = graph.project.model_dump(mode="json")
    for model in data["semantic_models"]:
        model["row_filters"] = []
        if model["name"] == "customers":
            model["dimensions"].append(
                {
                    "name": "birth_date",
                    "type": "time",
                    "expr": "created_at",
                    "sensitivity": "personal",
                }
            )
    data["metrics"].append(
        {
            "name": "completed_orders",
            "type": "simple",
            "measure": "order_count",
            "filter": "{status} = 'completed'",
        }
    )
    return compile_project(Project.model_validate(data))


def _clients(graph, duckdb_connector, audit_path=None):
    service = _service(graph, duckdb_connector)
    service.audit_path = audit_path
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
    """Revenue by region in a period, written by hand: the days as DATE literals (a text
    literal on SQL Server, which has none; Trino does not compare a timestamp with text), and
    no `AS` before a table alias, so it runs everywhere."""

    def day(value: str) -> str:
        return f"'{value}'" if connector.dialect == "tsql" else f"DATE '{value}'"

    end = (dt.date.fromisoformat(period["end"]) + dt.timedelta(days=1)).isoformat()
    extra = extra.format(after_start=day(AFTER["start"]))
    sql = (
        "SELECT c.region, SUM(o.amount) AS revenue "
        "FROM public.orders o LEFT JOIN public.customers c ON o.customer_id = c.customer_id "
        f"WHERE o.ordered_at >= {day(period['start'])} AND o.ordered_at < {day(end)} {extra} "
        "GROUP BY c.region"
    )
    sql = remap_sql(sql, connector.dialect, connector.config.schema_map)
    rows = (tuple(r.values()) for r in connector.execute(sql).to_pylist())
    return {region: float(revenue) for region, revenue in rows}


def _ordinary_total(service, period, as_of, filters=()) -> float | None:
    """The period's value as `query` returns it, with the same filters and `as_of`."""
    request = QueryRequest(
        metrics=["revenue"],
        filters=[
            *filters,
            {"dimension": "orders.ordered_at__day", "op": ">=", "value": period["start"]},
            {"dimension": "orders.ordered_at__day", "op": "<=", "value": period["end"]},
        ],
        as_of=as_of,
    )
    return service.query(request, MIDWEST)["rows"][0]["revenue"]


@pytest.mark.parametrize("source", SOURCES)
def test_revenue_by_region_matches_hand_written_sql(source, open_graph, request):
    connector = request.getfixturevalue(source)
    service = _service(open_graph, connector)
    before = hand_written(connector, BEFORE, ONLY_AFTER_SQL)
    after = hand_written(connector, AFTER, ONLY_AFTER_SQL)
    assert "West" not in before and "West" in after  # a region present in one month only
    regions = set(before) | set(after)
    change = ChangeRequest(
        metric="revenue",
        before=BEFORE,
        after=AFTER,
        dimensions=["customers.region"],
        filters=[ONLY_AFTER],
    )
    result = service.explain_change(change, MIDWEST)

    assert result["metric"] == "revenue" and result["time_dimension"] == "orders.ordered_at"
    (split,) = result["breakdowns"]
    assert split["dimension"] == "customers.region" and split["other"] is None
    assert split["value_count"] == len(regions)
    got = {v["value"]: v for v in split["values"]}
    assert set(got) == regions
    for region in regions:
        b, a = before.get(region, 0.0), after.get(region, 0.0)
        assert got[region]["before"] == pytest.approx(b, rel=1e-12)
        assert got[region]["after"] == pytest.approx(a, rel=1e-12)
        assert got[region]["change"] == pytest.approx(a - b, rel=1e-9, abs=1e-6)
    assert got["West"]["present_in"] == ["after"] and got["West"]["before"] == 0
    assert all(got[r]["present_in"] == ["before", "after"] for r in regions - {"West"})
    # Ranked by the size of the contribution, largest first.
    sizes = [abs(v["change"]) for v in split["values"]]
    assert sizes == sorted(sizes, reverse=True)
    assert sum(v["share_of_change"] for v in split["values"]) == pytest.approx(1.0)

    # The periods' values are the ordinary `query` numbers, to the last digit. Trino sums a
    # DOUBLE in parallel, in an order that changes from one run to the next, so two runs of the
    # same sum can differ in the last bit there.
    evidence = result["evidence"]
    as_of = dt.date.fromisoformat(evidence["as_of"])
    for side, period in (("before", BEFORE), ("after", AFTER)):
        value = _ordinary_total(service, period, as_of, [ONLY_AFTER])
        if connector.dialect == "trino":
            value = pytest.approx(value, rel=1e-12)
        assert result[side] == period | {"value": value}
    exact = Fraction(result["after"]["value"]) - Fraction(result["before"]["value"])
    assert result["change"] == float(exact)
    assert sum(after.values()) - sum(before.values()) == pytest.approx(result["change"])

    checks = evidence["checks"]
    assert checks["contributions_sum_to_total"] is True
    contributions = checks["contributions"]
    assert contributions["relative_tolerance"] == 1e-9
    assert contributions["total_change"] == result["change"]
    assert contributions["by_dimension"]["customers.region"]["passed"] is True
    assert contributions["by_dimension"]["customers.region"]["sum"] == pytest.approx(
        result["change"], rel=1e-9
    )
    ids = evidence["query_ids"]
    assert set(ids) == {"before", "after", "before_total", "after_total"}
    assert len(set(ids.values())) == 4
    for key, envelope in evidence["queries"].items():
        assert envelope["query_id"] == ids[key]
        # "Today" resolved once and pinned in all four queries.
        assert envelope["as_of"] == evidence["as_of"]
        assert envelope["request"]["as_of"] == evidence["as_of"]
        # The same filters in every query, plus its period.
        period = BEFORE if key.startswith("before") else AFTER
        filters = envelope["request"]["filters"]
        assert filters[0] == ONLY_AFTER
        day = {"dimension": "orders.ordered_at__day", "op": ">=", "value": period["start"]}
        assert day in filters
    assert evidence["queries"]["before"]["request"]["dimensions"] == ["customers.region"]
    assert "dimensions" not in evidence["queries"]["before_total"]["request"]
    assert evidence["metric"]["formula"] == "SUM(orders.amount)"


@pytest.mark.parametrize("source", SOURCES)
def test_row_filters_apply_to_every_period_query(source, graph, request):
    connector = request.getfixturevalue(source)
    service = _service(graph, connector)
    before = hand_written(connector, BEFORE, "AND c.region = 'Midwest'")
    after = hand_written(connector, AFTER, "AND c.region = 'Midwest'")
    # The filter joins `customers` into the ungrouped total queries too, so the row filter
    # applies to all four (without it, see the next test).
    change = ChangeRequest(
        metric="revenue",
        before=BEFORE,
        after=AFTER,
        dimensions=["customers.region"],
        filters=[REGION_KNOWN],
    )
    result = service.explain_change(change, MIDWEST)
    for side in ("before", "after"):
        assert result[side]["value"] == pytest.approx(
            sum((before if side == "before" else after).values()), rel=1e-9
        )
    values = result["breakdowns"][0]["values"]
    assert [v["value"] for v in values] == ["Midwest"]
    assert values[0]["before"] == pytest.approx(before["Midwest"], rel=1e-12)
    assert values[0]["after"] == pytest.approx(after["Midwest"], rel=1e-12)
    evidence = result["evidence"]
    for envelope in evidence["queries"].values():
        applied = envelope["policies"]["row_filters"]
        assert applied[0]["name"] == "by_region"
        assert applied[0]["user_fields"] == {"region": "Midwest"}
    assert evidence["policies"]["row_filters"][0]["user_fields"] == {"region": "Midwest"}
    assert evidence["checks"]["contributions_sum_to_total"] is True


def hand_written_aov(connector, period: dict[str, str], extra: str = "") -> tuple[float, int]:
    """Revenue and the number of orders in a period, written by hand as `hand_written`."""

    def day(value: str) -> str:
        return f"'{value}'" if connector.dialect == "tsql" else f"DATE '{value}'"

    end = (dt.date.fromisoformat(period["end"]) + dt.timedelta(days=1)).isoformat()
    sql = (
        "SELECT SUM(o.amount) AS revenue, COUNT(*) AS orders "
        "FROM public.orders o LEFT JOIN public.customers c ON o.customer_id = c.customer_id "
        f"WHERE o.ordered_at >= {day(period['start'])} AND o.ordered_at < {day(end)} {extra}"
    )
    sql = remap_sql(sql, connector.dialect, connector.config.schema_map)
    revenue, orders = tuple(connector.execute(sql).to_pylist()[0].values())
    return float(revenue), int(orders)


def _assert_gap_caveat(evidence: dict) -> None:
    """The `row_filter_gap` caveat (DEC-119) names the caller's own row filter by name, never
    its text, besides the DEC-83 caveat of the totals."""
    caveats = evidence["caveats"]
    (gap,) = [c for c in caveats if c.startswith("row_filter_gap:")]
    assert "`customers.by_region`" in gap and "`row_filter_gap` line" in gap
    assert "$user" not in gap and "{region}" not in gap and "Midwest" not in gap
    assert any(c.startswith("row_filter_not_applied:") for c in caveats)


@pytest.mark.parametrize("source", SOURCES)
def test_a_split_the_totals_do_not_share_gets_a_row_filter_gap_line(source, graph, request):
    """Grouping by a customer's region joins `customers`, whose row filter then applies; the
    ungrouped totals do not join it, so `query` returns every region's revenue (DEC-83). The
    check of the split alone still fails, and the `row_filter_gap` line (DEC-119) is each total
    minus the Midwest revenue, so the split and that line add up to the totals."""
    connector = request.getfixturevalue(source)
    service = _service(graph, connector)
    midwest = {
        side: hand_written(connector, period, "AND c.region = 'Midwest'")["Midwest"]
        for side, period in (("before", BEFORE), ("after", AFTER))
    }
    every = {
        side: sum(hand_written(connector, period).values())
        for side, period in (("before", BEFORE), ("after", AFTER))
    }
    change = ChangeRequest(
        metric="revenue", before=BEFORE, after=AFTER, dimensions=["customers.region"]
    )
    result = service.explain_change(change, MIDWEST)
    evidence = result["evidence"]
    assert evidence["queries"]["before"]["policies"]["row_filters"]
    assert evidence["queries"]["before_total"]["policies"]["row_filters"] == []
    for side in ("before", "after"):
        assert result[side]["value"] == pytest.approx(every[side], rel=1e-9)

    (split,) = result["breakdowns"]
    assert [v["value"] for v in split["values"]] == ["Midwest"]
    assert list(split) == ["dimension", "values", "other", "row_filter_gap", "value_count"]
    gap = split["row_filter_gap"]
    assert gap["before"] == pytest.approx(every["before"] - midwest["before"], rel=1e-9)
    assert gap["after"] == pytest.approx(every["after"] - midwest["after"], rel=1e-9)
    expected = (every["after"] - midwest["after"]) - (every["before"] - midwest["before"])
    assert gap["change"] == pytest.approx(expected, rel=1e-9, abs=1e-6)
    # The split and the line add up to the totals and their change, to the last digit.
    (value,) = split["values"]
    for key in ("before", "after", "change"):
        whole = result["change"] if key == "change" else result[key]["value"]
        assert Fraction(value[key]) + Fraction(gap[key]) == pytest.approx(
            Fraction(whole), rel=1e-12, abs=1e-9
        )
    assert value["share_of_change"] + gap["share_of_change"] == pytest.approx(1.0)

    # The check of the split alone is unchanged: it fails, and still says so.
    checks = evidence["checks"]
    assert checks["contributions_sum_to_total"] is False
    assert checks["contributions"]["by_dimension"]["customers.region"]["passed"] is False
    assert checks["contributions"]["row_filter_gap"] == gap["change"]
    assert any("`customers.region` do not add up" in c for c in evidence["caveats"])
    _assert_gap_caveat(evidence)


@pytest.mark.parametrize("source", SOURCES)
def test_a_ratio_split_the_totals_do_not_share_gets_a_row_filter_gap_line(source, graph, request):
    """The same gap for a ratio (DEC-84): the split's values add up to the Midwest average
    order value, the totals are every region's, and the line is the difference."""
    connector = request.getfixturevalue(source)
    service = _service(graph, connector)
    expected = {}
    for side, period in (("before", BEFORE), ("after", AFTER)):
        revenue, orders = hand_written_aov(connector, period)
        mw_revenue, mw_orders = hand_written_aov(connector, period, "AND c.region = 'Midwest'")
        expected[side] = revenue / orders - mw_revenue / mw_orders
    change = ChangeRequest(
        metric="average_order_value",
        before=BEFORE,
        after=AFTER,
        dimensions=["customers.region"],
    )
    result = service.explain_change(change, MIDWEST)
    (split,) = result["breakdowns"]
    gap = split["row_filter_gap"]
    assert set(gap) == {"before", "after", "change", "share_of_change"}  # no rate and mix
    assert gap["before"] == pytest.approx(expected["before"], rel=1e-9)
    assert gap["after"] == pytest.approx(expected["after"], rel=1e-9)
    assert gap["change"] == pytest.approx(
        expected["after"] - expected["before"], rel=1e-6, abs=1e-9
    )
    (value,) = split["values"]
    for key in ("before", "after"):
        assert value[key] + gap[key] == pytest.approx(result[key]["value"], rel=1e-12)
    assert value["change"] + gap["change"] == pytest.approx(result["change"], abs=1e-9)
    assert result["evidence"]["checks"]["contributions"]["row_filter_gap"] == gap["change"]
    _assert_gap_caveat(result["evidence"])


def test_no_gap_keeps_the_answer_shape(graph, open_graph, duckdb_connector):
    """Without a gap (no row filter, or one every query applies), no line, no check entry and
    no caveat: the answer is the one before DEC-119."""
    for g, filters in ((open_graph, []), (graph, [REGION_KNOWN])):
        change = ChangeRequest(
            metric="revenue",
            before=BEFORE,
            after=AFTER,
            dimensions=["customers.region"],
            filters=filters,
        )
        result = _service(g, duckdb_connector).explain_change(change, MIDWEST)
        (split,) = result["breakdowns"]
        assert list(split) == ["dimension", "values", "other", "value_count"]
        evidence = result["evidence"]
        assert "row_filter_gap" not in evidence["checks"]["contributions"]
        assert not any(c.startswith("row_filter_gap:") for c in evidence["caveats"])


def test_a_row_filter_that_keeps_every_row_adds_no_line():
    """A row filter only the grouped queries apply, but which keeps every row: no gap."""
    from cosmos_semantic.service import _row_filter_gap

    def answer(filters):
        return {"evidence": {"policies": {"row_filters": filters}}}

    applied = [{"model": "customers", "name": "by_region", "applied_in": "orders"}]
    results = {side: answer(applied) for side in ("before", "after")}
    whole = {side: answer([]) for side in ("before", "after")}
    totals = {"before": Fraction(10), "after": Fraction(12)}
    assert _row_filter_gap(results, whole, totals, dict(totals), True) is None
    # Floats: within the relative tolerance of the evidence check.
    near = {side: v + Fraction(1, 10**12) for side, v in totals.items()}
    assert _row_filter_gap(results, whole, totals, near, False) is None
    gap = _row_filter_gap(results, whole, totals, {"before": 7, "after": 12}, True)
    assert gap == {"before": 3, "after": 0, "change": -3, "row_filters": ["customers.by_region"]}
    # The same filter applied to the totals too: no gap to attribute to it.
    assert _row_filter_gap(results, results, totals, {"before": 7, "after": 12}, True) is None


def test_rest_and_mcp_return_the_service_answer(open_clients, monkeypatch):
    body = {
        "metric": "revenue",
        "before": BEFORE,
        "after": AFTER,
        "dimensions": ["customers.region"],
        "filters": [ONLY_AFTER],
    }
    over_rest, over_mcp = both(open_clients, monkeypatch, **body)
    for result in (over_rest, over_mcp):
        assert result["evidence"]["checks"]["contributions_sum_to_total"] is True
    assert {k: v for k, v in over_rest.items() if k != "evidence"} == {
        k: v for k, v in over_mcp.items() if k != "evidence"
    }


def test_row_filters_apply_over_rest_and_mcp(filtered_clients, monkeypatch):
    for result in both(
        filtered_clients,
        monkeypatch,
        metric="revenue",
        before=BEFORE,
        after=AFTER,
        dimensions=["customers.region"],
        filters=[REGION_KNOWN],
    ):
        assert [v["value"] for v in result["breakdowns"][0]["values"]] == ["Midwest"]
        for envelope in result["evidence"]["queries"].values():
            assert envelope["policies"]["row_filters"][0]["user_fields"] == {"region": "Midwest"}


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
        contributions = result["evidence"]["checks"]["contributions"]
        assert contributions["relative_tolerance"] == 0
        assert contributions["by_dimension"] == {
            "customers.state": {"sum": change, "passed": True},
            "orders.status": {"sum": change, "passed": True},
        }


@pytest.mark.parametrize("metric", ["completed_revenue", "completed_orders"])
def test_a_metric_filter_leaves_other_values_absent(open_clients, monkeypatch, metric):
    for result in both(
        open_clients,
        monkeypatch,
        metric=metric,
        before=BEFORE,
        after=AFTER,
        dimensions=["orders.status"],
    ):
        (only,) = result["breakdowns"][0]["values"]
        assert only["value"] == "completed" and only["present_in"] == ["before", "after"]
        assert result["evidence"]["checks"]["contributions_sum_to_total"] is True


def test_a_mismatch_with_the_totals_fails_the_check():
    from cosmos_semantic.evidence import change_evidence

    envelope = {
        "query_id": "q",
        "caveats": [],
        "model_hash": "m",
        "as_of": None,
        "rules_as_of": None,
        "data_source": {},
        "metrics": [{}],
        "rules": [],
        "policies": {},
    }
    pair = {"before": envelope, "after": envelope}
    totals = {"before": Fraction(100), "after": Fraction(130)}
    evidence = change_evidence(
        pair, pair, totals=totals, splits={"orders.status": [Fraction(29)]}, integral=True
    )
    assert evidence["checks"]["contributions_sum_to_total"] is False
    assert evidence["checks"]["contributions"]["by_dimension"]["orders.status"] == {
        "sum": 29,
        "passed": False,
    }
    assert "`orders.status` do not add up" in evidence["caveats"][-1]
    # Floats: within 1e-9 of the larger period value passes.
    floats = {"before": Fraction(1e6), "after": Fraction(2e6)}
    close = change_evidence(
        pair,
        pair,
        totals=floats,
        splits={"d": [Fraction(1e6) + Fraction(1, 1000)]},
        integral=False,
    )
    assert close["checks"]["contributions_sum_to_total"] is True


@pytest.mark.parametrize(
    ("metric", "reason"),
    [
        # Ratios and averages are split into rate and mix effects (DEC-84, see
        # test_explain_change_ratios.py); an average whose model lacks its parts is not.
        ("avg_quantity", "add a `count` measure with `expr: quantity`"),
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


def _records(path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_an_answer_is_audited_once_with_both_query_ids(
    open_graph, duckdb_connector, tmp_path, monkeypatch
):
    audit = tmp_path / "audit.jsonl"
    client, server = _clients(open_graph, duckdb_connector, audit)
    monkeypatch.setenv("COSMOS_API_KEY", "midwest")
    body = {"metric": "revenue", "before": BEFORE, "after": AFTER, "dimensions": ["orders.status"]}
    for ask in (lambda: rest(client, **body)[1], lambda: call(server, "explain_change", **body)):
        result = ask()
        ids = result["evidence"]["query_ids"]
        records = _records(audit)
        answers = [r for r in records if r["event"] == "explain_change"]
        assert len(answers) == 1 and answers[0]["outcome"] == "ok"
        assert answers[0]["query_ids"] == ids and answers[0]["query_id"] is None
        assert answers[0]["request"]["metric"] == "revenue"
        queries = {r["query_id"]: r for r in records if r["event"] == "query"}
        assert set(queries) == set(ids.values())
        assert all(q["outcome"] == "ok" for q in queries.values())
        audit.unlink()


@pytest.mark.parametrize(
    ("change", "error", "query_records"),
    [
        # Refused before compiling: only the `explain_change` record.
        ({"metric": "buyers"}, "QueryError", 0),
        # Refused after compiling (a one-to-many split): only the `explain_change` record.
        ({"dimensions": ["products.category"]}, "QueryError", 0),
        # Refused by the planner while compiling: its `query` record and ours.
        ({"dimensions": ["customers.health_plan"]}, "PolicyError", 1),
    ],
)
def test_refusals_are_audited_once_as_explain_change(
    open_graph, duckdb_connector, tmp_path, monkeypatch, change, error, query_records
):
    audit = tmp_path / "audit.jsonl"
    _, server = _clients(open_graph, duckdb_connector, audit)
    monkeypatch.setenv("COSMOS_API_KEY", "midwest")
    body = {"metric": "revenue", "before": BEFORE, "after": AFTER, "dimensions": ["orders.status"]}
    result = call(server, "explain_change", **(body | change))
    assert result["error"] == error
    records = _records(audit)
    answers = [r for r in records if r["event"] == "explain_change"]
    assert len(answers) == 1
    assert answers[0]["outcome"] == "error" and answers[0]["error"].startswith(error)
    assert len([r for r in records if r["event"] == "query"]) == query_records


def test_a_failing_period_query_is_audited_as_explain_change(
    open_graph, duckdb_connector, tmp_path, monkeypatch
):
    from cosmos_semantic.errors import ConnectorError

    audit = tmp_path / "audit.jsonl"
    client, _ = _clients(open_graph, duckdb_connector, audit)

    class Broken:
        dialect = duckdb_connector.dialect

        def execute(self, *_args, **_kwargs):
            raise ConnectorError("the database is down")

    engine = _engine_of(client)
    monkeypatch.setitem(engine._connectors, "db", Broken())
    status, detail = rest(
        client, metric="revenue", before=BEFORE, after=AFTER, dimensions=["orders.status"]
    )
    assert status == 502 and detail["error"] == "ConnectorError"
    records = _records(audit)
    answers = [r for r in records if r["event"] == "explain_change"]
    assert len(answers) == 1 and answers[0]["error"].startswith("ConnectorError")
    assert [r["outcome"] for r in records if r["event"] == "query"] == ["error"]


def _engine_of(client):
    route = next(r for r in client.app.routes if getattr(r, "path", "") == "/v1/explain-change")
    service = next(
        cell.cell_contents
        for cell in route.endpoint.__closure__
        if isinstance(cell.cell_contents, SemanticService)
    )
    return service.engine


@pytest.mark.parametrize(
    "time_dimension", ["customers.birth_date", "customers.health_plan", "customers.email"]
)
def test_agents_cannot_use_personal_data_as_the_time_dimension(
    open_clients, monkeypatch, time_dimension
):
    _, server = open_clients
    monkeypatch.setenv("COSMOS_API_KEY", "midwest")
    result = call(
        server,
        "explain_change",
        metric="order_count",
        before=BEFORE,
        after=AFTER,
        dimensions=["orders.status"],
        time_dimension=time_dimension,
    )
    assert result["error"] in {"PolicyError", "QueryError"}, result
    if time_dimension == "customers.birth_date":
        assert result["error"] == "PolicyError"


@pytest.mark.parametrize(
    "personal",
    [
        "{customers.email} = 'someone@example.com'",
        {"dimension": "customers.tax_id", "op": "=", "value": "123"},
        {"dimension": "customers.health_plan", "op": "is not null"},
    ],
)
def test_agents_cannot_filter_by_personal_data(open_clients, monkeypatch, personal):
    _, server = open_clients
    monkeypatch.setenv("COSMOS_API_KEY", "midwest")
    result = call(
        server,
        "explain_change",
        metric="order_count",
        before=BEFORE,
        after=AFTER,
        dimensions=["orders.status"],
        filters=[personal],
    )
    assert result["error"] == "PolicyError", result
