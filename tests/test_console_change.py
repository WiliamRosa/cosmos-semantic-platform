"""DEC-88: "Why did this change?" on the console's Explore page.

The page builds the body of the existing `POST /v1/explain-change` and shows its answer with
the pure helpers in ``console/app/explore/change.ts``. The repository has no JavaScript test
runner, so these tests run that file as it is with Node (``--experimental-strip-types``), like
``tests/test_console_download.py``, and are skipped when Node is missing or too old.

The reference case sends the request the helper builds to the endpoint, as an analyst whose
row filter keeps one region, turns the answer into the page's rows with the helper, and checks
every number shown against hand-written SQL on DuckDB: the rows show the endpoint's numbers
unchanged (the share of the change included, which the endpoint computes), `other` sums the
values past the limit, and each of the four query links opens an audited answer that replays."""

from __future__ import annotations

import datetime as dt
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cosmos_semantic.api import create_app
from cosmos_semantic.auth import Authenticator, AuthSettings, DevKey
from cosmos_semantic.connectors import ConnectionsFile, DataSourceConfig
from cosmos_semantic.engine import Engine
from cosmos_semantic.service import SemanticService

CHANGE_TS = Path(__file__).resolve().parents[1] / "console" / "app" / "explore" / "change.ts"

# Reads a list of [function, args] calls on stdin and prints their results as JSON.
DRIVER = """
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const helpers = await import(pathToFileURL(process.argv[1]).href);
const calls = JSON.parse(readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => helpers[fn](...args))));
"""

MIDWEST = {"X-API-Key": "midwest"}
# Brings `customers` into the totals too, so the row filter applies to all four queries.
REGION_KNOWN = {"dimension": "customers.region", "op": "is not null"}


def _run(node: str, calls: list) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            node,
            "--experimental-strip-types",
            "--no-warnings",
            "--input-type=module",
            "-e",
            DRIVER,
            str(CHANGE_TS),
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
    def _call(fn: str, *args):
        done = _run(node, [[fn, list(args)]])
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)[0]

    return _call


def _form(**overrides) -> dict:
    form = {
        "metric": "revenue",
        "timeDimension": "",
        "beforeStart": "2026-10-01",
        "beforeEnd": "2026-10-31",
        "afterStart": "2026-11-01",
        "afterEnd": "2026-11-30",
        "dimensions": ["orders.status"],
        "limit": 20,
    }
    return form | overrides


def test_the_request_is_the_endpoint_body(call):
    assert call("changeRequest", _form()) == {
        "request": {
            "metric": "revenue",
            "before": {"start": "2026-10-01", "end": "2026-10-31"},
            "after": {"start": "2026-11-01", "end": "2026-11-30"},
            "dimensions": ["orders.status"],
            "limit": 20,
        }
    }
    built = call(
        "changeRequest",
        _form(
            timeDimension="orders.ordered_at",
            dimensions=["orders.status", "customers.region", "orders.status"],
            filters=[REGION_KNOWN],
            limit=5,
        ),
    )["request"]
    assert built["time_dimension"] == "orders.ordered_at"
    assert built["dimensions"] == ["orders.status", "customers.region"]  # named once
    assert built["filters"] == [REGION_KNOWN] and built["limit"] == 5


@pytest.mark.parametrize(
    ("overrides", "problem"),
    [
        ({"metric": ""}, "metric"),
        ({"beforeStart": ""}, "dates"),
        ({"afterEnd": "2026-02-30"}, "dates"),
        ({"beforeStart": "2026/10/01"}, "dates"),
        ({"beforeStart": "2026-11-01", "beforeEnd": "2026-10-31"}, "period_order"),
        ({"dimensions": []}, "dimensions"),
        ({"dimensions": ["a.b", "a.c", "a.d", "a.e"]}, "too_many"),
        ({"limit": 0}, "limit"),
        ({"limit": 101}, "limit"),
        ({"limit": 2.5}, "limit"),
    ],
)
def test_a_form_sure_to_be_refused_is_not_sent(call, overrides, problem):
    assert call("changeRequest", _form(**overrides)) == {"problem": problem}


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        ("2026-12-07", ("2026-10-01", "2026-10-31", "2026-11-01", "2026-11-30")),
        ("2026-01-15", ("2025-11-01", "2025-11-30", "2025-12-01", "2025-12-31")),
        ("2024-03-31", ("2024-01-01", "2024-01-31", "2024-02-01", "2024-02-29")),
    ],
)
def test_default_periods_are_the_two_previous_months(call, today, expected):
    got = call("previousMonths", today)
    assert (got["beforeStart"], got["beforeEnd"], got["afterStart"], got["afterEnd"]) == expected


def test_rows_pass_the_numbers_through_and_add_other(call):
    breakdown = {
        "dimension": "orders.status",
        "values": [
            {
                "value": "completed",
                "before": 10,
                "after": 40,
                "change": 30,
                "share_of_change": 0.75,
                "present_in": ["before", "after"],
            },
            {
                "value": None,
                "before": 0,
                "after": 0.1,
                "change": 0.1,
                "share_of_change": 0.0025,
                "present_in": ["after"],
            },
            {
                "value": True,
                "before": 5,
                "after": 0,
                "change": -5,
                "share_of_change": None,
                "present_in": ["before"],
            },
        ],
        "other": {"values": 4, "before": 1, "after": 2, "change": 1, "share_of_change": 0.025},
        "value_count": 7,
    }
    rows = call("changeRows", breakdown)
    assert [(r["kind"], r["rank"], r["label"], r["only_in"]) for r in rows] == [
        ("value", 1, "completed", None),
        ("value", 2, None, "after"),
        ("value", 3, "true", "before"),
        ("other", None, None, None),
    ]
    for row, source in zip(rows, [*breakdown["values"], breakdown["other"]], strict=True):
        for key in ("before", "after", "change", "share_of_change"):
            assert row[key] == source[key]
    assert rows[-1]["values"] == 4
    assert call("changeRows", breakdown | {"other": None})[-1]["kind"] == "value"
    assert [call("sharePercent", s) for s in (0.25, None, -1.5)] == [25, None, -150]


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


def _hand_written(connector, column: str, period: dict[str, str]) -> dict[str, float]:
    """Revenue of the Midwest customers by `column` in a period, written by hand."""
    end = (dt.date.fromisoformat(period["end"]) + dt.timedelta(days=1)).isoformat()
    sql = (
        f"SELECT {column}, SUM(o.amount) FROM public.orders o "
        "JOIN public.customers c ON o.customer_id = c.customer_id "
        f"WHERE c.region = 'Midwest' AND o.ordered_at >= DATE '{period['start']}' "
        f"AND o.ordered_at < DATE '{end}' GROUP BY {column}"
    )
    return {k: float(v) for k, v in (tuple(r.values()) for r in connector.execute(sql).to_pylist())}


@pytest.fixture
def client(graph, duckdb_connector, tmp_path, monkeypatch):
    monkeypatch.setenv("COSMOS_CONSOLE_ADMINS", "")
    engine = Engine(graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")}))
    engine._connectors["local"] = duckdb_connector
    service = SemanticService(engine, audit_path=tmp_path / "audit.jsonl")
    settings = AuthSettings(
        dev_keys={"midwest": DevKey(subject="analyst@example.com", user={"region": "Midwest"})}
    )
    return TestClient(create_app(service, Authenticator(settings, graph.project.user_context)))


def test_the_page_shows_the_endpoint_numbers_checked_by_hand(call, client, duckdb_connector):
    before, after = _months()
    built = call(
        "changeRequest",
        _form(
            beforeStart=before["start"],
            beforeEnd=before["end"],
            afterStart=after["start"],
            afterEnd=after["end"],
            dimensions=["customers.state", "orders.status"],
            filters=[REGION_KNOWN],
            limit=2,
        ),
    )
    response = client.post("/v1/explain-change", headers=MIDWEST, json=built["request"])
    assert response.status_code == 200, response.text
    result = response.json()

    # The periods' values and the change, by hand (the row filter keeps the Midwest only).
    by_status = {
        side: _hand_written(duckdb_connector, "o.status", p)
        for side, p in (("before", before), ("after", after))
    }
    total = {side: sum(v.values()) for side, v in by_status.items()}
    assert result["before"]["value"] == pytest.approx(total["before"], rel=1e-12)
    assert result["after"]["value"] == pytest.approx(total["after"], rel=1e-12)
    total_change = total["after"] - total["before"]
    assert result["change"] == pytest.approx(total_change, rel=1e-9)

    for breakdown in result["breakdowns"]:
        column = {"customers.state": "c.state", "orders.status": "o.status"}[breakdown["dimension"]]
        hand = {
            side: _hand_written(duckdb_connector, column, p)
            for side, p in (("before", before), ("after", after))
        }
        values = set(hand["before"]) | set(hand["after"])
        assert breakdown["value_count"] == len(values) > 2
        rows = call("changeRows", breakdown)
        listed, other = rows[:-1], rows[-1]
        assert len(listed) == 2 and other["kind"] == "other"
        assert other["values"] == len(values) - 2
        # Each row shows the endpoint's number, which is the hand-written one.
        for row, source in zip(listed, breakdown["values"], strict=True):
            for key in ("before", "after", "change", "share_of_change"):
                assert row[key] == source[key]
            b, a = hand["before"].get(row["label"], 0.0), hand["after"].get(row["label"], 0.0)
            assert row["before"] == pytest.approx(b, rel=1e-12)
            assert row["after"] == pytest.approx(a, rel=1e-12)
            assert row["change"] == pytest.approx(a - b, rel=1e-9, abs=1e-6)
            assert row["share_of_change"] == pytest.approx((a - b) / total_change, rel=1e-9)
        # `other` sums the values past the limit, by hand too.
        rest = values - {r["label"] for r in listed}
        rest_before = sum(hand["before"].get(v, 0.0) for v in rest)
        rest_after = sum(hand["after"].get(v, 0.0) for v in rest)
        assert other["before"] == pytest.approx(rest_before, rel=1e-9)
        assert other["after"] == pytest.approx(rest_after, rel=1e-9)
        assert other["share_of_change"] == pytest.approx(
            (rest_after - rest_before) / total_change, rel=1e-9, abs=1e-12
        )
        # The listed values are the largest contributions, largest first.
        sizes = [abs(r["change"]) for r in listed]
        assert sizes == sorted(sizes, reverse=True)
        assert min(sizes) >= max(
            abs(hand["after"].get(v, 0.0) - hand["before"].get(v, 0.0)) for v in rest
        )

    checks = result["evidence"]["checks"]
    assert checks["contributions_sum_to_total"] is True

    # Each of the four queries links to its audited answer, which replays identically.
    links = call("queryLinks", result)
    ids = result["evidence"]["query_ids"]
    assert [link["role"] for link in links] == ["before", "after", "before_total", "after_total"]
    for link in links:
        assert link["queryId"] == ids[link["role"]]
        assert link["href"] == f"/answers/?id={ids[link['role']]}"
        answer = client.get(f"/v1/console/answers/{link['queryId']}", headers=MIDWEST)
        assert answer.status_code == 200, answer.text
        assert answer.json()["user_context"] == {"region": "Midwest"}
        replay = client.post(f"/v1/replay/{link['queryId']}", headers=MIDWEST)
        assert replay.status_code == 200 and replay.json()["verdict"] == "identical"


def test_answer_links_escape_the_query_id(call):
    assert call("answerHref", "a b/c?d") == "/answers/?id=a%20b%2Fc%3Fd"
