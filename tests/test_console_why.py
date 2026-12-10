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

from cosmos_semantic import demo_data
from cosmos_semantic.api import create_app
from cosmos_semantic.auth import Authenticator, AuthSettings, DevKey
from cosmos_semantic.connectors import ConnectionsFile, DataSourceConfig, connect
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


D = "orders.ordered_at"
DAY = "orders.ordered_at__day"


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        # The time dimension itself: `>=` the first day and `<` the day after the last only.
        ([_f(D, ">=", "2026-11-01"), _f(D, "<", "2026-12-01")], (D, "2026-11-01", "2026-11-30")),
        # Its `__day` grain: every comparison is whole days.
        (
            [_f(DAY, ">=", "2026-11-01"), _f(DAY, "<=", "2026-11-30")],
            (D, "2026-11-01", "2026-11-30"),
        ),
        ([_f(DAY, ">", "2026-10-31"), _f(DAY, "<", "2026-12-01")], (D, "2026-11-01", "2026-11-30")),
        ([_f(DAY, "=", "2026-11-05")], (D, "2026-11-05", "2026-11-05")),
        # Both, and the tightest bound wins.
        (
            [
                _f(D, ">=", "2026-11-01"),
                _f(DAY, ">=", "2026-11-10"),
                _f(D, "<", "2026-12-01"),
                _f("orders.status", "=", "completed"),
                "{rule.active_customer}",
            ],
            (D, "2026-11-10", "2026-11-30"),
        ),
        ([_f(D, ">=", "2026-11-01")], None),  # open-ended
        ([_f(DAY, ">=", "2026-11-30"), _f(DAY, "<=", "2026-11-01")], None),  # inverted
        ([_f(D, ">=", "2026-11-01"), _f(D, "<", "2026-11-31")], None),  # not a day
        ([_f(D, ">=", "2026-11-01T10:00:00"), _f(D, "<", "2026-12-01")], None),
        # On a timestamp these stop or start at midnight, so they are not whole days.
        ([_f(D, ">=", "2026-11-01"), _f(D, "<=", "2026-11-30")], None),
        ([_f(D, ">", "2026-10-31"), _f(D, "<", "2026-12-01")], None),
        ([_f(D, "=", "2026-11-30")], None),
        # Coarser or finer grains are not the days explain_change compares.
        ([_f("orders.ordered_at__month", "=", "2026-11-01")], None),
        (
            [
                _f("orders.ordered_at__month", ">=", "2026-11-01"),
                _f("orders.ordered_at__month", "<=", "2026-11-30"),
            ],
            None,
        ),
        (
            [
                _f("orders.ordered_at__week", ">=", "2026-11-01"),
                _f("orders.ordered_at__week", "<=", "2026-11-30"),
            ],
            None,
        ),
        ([_f(DAY, ">=", "2026-11-01"), _f("orders.ordered_at__hour", "<", "2026-12-01")], None),
        (
            [_f(DAY, ">=", "2026-11-01"), _f(DAY, "<=", "2026-11-30"), _f(DAY, "<>", "2026-11-15")],
            None,
        ),
        (
            [
                _f(D, ">=", "2026-11-01"),
                _f(D, "<", "2026-12-01"),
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
            _f(D, ">=", "2026-11-01"),
            _f(D, "<", "2026-12-01"),
            _f("orders.status", "in", ["completed", "pending"]),
            "{rule.active_customer}",
        ],
        "as_of": "2026-12-05",
        "rules_as_of": "2026-06-30",
    }
    got = call("compareWithPrevious", {"request": request}, TIME_DIMENSIONS)
    assert got["prefill"] == {
        "metric": "revenue",
        "timeDimension": D,
        "beforeStart": "2026-10-02",
        "beforeEnd": "2026-10-31",
        "afterStart": "2026-11-01",
        "afterEnd": "2026-11-30",
        "dimensions": ["customers.state", "orders.status"],
        "filters": [_f("orders.status", "in", ["completed", "pending"]), "{rule.active_customer}"],
        "asOf": "2026-12-05",
        "rulesAsOf": "2026-06-30",
    }
    # The link carries the same form back to the page, and the form sends the reference dates.
    href = got["href"]
    assert href.startswith("/explore/?view=change&metric=revenue&")
    params = parse_qsl(urlsplit(href).query)
    assert call("prefillFromParams", params) == got["prefill"]
    sent = call("changeRequest", got["prefill"] | {"limit": 20}, module="change")["request"]
    assert (sent["as_of"], sent["rules_as_of"]) == ("2026-12-05", "2026-06-30")
    without = call("compareWithPrevious", {"request": request | {"as_of": None}}, TIME_DIMENSIONS)
    assert "asOf" not in without["prefill"]


@pytest.mark.parametrize(
    ("request_", "problem"),
    [
        ({"metrics": ["revenue", "order_count"]}, "metrics"),
        ({"metrics": []}, "metrics"),
        ({"metrics": ["revenue"], "filters": [_f("orders.status", "=", "completed")]}, "period"),
        (
            {
                "metrics": ["revenue"],
                "filters": [_f(D, ">=", "2026-11-01"), _f(D, "<=", "2026-11-30")],
            },
            "period",
        ),
        (
            {
                "metrics": ["revenue"],
                "filters": [_f("orders.ordered_at__month", "=", "2026-11-01")],
            },
            "period",
        ),
        (
            {
                "metrics": ["revenue"],
                "filters": [
                    _f(D, ">=", "2026-11-01"),
                    _f(D, "<", "2026-12-01"),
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
    return _client(graph, duckdb_connector, tmp_path, monkeypatch)


def _client(graph, connector, tmp_path, monkeypatch):
    monkeypatch.setenv("COSMOS_CONSOLE_ADMINS", "")
    engine = Engine(graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")}))
    engine._connectors["local"] = connector
    service = SemanticService(engine, audit_path=tmp_path / "audit.jsonl")
    settings = AuthSettings(
        dev_keys={
            "midwest": DevKey(subject="analyst@example.com", user={"region": "Midwest"}),
            "south": DevKey(subject="other@example.com", user={"region": "South"}),
        }
    )
    return TestClient(create_app(service, Authenticator(settings, graph.project.user_context)))


# The reference case reads data generated for a fixed day, so its period is fixed too, and its
# last day has orders after midnight (every demo order is placed between 07:00 and 22:59): an
# answer or a comparison that stopped at midnight of the last day would be caught.
ANCHOR = dt.date(2026, 12, 15)
PERIOD = {"start": "2026-11-01", "end": "2026-11-30"}


@pytest.fixture(scope="module")
def fixed_connector():
    connector = connect(DataSourceConfig(type="duckdb"))
    demo_data.load(connector, demo_data.generate(600, seed=7, anchor=ANCHOR))
    yield connector
    connector.close()


@pytest.fixture
def fixed_client(graph, fixed_connector, tmp_path, monkeypatch):
    return _client(graph, fixed_connector, tmp_path, monkeypatch)


def _last_month() -> dict[str, str]:
    """The last whole month (the session's demo data is anchored to today)."""
    end = dt.date.today().replace(day=1) - dt.timedelta(days=1)
    return {"start": end.replace(day=1).isoformat(), "end": end.isoformat()}


def _next_day(day: str) -> str:
    return (dt.date.fromisoformat(day) + dt.timedelta(days=1)).isoformat()


def _revenue(connector, period: dict[str, str], where: str = "") -> float:
    """Revenue of completed orders on the days of a period (both included), written by hand."""
    sql = (
        "SELECT COALESCE(SUM(o.amount), 0) AS v FROM public.orders o "
        "LEFT JOIN public.customers c ON o.customer_id = c.customer_id "
        f"WHERE o.status = 'completed' {where} "
        f"AND o.ordered_at >= TIMESTAMP '{period['start']} 00:00:00' "
        f"AND o.ordered_at < TIMESTAMP '{_next_day(period['end'])} 00:00:00'"
    )
    return float(connector.execute(sql).to_pylist()[0]["v"])


def _period_filters(period: dict[str, str]) -> list[dict]:
    """The days of a period on the timestamp itself: from midnight of the first day to
    midnight after the last, as an analyst writes it in the explorer."""
    return [
        {"dimension": "orders.ordered_at", "op": ">=", "value": period["start"]},
        {"dimension": "orders.ordered_at", "op": "<", "value": _next_day(period["end"])},
    ]


def _query(client, headers, period, metrics=("revenue",), extra_filters=(), time_filters=None):
    body = {
        "metrics": list(metrics),
        "dimensions": ["customers.state"],
        "filters": [
            *(time_filters if time_filters is not None else _period_filters(period)),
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


def _time_dimensions(client) -> list[str]:
    members = client.get("/v1/members", headers=MIDWEST).json()
    return [d["name"] for d in members["dimensions"] if d["type"] == "time"]


def _compare(call, client, answer) -> tuple[dict, dict]:
    """The comparison the answer's button opens, sent as the form sends it."""
    compare = call("compareWithPrevious", answer["evidence"], _time_dimensions(client))
    built = call("changeRequest", compare["prefill"] | {"limit": 100}, module="change")
    response = client.post("/v1/explain-change", headers=MIDWEST, json=built["request"])
    assert response.status_code == 200, response.text
    return compare, response.json()


def _by_state(answer) -> dict:
    return {row["customers__state"]: row["revenue"] for row in answer["rows"]}


SEGMENT = {"dimension": "customers.segment", "op": "is not null"}
SEGMENT_SQL = "AND c.region = 'Midwest' AND c.segment IS NOT NULL"


def test_the_fixed_period_ends_with_orders_after_midnight(fixed_connector):
    sql = (
        "SELECT COUNT(*) AS n, COALESCE(SUM(o.amount), 0) AS v FROM public.orders o "
        "JOIN public.customers c ON o.customer_id = c.customer_id "
        f"WHERE o.status = 'completed' {SEGMENT_SQL} "
        f"AND o.ordered_at > TIMESTAMP '{PERIOD['end']} 00:00:00' "
        f"AND o.ordered_at < TIMESTAMP '{_next_day(PERIOD['end'])} 00:00:00'"
    )
    (row,) = fixed_connector.execute(sql).to_pylist()
    assert row["n"] > 0 and row["v"] > 0


@pytest.mark.parametrize(
    "time_filters",
    [
        _period_filters(PERIOD),
        [
            {"dimension": "orders.ordered_at__day", "op": ">=", "value": PERIOD["start"]},
            {"dimension": "orders.ordered_at__day", "op": "<=", "value": PERIOD["end"]},
        ],
    ],
    ids=["timestamp half-open", "day grain closed"],
)
def test_the_comparison_runs_the_existing_endpoint_checked_by_hand(
    call, fixed_client, fixed_connector, time_filters
):
    # A filter on `customers` brings it into the period values too, so the caller's row
    # filter restricts every query of the comparison, as it restricted the answer.
    answer = _query(
        fixed_client, MIDWEST, PERIOD, extra_filters=[SEGMENT], time_filters=time_filters
    )
    shown = sum(_by_state(answer).values())
    assert shown == pytest.approx(_revenue(fixed_connector, PERIOD, SEGMENT_SQL), rel=1e-12)

    compare, result = _compare(call, fixed_client, answer)
    prefill = compare["prefill"]
    assert compare["unfiltered"] == []
    assert prefill["timeDimension"] == "orders.ordered_at"
    assert (prefill["afterStart"], prefill["afterEnd"]) == ("2026-11-01", "2026-11-30")
    assert (prefill["beforeStart"], prefill["beforeEnd"]) == ("2026-10-02", "2026-10-31")
    assert prefill["dimensions"] == ["customers.state"]
    assert prefill["filters"] == [
        {"dimension": "orders.status", "op": "=", "value": "completed"},
        SEGMENT,
    ]

    # The answer's number is the comparison's `after`; `before` is the previous period, by hand.
    before = {"start": prefill["beforeStart"], "end": prefill["beforeEnd"]}
    assert result["after"]["value"] == pytest.approx(shown, rel=1e-12)
    assert result["after"]["value"] == pytest.approx(
        _revenue(fixed_connector, PERIOD, SEGMENT_SQL), rel=1e-12
    )
    assert result["before"]["value"] == pytest.approx(
        _revenue(fixed_connector, before, SEGMENT_SQL), rel=1e-12
    )
    (split,) = result["breakdowns"]
    after_by_state = {v["value"]: v["after"] for v in split["values"] if "after" in v["present_in"]}
    assert after_by_state == pytest.approx(_by_state(answer), rel=1e-12)
    assert result["evidence"]["checks"]["contributions_sum_to_total"] is True
    assert [f["name"] for f in result["evidence"]["policies"]["row_filters"]] == ["by_region"]


@pytest.mark.parametrize(
    "time_filters",
    [
        [
            {"dimension": "orders.ordered_at", "op": ">=", "value": PERIOD["start"]},
            {"dimension": "orders.ordered_at", "op": "<=", "value": PERIOD["end"]},
        ],
        [{"dimension": "orders.ordered_at", "op": "=", "value": PERIOD["end"]}],
        [{"dimension": "orders.ordered_at__month", "op": "=", "value": PERIOD["start"]}],
        [
            {"dimension": "orders.ordered_at__week", "op": ">=", "value": PERIOD["start"]},
            {"dimension": "orders.ordered_at__week", "op": "<=", "value": PERIOD["end"]},
        ],
    ],
    ids=["timestamp <=", "timestamp =", "month =", "week bounds"],
)
def test_an_answer_whose_bounds_are_not_whole_days_is_not_compared(
    call, fixed_client, fixed_connector, time_filters
):
    answer = _query(
        fixed_client, MIDWEST, PERIOD, extra_filters=[SEGMENT], time_filters=time_filters
    )
    compare = call("compareWithPrevious", answer["evidence"], _time_dimensions(fixed_client))
    assert compare == {"problem": "period"}


def test_a_timestamp_closed_at_midnight_is_not_the_whole_last_day(fixed_client, fixed_connector):
    # Why `<=` on the timestamp is refused: on the fixed data it leaves out the last day's orders.
    stopped = [
        {"dimension": "orders.ordered_at", "op": ">=", "value": PERIOD["start"]},
        {"dimension": "orders.ordered_at", "op": "<=", "value": PERIOD["end"]},
    ]
    answer = _query(fixed_client, MIDWEST, PERIOD, extra_filters=[SEGMENT], time_filters=stopped)
    shown = sum(_by_state(answer).values())
    assert shown < _revenue(fixed_connector, PERIOD, SEGMENT_SQL)


def test_the_page_warns_when_the_row_filter_reached_the_answer_through_a_dimension(
    call, fixed_client, fixed_connector
):
    # Without a filter on `customers`, only the split reads it: the period values of the
    # comparison are revenue alone, which the region row filter does not restrict (DEC-83).
    answer = _query(fixed_client, MIDWEST, PERIOD)
    shown = sum(_by_state(answer).values())
    midwest = "AND c.region = 'Midwest'"
    assert shown == pytest.approx(_revenue(fixed_connector, PERIOD, midwest), rel=1e-12)

    compare, result = _compare(call, fixed_client, answer)
    assert compare["unfiltered"] == ["customers"]
    assert result["after"]["value"] == pytest.approx(_revenue(fixed_connector, PERIOD), rel=1e-12)
    assert result["after"]["value"] != pytest.approx(shown, rel=1e-9)
    assert result["evidence"]["checks"]["contributions_sum_to_total"] is False
