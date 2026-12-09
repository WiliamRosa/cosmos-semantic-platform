"""DEC-106: "Why this number?" on the console's Explore page.

The view draws the evidence envelope that `POST /v1/query` returned with an answer as a chain
(metric, measures, tables, business rules with their version, row filters, SQL fingerprint,
freshness and caveats) and offers "Compare with the previous period", which opens the existing
"Why did this change?" view prefilled. Both come from the pure helpers in
``console/app/explore/why.ts``; like ``tests/test_console_change.py``, these tests run that file
as it is with Node and are skipped when Node is missing or too old.

The chain must show only the envelope's items, so an analyst sees their own row filter and
claim value and never another user's. The reference case runs an answer as such an analyst,
builds the comparison from its evidence, sends the request the existing form builds to
`POST /v1/explain-change`, and checks both periods against hand-written SQL on DuckDB: the
`after` value is the answer's own number, and `before` is the period of equal length just
before it. The console computes no number; only the days of the previous period."""

from __future__ import annotations

import datetime as dt
import json
import shutil
import subprocess
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import pytest
from fastapi.testclient import TestClient

from cosmos_semantic.api import create_app
from cosmos_semantic.auth import Authenticator, AuthSettings, DevKey
from cosmos_semantic.connectors import ConnectionsFile, DataSourceConfig
from cosmos_semantic.engine import Engine
from cosmos_semantic.service import SemanticService

CONSOLE = Path(__file__).resolve().parents[1] / "console" / "app" / "explore"

# Reads a list of [module, function, args] calls on stdin and prints their results as JSON.
DRIVER = """
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const modules = {
  why: await import(pathToFileURL(process.argv[1]).href),
  change: await import(pathToFileURL(process.argv[2]).href),
};
const calls = JSON.parse(readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(calls.map(([m, fn, args]) => modules[m][fn](...args))));
"""

MIDWEST = {"X-API-Key": "midwest"}
SOUTH = {"X-API-Key": "south"}
TIME_DIMENSIONS = ["orders.ordered_at", "customers.created_at", "customers.last_order_at"]


def _run(node: str, calls: list) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            node,
            "--experimental-strip-types",
            "--no-warnings",
            "--input-type=module",
            "-e",
            DRIVER,
            str(CONSOLE / "why.ts"),
            str(CONSOLE / "change.ts"),
        ],
        input=json.dumps(calls),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


@pytest.fixture(scope="module")
def node() -> str:
    found = shutil.which("node")
    if found is None:
        pytest.skip("node is not installed")
    if _run(found, []).returncode != 0:
        pytest.skip("this node cannot run a TypeScript file (needs Node 22.6 or later)")
    return found


@pytest.fixture
def call(node):
    def _call(fn: str, *args, module: str = "why"):
        done = _run(node, [[module, fn, list(args)]])
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)[0]

    return _call


@pytest.mark.parametrize(
    ("period", "previous"),
    [
        (("2026-11-01", "2026-11-30"), ("2026-10-02", "2026-10-31")),
        (("2026-03-01", "2026-03-01"), ("2026-02-28", "2026-02-28")),
        (("2024-03-01", "2024-03-31"), ("2024-01-30", "2024-02-29")),
        (("2026-01-01", "2026-12-31"), ("2025-01-01", "2025-12-31")),
    ],
)
def test_the_previous_period_has_the_same_length(call, period, previous):
    got = call("previousPeriod", {"start": period[0], "end": period[1]})
    assert (got["start"], got["end"]) == previous
    length = (dt.date.fromisoformat(period[1]) - dt.date.fromisoformat(period[0])).days
    assert (dt.date.fromisoformat(got["end"]) - dt.date.fromisoformat(got["start"])).days == length
    assert dt.date.fromisoformat(got["end"]) + dt.timedelta(days=1) == dt.date.fromisoformat(
        period[0]
    )


def _f(dimension: str, op: str, value=None) -> dict:
    return {"dimension": dimension, "op": op} | ({} if value is None else {"value": value})


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        (
            [
                _f("orders.ordered_at", ">=", "2026-11-01"),
                _f("orders.ordered_at", "<=", "2026-11-30"),
            ],
            ("orders.ordered_at", "2026-11-01", "2026-11-30"),
        ),
        (
            [
                _f("orders.ordered_at", ">", "2026-10-31"),
                _f("orders.ordered_at", "<", "2026-12-01"),
            ],
            ("orders.ordered_at", "2026-11-01", "2026-11-30"),
        ),
        (
            [_f("orders.ordered_at__day", "=", "2026-11-05")],
            ("orders.ordered_at", "2026-11-05", "2026-11-05"),
        ),
        (
            [
                _f("orders.ordered_at", ">=", "2026-11-01"),
                _f("orders.ordered_at", ">=", "2026-11-10"),
                _f("orders.ordered_at", "<=", "2026-11-30"),
                _f("orders.status", "=", "completed"),
                "{rule.active_customer}",
            ],
            ("orders.ordered_at", "2026-11-10", "2026-11-30"),
        ),
        ([_f("orders.ordered_at", ">=", "2026-11-01")], None),  # open-ended
        (
            [
                _f("orders.ordered_at", ">=", "2026-11-30"),
                _f("orders.ordered_at", "<=", "2026-11-01"),
            ],
            None,
        ),
        (
            [
                _f("orders.ordered_at", ">=", "2026-11-01"),
                _f("orders.ordered_at", "<=", "2026-11-31"),
            ],
            None,
        ),
        (
            [
                _f("orders.ordered_at", ">=", "2026-11-01"),
                _f("orders.ordered_at", "<=", "2026-11-30"),
                _f("orders.ordered_at", "<>", "2026-11-15"),
            ],
            None,
        ),
        (
            [
                _f("orders.ordered_at", ">=", "2026-11-01"),
                _f("orders.ordered_at", "<=", "2026-11-30"),
                _f("customers.created_at", ">=", "2026-01-01"),
            ],
            None,
        ),
        ([], None),
    ],
)
def test_the_answer_period_comes_from_its_time_filters(call, filters, expected):
    got = call("requestPeriod", filters, TIME_DIMENSIONS)
    if expected is None:
        assert got is None
    else:
        assert (got["timeDimension"], got["start"], got["end"]) == expected


def test_the_comparison_keeps_the_metric_filters_and_split(call):
    request = {
        "metrics": ["revenue"],
        "dimensions": [
            "orders.ordered_at__month",
            "customers.state",
            "orders.status",
            "customers.state",
        ],
        "filters": [
            _f("orders.ordered_at", ">=", "2026-11-01"),
            _f("orders.ordered_at", "<=", "2026-11-30"),
            _f("orders.status", "in", ["completed", "pending"]),
            "{rule.active_customer}",
        ],
    }
    got = call("compareWithPrevious", {"request": request}, TIME_DIMENSIONS)
    assert got["prefill"] == {
        "metric": "revenue",
        "timeDimension": "orders.ordered_at",
        "beforeStart": "2026-10-02",
        "beforeEnd": "2026-10-31",
        "afterStart": "2026-11-01",
        "afterEnd": "2026-11-30",
        "dimensions": ["customers.state", "orders.status"],
        "filters": [_f("orders.status", "in", ["completed", "pending"]), "{rule.active_customer}"],
    }
    # The link carries the same form back to the page.
    href = got["href"]
    assert href.startswith("/explore/?view=change&metric=revenue&")

    params = parse_qsl(urlsplit(href).query)
    assert call("prefillFromParams", params) == got["prefill"]


@pytest.mark.parametrize(
    ("request_", "problem"),
    [
        ({"metrics": ["revenue", "order_count"]}, "metrics"),
        ({"metrics": []}, "metrics"),
        ({"metrics": ["revenue"], "filters": [_f("orders.status", "=", "completed")]}, "period"),
        (
            {
                "metrics": ["revenue"],
                "filters": [
                    _f("orders.ordered_at", ">=", "2026-11-01"),
                    _f("orders.ordered_at", "<=", "2026-11-30"),
                    "{status} = 'completed'",
                ],
            },
            "filters",
        ),
    ],
)
def test_an_answer_that_cannot_be_compared_says_why(call, request_, problem):
    assert call("compareWithPrevious", {"request": request_}, TIME_DIMENSIONS) == {
        "problem": problem
    }


def test_a_link_cannot_slip_in_free_form_filters(call):
    params = [
        ["view", "change"],
        ["metric", "revenue"],
        ["before_start", "2026-10-01"],
        ["before_end", "2026-10-31"],
        ["after_start", "2026-11-01"],
        ["after_end", "2026-11-30"],
        ["filter", "{status} = 'completed'"],
        ["filter", "1=1) OR (1=1"],
        ["filter", json.dumps(_f("orders.status", "LIKE", "%"))],
        ["filter", json.dumps(_f("orders.status", "=", "x") | {"sql": "1=1"})],
        ["filter", json.dumps(_f("orders.status", "=", {"nested": 1}))],
        ["filter", json.dumps(_f("orders.status", "=", "completed"))],
        ["filter", "{rule.active_customer}"],
        ["split", "a.b"],
        ["split", "a.c"],
        ["split", "a.d"],
        ["split", "a.e"],
    ]
    got = call("prefillFromParams", params)
    assert got["filters"] == [_f("orders.status", "=", "completed"), "{rule.active_customer}"]
    assert got["dimensions"] == ["a.b", "a.c", "a.d"]
    bad_day = [p if p[0] != "after_end" else ["after_end", "2026-11-31"] for p in params]
    assert call("prefillFromParams", bad_day) is None
    assert call("prefillFromParams", [["view", "change"], ["metric", "revenue"]]) is None


@pytest.fixture
def client(graph, duckdb_connector, tmp_path, monkeypatch):
    monkeypatch.setenv("COSMOS_CONSOLE_ADMINS", "")
    engine = Engine(graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")}))
    engine._connectors["local"] = duckdb_connector
    service = SemanticService(engine, audit_path=tmp_path / "audit.jsonl")
    settings = AuthSettings(
        dev_keys={
            "midwest": DevKey(subject="analyst@example.com", user={"region": "Midwest"}),
            "south": DevKey(subject="other@example.com", user={"region": "South"}),
        }
    )
    return TestClient(create_app(service, Authenticator(settings, graph.project.user_context)))


def _last_month() -> dict[str, str]:
    """The last whole month (the demo data is anchored to today)."""
    end = dt.date.today().replace(day=1) - dt.timedelta(days=1)
    return {"start": end.replace(day=1).isoformat(), "end": end.isoformat()}


def _revenue(connector, period: dict[str, str], where: str = "") -> float:
    """Revenue of completed orders in a period (days included), written by hand."""
    end = (dt.date.fromisoformat(period["end"]) + dt.timedelta(days=1)).isoformat()
    sql = (
        "SELECT COALESCE(SUM(o.amount), 0) AS v FROM public.orders o "
        "LEFT JOIN public.customers c ON o.customer_id = c.customer_id "
        f"WHERE o.status = 'completed' {where} "
        f"AND o.ordered_at >= DATE '{period['start']}' AND o.ordered_at < DATE '{end}'"
    )
    return float(connector.execute(sql).to_pylist()[0]["v"])


def _query(client, headers, period, metrics=("revenue",), extra_filters=()):
    body = {
        "metrics": list(metrics),
        "dimensions": ["customers.state"],
        "filters": [
            {"dimension": "orders.ordered_at", "op": ">=", "value": period["start"]},
            {"dimension": "orders.ordered_at", "op": "<=", "value": period["end"]},
            {"dimension": "orders.status", "op": "=", "value": "completed"},
            *extra_filters,
        ],
        "limit": 1000,
    }
    response = client.post("/v1/query", headers=headers, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_the_chain_is_the_answer_evidence_and_only_the_caller(call, client, graph):
    period = _last_month()
    evidence = _query(client, MIDWEST, period, extra_filters=["{rule.active_customer}"])["evidence"]
    chain = call("whyChain", evidence)

    assert [m["name"] for m in chain["metrics"]] == ["revenue"]
    assert chain["metrics"][0]["formula"] == evidence["metrics"][0]["formula"]
    orders = graph.models["orders"].spec
    assert chain["measures"] == [
        {"name": "revenue", "agg": "sum", "model": "orders", "metrics": ["revenue"]}
    ]
    assert chain["tables"] == [{"table": orders.table, "models": ["orders"]}]

    # The business rule, with the version the answer used (the current one, of two).
    (rule,) = chain["rules"]
    (source,) = evidence["rules"]
    assert rule["name"] == "active_customer" == source["name"]
    assert rule["effective_from"] == source["effective_from"] == "2026-07-01"
    assert rule["current_version"] is True and rule["versions"] == 2
    assert rule["tests"] == source["tests"]

    # The caller's own row filter and claim value; nothing else.
    assert chain["rowFilters"] == [
        {
            "model": "customers",
            "name": "by_region",
            "filter": evidence["policies"]["row_filters"][0]["filter"],
            "user_fields": {"region": "Midwest"},
            "applied": True,
        }
    ]
    assert chain["sql"] == {
        "hash": evidence["sql"]["hash"],
        "dialect": evidence["data_source"]["dialect"],
        "dataSource": evidence["data_source"]["name"],
    }
    assert chain["caveats"] == evidence["caveats"]
    assert chain["freshness"] == []

    other = call("whyChain", _query(client, SOUTH, period)["evidence"])
    assert [f["user_fields"] for f in other["rowFilters"]] == [{"region": "South"}]
    assert "Midwest" not in json.dumps(other)


def test_a_row_filter_the_answer_does_not_read_is_shown_as_not_applied(call, client):
    # `order_count` without a customers dimension or filter does not read `customers`.
    body = {"metrics": ["order_count"], "dimensions": ["orders.status"]}
    response = client.post("/v1/query", headers=MIDWEST, json=body)
    assert response.status_code == 200, response.text
    chain = call("whyChain", response.json()["evidence"])
    assert chain["rowFilters"] == [
        {
            "model": "customers",
            "name": "by_region",
            "filter": None,
            "user_fields": {"region": "Midwest"},
            "applied": False,
        }
    ]


def _compare(call, client, answer) -> tuple[dict, dict]:
    """The comparison the answer's button opens, sent as the form sends it."""
    members = client.get("/v1/members", headers=MIDWEST).json()
    time_dimensions = [d["name"] for d in members["dimensions"] if d["type"] == "time"]
    compare = call("compareWithPrevious", answer["evidence"], time_dimensions)
    built = call("changeRequest", compare["prefill"] | {"limit": 100}, module="change")
    response = client.post("/v1/explain-change", headers=MIDWEST, json=built["request"])
    assert response.status_code == 200, response.text
    return compare, response.json()


def _by_state(answer) -> dict:
    return {row["customers__state"]: row["revenue"] for row in answer["rows"]}


def test_the_comparison_runs_the_existing_endpoint_checked_by_hand(call, client, duckdb_connector):
    period = _last_month()
    # A filter on `customers` brings it into the period values too, so the caller's row
    # filter restricts every query of the comparison, as it restricted the answer.
    segment = {"dimension": "customers.segment", "op": "is not null"}
    answer = _query(client, MIDWEST, period, extra_filters=[segment])
    where = "AND c.region = 'Midwest' AND c.segment IS NOT NULL"
    shown = sum(_by_state(answer).values())
    assert shown == pytest.approx(_revenue(duckdb_connector, period, where), rel=1e-12)

    compare, result = _compare(call, client, answer)
    prefill = compare["prefill"]
    assert compare["unfiltered"] == []
    assert (prefill["afterStart"], prefill["afterEnd"]) == (period["start"], period["end"])
    assert prefill["dimensions"] == ["customers.state"]
    assert prefill["filters"] == [
        {"dimension": "orders.status", "op": "=", "value": "completed"},
        segment,
    ]
    before = {"start": prefill["beforeStart"], "end": prefill["beforeEnd"]}
    start, end = (dt.date.fromisoformat(period[k]) for k in ("start", "end"))
    b_start, b_end = (dt.date.fromisoformat(before[k]) for k in ("start", "end"))
    assert b_end - b_start == end - start and b_end + dt.timedelta(days=1) == start

    # The answer's number is the comparison's `after`; `before` is the previous period, by hand.
    assert result["after"]["value"] == pytest.approx(shown, rel=1e-12)
    assert result["after"]["value"] == pytest.approx(
        _revenue(duckdb_connector, period, where), rel=1e-12
    )
    assert result["before"]["value"] == pytest.approx(
        _revenue(duckdb_connector, before, where), rel=1e-12
    )
    (split,) = result["breakdowns"]
    after_by_state = {v["value"]: v["after"] for v in split["values"] if "after" in v["present_in"]}
    assert after_by_state == pytest.approx(_by_state(answer), rel=1e-12)
    assert result["evidence"]["checks"]["contributions_sum_to_total"] is True
    assert [f["name"] for f in result["evidence"]["policies"]["row_filters"]] == ["by_region"]


def test_the_page_warns_when_the_row_filter_reached_the_answer_through_a_dimension(
    call, client, duckdb_connector
):
    # Without a filter on `customers`, only the split reads it: the period values of the
    # comparison are revenue alone, which the region row filter does not restrict (DEC-83).
    period = _last_month()
    answer = _query(client, MIDWEST, period)
    shown = sum(_by_state(answer).values())
    midwest = "AND c.region = 'Midwest'"
    assert shown == pytest.approx(_revenue(duckdb_connector, period, midwest), rel=1e-12)

    compare, result = _compare(call, client, answer)
    assert compare["unfiltered"] == ["customers"]
    assert result["after"]["value"] == pytest.approx(_revenue(duckdb_connector, period), rel=1e-12)
    assert result["after"]["value"] != pytest.approx(shown, rel=1e-9)
    assert result["evidence"]["checks"]["contributions_sum_to_total"] is False
