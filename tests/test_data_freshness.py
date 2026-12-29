"""Data freshness for agents (DEC-129): the MCP tool `data_freshness` and `GET /v1/freshness`
read the freshness the latest `cosmos check` recorded, as the console's Fresh badge does
(DEC-116), and run no query."""

from __future__ import annotations

import asyncio
import datetime as dt
import json

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from cosmos_semantic.api import create_app
from cosmos_semantic.auth import Authenticator, AuthSettings, DevKey
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.connectors import ConnectionsFile, DataSourceConfig
from cosmos_semantic.engine import Engine
from cosmos_semantic.evidence import EvidenceBuilder
from cosmos_semantic.loader import load_project
from cosmos_semantic.mcp_server import build_mcp
from cosmos_semantic.service import SemanticService
from cosmos_semantic.spec import Freshness
from cosmos_semantic.trust import local_today
from tests.conftest import EXAMPLE

# The runs log carries fixed timestamps; "today" is frozen to agree with them (DEC-189).
pytestmark = pytest.mark.usefixtures("frozen_today")

ANALYST = {"X-API-Key": "analyst"}
ADMIN = {"X-API-Key": "admin"}
SETTINGS = AuthSettings(
    dev_keys={
        "analyst": DevKey(subject="analyst@example.com", user={"region": "Midwest"}),
        "admin": DevKey(subject="admin@example.com", user={"region": "Midwest"}),
    }
)


def _graph(*, declare=True):
    project = load_project(EXAMPLE)
    if declare:
        ages = {"orders.ordered_at": "1 day", "customers.created_at": "2 weeks"}
        for model in project.semantic_models:
            for dim in model.dimensions:
                max_age = ages.get(f"{model.name}.{dim.name}")
                if max_age:
                    dim.freshness = Freshness(max_age=max_age)
    return compile_project(project)


@pytest.fixture(scope="module")
def declared():
    return _graph()


class _NoQueries:
    """A connector that fails the test if anything is queried."""

    def execute(self, *_args, **_kwargs):
        raise AssertionError("data_freshness must not query the data source")


def _service(graph, runs_path=None):
    engine = Engine(graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")}))
    engine._connectors["local"] = _NoQueries()
    return SemanticService(engine, runs_path=runs_path, admins={"admin@example.com"})


def _client(graph, runs_path=None):
    service = _service(graph, runs_path)
    return TestClient(create_app(service, Authenticator(SETTINGS, graph.project.user_context)))


def _write_runs(path, graph, *entries, at="2026-12-24T09:00:00+00:00", model_hash=None):
    run = {
        "event": "check",
        "at": at,
        "run_id": "run_1",
        "model_hash": model_hash or EvidenceBuilder(graph).model_hash,
        "freshness_mode": "fail",
        "rule_tests": {"total": 0, "passed": 0, "failed": 0, "failures": []},
        "reconciliations": [],
        "freshness": list(entries),
    }
    path.write_text(json.dumps(run) + "\n", encoding="utf-8")
    return path


def _entry(model, member, max_age, days, status, *, as_of, through=None, **extra):
    entry = {
        "model": model,
        "time_dimension": member,
        "max_age": max_age,
        "max_age_days": days,
        "status": status,
        "as_of": as_of.isoformat(),
        **extra,
    }
    if through is not None:
        entry["data_through"] = through.isoformat()
        entry["age_days"] = (as_of - through).days
    return entry


def test_requires_the_same_credentials_as_other_routes(declared):
    client = _client(declared)
    response = client.get("/v1/freshness")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert client.get("/v1/freshness", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/v1/freshness", headers=ANALYST).status_code == 200


def test_without_auth_configured_it_is_refused(declared):
    client = TestClient(create_app(_service(declared), None))
    assert client.get("/v1/freshness").status_code == 401


def test_without_a_check_everything_is_unknown(declared, tmp_path):
    client = _client(declared, tmp_path / "missing.jsonl")
    body = client.get("/v1/freshness", headers=ANALYST).json()
    assert body["status"] == "unknown"
    assert body["reason"] == "freshness_not_checked"
    assert body["checked_at"] is None
    assert body["today"] == local_today(declared).isoformat()
    assert [m["model"] for m in body["models"]] == ["customers", "orders"]
    for model in body["models"]:
        assert model["status"] == "unknown"
        assert model["reason"] == "freshness_not_checked"
        assert model["checked_at"] is model["data_through"] is model["age_days"] is None
    assert "customers" not in body["undeclared"] and "orders" not in body["undeclared"]
    assert "products" in body["undeclared"]


def test_no_model_declares_freshness(tmp_path):
    body = _client(_graph(declare=False)).get("/v1/freshness", headers=ANALYST).json()
    assert body["status"] == "unknown"
    assert body["reason"] == "freshness_not_declared"
    assert body["models"] == []


def test_reads_the_latest_check_as_the_fresh_badge_does(declared, tmp_path):
    today = local_today(declared)
    runs = _write_runs(
        tmp_path / "runs.jsonl",
        declared,
        _entry("orders", "orders.ordered_at", "1 day", 1, "ok", as_of=today, through=today),
        _entry(
            "customers",
            "customers.created_at",
            "2 weeks",
            14,
            "skipped",
            as_of=today,
            reason="row_filters_need_user",
            detail="a row filter needs a user attribute",
        ),
    )
    client = _client(declared, runs)
    body = client.get("/v1/freshness", headers=ANALYST).json()
    models = {m["model"]: m for m in body["models"]}
    assert models["orders"] == {
        "model": "orders",
        "time_dimension": "orders.ordered_at",
        "max_age": "1 day",
        "status": "yes",
        "reason": "fresh_through",
        "checked_at": "2026-12-24T09:00:00+00:00",
        "checked_on": today.isoformat(),
        "data_through": today.isoformat(),
        "age_days": 0,
    }
    assert models["customers"]["status"] == "unknown"
    assert models["customers"]["reason"] == "freshness_needs_user"
    assert models["customers"]["checked_at"] is None
    # The worst declared model decides, as for the badge.
    assert body["status"] == "unknown" and "reason" not in body
    assert body["checked_at"] == "2026-12-24T09:00:00+00:00"
    # The console's Fresh badge says the same for a metric that reads `orders` only.
    items = client.get("/v1/console/catalog", headers=ANALYST).json()["items"]
    revenue = next(i for i in items if i["id"] == "metric:completed_revenue")
    fresh = next(b for b in revenue["trust"] if b["badge"] == "fresh")
    assert fresh["status"] == models["orders"]["status"]
    assert fresh["reasons"][0]["code"] == models["orders"]["reason"]
    assert fresh["reasons"][0]["data_through"] == models["orders"]["data_through"]


def test_stale_failed_and_changed_model(declared, tmp_path):
    today = local_today(declared)
    stale = _entry(
        "orders",
        "orders.ordered_at",
        "1 day",
        1,
        "stale",
        as_of=today,
        through=today - dt.timedelta(days=5),
    )
    body = _client(declared, _write_runs(tmp_path / "a.jsonl", declared, stale))
    body = body.get("/v1/freshness", headers=ANALYST).json()
    orders = next(m for m in body["models"] if m["model"] == "orders")
    assert (orders["status"], orders["reason"], orders["age_days"]) == ("no", "stale_at_check", 5)
    assert body["status"] == "no"

    failed = _entry(
        "orders",
        "orders.ordered_at",
        "1 day",
        1,
        "error",
        as_of=today,
        detail="CatalogException: Table public.orders does not exist",
    )
    for headers in (ANALYST, ADMIN):
        client = _client(declared, _write_runs(tmp_path / "b.jsonl", declared, failed))
        response = client.get("/v1/freshness", headers=headers)
        orders = next(m for m in response.json()["models"] if m["model"] == "orders")
        assert (orders["status"], orders["reason"]) == ("warn", "freshness_check_failed")
        # A database message is never returned, not even to admins.
        assert "detail" not in orders and "CatalogException" not in response.text

    fresh = _entry("orders", "orders.ordered_at", "1 day", 1, "ok", as_of=today, through=today)
    runs = _write_runs(tmp_path / "c.jsonl", declared, fresh, model_hash="older")
    body = _client(declared, runs).get("/v1/freshness", headers=ANALYST).json()
    orders = next(m for m in body["models"] if m["model"] == "orders")
    assert (orders["status"], orders["reason"]) == ("warn", "fresh_through_model_changed")

    old = _entry(
        "orders",
        "orders.ordered_at",
        "1 day",
        1,
        "ok",
        as_of=today - dt.timedelta(days=3),
        through=today - dt.timedelta(days=3),
    )
    body = _client(declared, _write_runs(tmp_path / "d.jsonl", declared, old))
    orders = next(
        m
        for m in body.get("/v1/freshness", headers=ANALYST).json()["models"]
        if m["model"] == "orders"
    )
    assert (orders["status"], orders["reason"]) == ("unknown", "freshness_record_old")
    assert orders["data_through"] is None


def test_the_day_of_a_model_whose_row_filters_need_a_user_is_withheld(declared, tmp_path):
    """`customers` filters by `$user.region`: a day measured with no user context (before the
    filter was added) cannot stand for every user, as on the Checks page."""
    today = local_today(declared)
    entry = _entry(
        "customers",
        "customers.created_at",
        "2 weeks",
        14,
        "ok",
        as_of=today,
        through=today - dt.timedelta(days=2),
    )
    client = _client(declared, _write_runs(tmp_path / "runs.jsonl", declared, entry))
    for headers in (ANALYST, ADMIN):
        response = client.get("/v1/freshness", headers=headers)
        customers = next(m for m in response.json()["models"] if m["model"] == "customers")
        assert customers["status"] == "yes"
        assert customers["data_through"] is None and customers["age_days"] is None
        assert customers["withheld"] == "row_filters"
        # "Today" is frozen on the run's day, so the withheld day cannot be its timestamp.
        assert (today - dt.timedelta(days=2)).isoformat() not in response.text


def test_an_unreadable_runs_log_is_unknown(declared, tmp_path):
    runs = tmp_path / "runs.jsonl"
    runs.write_text("{not json\n", encoding="utf-8")
    body = _client(declared, runs).get("/v1/freshness", headers=ANALYST).json()
    assert body["status"] == "unknown"
    assert body["reason"] == "runs_log_unreadable"
    assert all(m["reason"] == "freshness_not_checked" for m in body["models"])


# A malformed line after a valid check run (DEC-175): not JSON, not an object, or a check
# record of the wrong shape. Each carries a marker that must never reach a response.
MALFORMED = [
    pytest.param('{"event": "check", "secret": "SECRET-MARKER"\n', id="not-json"),
    pytest.param('["SECRET-MARKER"]\n', id="array"),
    pytest.param('"SECRET-MARKER"\n', id="string"),
    pytest.param('{"event": "check", "freshness": "SECRET-MARKER"}\n', id="freshness-not-list"),
    pytest.param('{"event": "check", "freshness": ["SECRET-MARKER"]}\n', id="entry-not-object"),
    pytest.param(
        '{"event": "check", "freshness": [{"model": ["SECRET-MARKER"], "status": "ok"}]}\n',
        id="model-not-string",
    ),
    pytest.param(
        '{"event": "check", "reconciliations": [{"id": "SECRET-MARKER", "metrics": 1}]}\n',
        id="case-wrong-shape",
    ),
    pytest.param(
        '{"event": "check", "reconciliations": [{"id": "SECRET-MARKER", "metrics": []}]}\n',
        id="case-without-outcome",
    ),
]


def _with_malformed_line(path, graph, line):
    today = local_today(graph)
    _write_runs(
        path,
        graph,
        _entry("orders", "orders.ordered_at", "1 day", 1, "ok", as_of=today, through=today),
    )
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)
    return path


def test_read_runs_refuses_a_malformed_line_without_quoting_it(tmp_path):
    from cosmos_semantic.checks import RunsLogError, read_runs

    path = tmp_path / "runs.jsonl"
    path.write_text('{"event": "note"}\n{"secret": "SECRET-MARKER"\n', encoding="utf-8")
    with pytest.raises(RunsLogError) as info:
        list(read_runs(path))
    assert isinstance(info.value, ValueError)
    assert "line 2" in str(info.value)
    assert "SECRET-MARKER" not in str(info.value) and str(tmp_path) not in str(info.value)
    assert info.value.__cause__ is None and info.value.__suppress_context__


@pytest.mark.parametrize("line", MALFORMED)
def test_a_malformed_line_makes_the_runs_log_unreadable(declared, tmp_path, line, caplog):
    runs = _with_malformed_line(tmp_path / "runs.jsonl", declared, line)
    response = _client(declared, runs).get("/v1/freshness", headers=ANALYST)
    assert response.status_code == 200
    body = response.json()
    # The valid run before the bad line is not used: it may not be the latest.
    assert (body["status"], body["reason"]) == ("unknown", "runs_log_unreadable")
    assert body["checked_at"] is None
    assert all(m["reason"] == "freshness_not_checked" for m in body["models"])
    assert "SECRET-MARKER" not in response.text and str(tmp_path) not in response.text
    assert "SECRET-MARKER" not in caplog.text and str(tmp_path) not in caplog.text


@pytest.mark.parametrize("line", MALFORMED)
def test_a_malformed_line_makes_the_fresh_badge_unknown(declared, tmp_path, line, caplog):
    runs = _with_malformed_line(tmp_path / "runs.jsonl", declared, line)
    response = _client(declared, runs).get("/v1/console/catalog", headers=ANALYST)
    assert response.status_code == 200
    items = {i["id"]: i for i in response.json()["items"]}
    revenue = items["metric:completed_revenue"]
    badges = {b["badge"]: b for b in revenue["trust"]}
    assert badges["fresh"] == {
        "badge": "fresh",
        "status": "unknown",
        "reasons": [{"code": "runs_log_unreadable"}],
    }
    assert badges["reconciled"]["reasons"] == [{"code": "runs_log_unreadable"}]
    assert revenue["state"] == "unchecked"
    assert revenue["reasons"] == [{"code": "runs_log_unreadable"}]
    assert "SECRET-MARKER" not in response.text and str(tmp_path) not in response.text
    assert "SECRET-MARKER" not in caplog.text and str(tmp_path) not in caplog.text


# -- MCP ------------------------------------------------------------------------------


def _call(server, tool: str, **arguments):
    async def run():
        async with Client(server) as client:
            return await client.call_tool(tool, arguments)

    result = asyncio.run(run())
    if result.structured_content is not None:
        return result.structured_content
    return json.loads(result.content[0].text)


def test_mcp_tool_matches_the_rest_endpoint(declared, tmp_path, monkeypatch):
    today = local_today(declared)
    runs = _write_runs(
        tmp_path / "runs.jsonl",
        declared,
        _entry("orders", "orders.ordered_at", "1 day", 1, "ok", as_of=today, through=today),
    )
    service = _service(declared, runs)
    authenticator = Authenticator(SETTINGS, declared.project.user_context)
    server = build_mcp(service, authenticator)

    monkeypatch.delenv("COSMOS_API_KEY", raising=False)
    assert _call(server, "data_freshness")["error"] == "AuthError"
    monkeypatch.setenv("COSMOS_API_KEY", "wrong")
    assert _call(server, "data_freshness")["error"] == "AuthError"

    monkeypatch.setenv("COSMOS_API_KEY", "analyst")
    answer = _call(server, "data_freshness")
    rest = TestClient(create_app(service, authenticator)).get("/v1/freshness", headers=ANALYST)
    assert answer == rest.json()
    orders = next(m for m in answer["models"] if m["model"] == "orders")
    assert (orders["status"], orders["data_through"]) == ("yes", today.isoformat())


def test_mcp_tool_without_a_check_is_unknown(declared, tmp_path, monkeypatch):
    server = build_mcp(
        _service(declared, tmp_path / "missing.jsonl"),
        Authenticator(SETTINGS, declared.project.user_context),
    )
    monkeypatch.setenv("COSMOS_API_KEY", "analyst")
    answer = _call(server, "data_freshness")
    assert (answer["status"], answer["reason"]) == ("unknown", "freshness_not_checked")


@pytest.mark.parametrize("line", MALFORMED)
def test_mcp_tool_with_a_malformed_line_is_unreadable(declared, tmp_path, monkeypatch, line):
    runs = _with_malformed_line(tmp_path / "runs.jsonl", declared, line)
    service = _service(declared, runs)
    authenticator = Authenticator(SETTINGS, declared.project.user_context)
    monkeypatch.setenv("COSMOS_API_KEY", "analyst")
    answer = _call(build_mcp(service, authenticator), "data_freshness")
    assert (answer["status"], answer["reason"]) == ("unknown", "runs_log_unreadable")
    assert "error" not in answer
    text = json.dumps(answer)
    assert "SECRET-MARKER" not in text and str(tmp_path) not in text
    rest = TestClient(create_app(service, authenticator)).get("/v1/freshness", headers=ANALYST)
    assert answer == rest.json()
