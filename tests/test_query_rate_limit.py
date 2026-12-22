"""DEC-158: a per-caller rate limit on queries over REST and MCP (``COSMOS_QUERY_RATE_LIMIT``).

Each caller (API key or OIDC subject, or the anonymous caller) has a token bucket; `query`,
`dimension_values` and `explain_change` take one token per request. Over the limit, REST
answers 429 with `Retry-After` and MCP tools answer an error; every refusal is audited.
Showing SQL does not reach the database and is not limited. Off by default."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import threading

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from cosmos_semantic.api import create_app
from cosmos_semantic.auth import Authenticator, AuthSettings, DevKey
from cosmos_semantic.connectors import ConnectionsFile, DataSourceConfig
from cosmos_semantic.engine import Engine
from cosmos_semantic.errors import ModelError, RateLimitError
from cosmos_semantic.mcp_server import build_mcp
from cosmos_semantic.planner import Principal, QueryRequest
from cosmos_semantic.service import QueryRateLimiter, SemanticService

REQUEST = {"metrics": ["order_count"], "dimensions": ["orders.status"]}


def _months() -> tuple[dict[str, str], dict[str, str]]:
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


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _service(graph, duckdb_connector, tmp_path, limit: str | None) -> SemanticService:
    engine = Engine(graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")}))
    engine._connectors["local"] = duckdb_connector
    return SemanticService(
        engine, audit_path=tmp_path / "audit.jsonl", admins=set(), query_rate_limit=limit
    )


def _authenticator(graph) -> Authenticator:
    settings = AuthSettings(
        dev_keys={
            "key-a": DevKey(subject="a@example.com", user={"region": "Midwest"}),
            "key-b": DevKey(subject="b@example.com", user={"region": "Midwest"}),
        }
    )
    return Authenticator(settings, graph.project.user_context)


def _limited(service: SemanticService, count: int, period: float) -> Clock:
    clock = Clock()
    service.query_limiter = QueryRateLimiter(count, period, clock=clock)
    return clock


def _refusals(service) -> list[dict]:
    lines = service.audit_path.read_text(encoding="utf-8").splitlines()
    return [r for r in map(json.loads, lines) if (r["error"] or "").startswith("RateLimitError")]


def _call(server, tool: str, **arguments):
    async def run():
        async with Client(server) as client:
            return await client.call_tool(tool, arguments)

    result = asyncio.run(run())
    if result.structured_content is not None:
        return result.structured_content
    return json.loads(result.content[0].text)


# -- configuration -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "count", "period"),
    [("60/minute", 60, 60.0), ("5/second", 5, 1.0), (" 1000 / Hour ", 1000, 3600.0)],
)
def test_the_limit_is_read_from_the_environment(
    graph, duckdb_connector, tmp_path, monkeypatch, raw, count, period
):
    monkeypatch.setenv("COSMOS_QUERY_RATE_LIMIT", raw)
    limiter = _service(graph, duckdb_connector, tmp_path, None).query_limiter
    assert limiter is not None
    assert (limiter.count, limiter.period) == (count, period)


@pytest.mark.parametrize("raw", ["60", "60/day", "0/minute", "-1/minute", "a/minute", "1.5/second"])
def test_an_invalid_limit_fails_at_startup(graph, duckdb_connector, tmp_path, monkeypatch, raw):
    monkeypatch.setenv("COSMOS_QUERY_RATE_LIMIT", raw)
    with pytest.raises(ModelError, match="COSMOS_QUERY_RATE_LIMIT"):
        _service(graph, duckdb_connector, tmp_path, None)


def test_off_by_default(graph, duckdb_connector, tmp_path, monkeypatch):
    monkeypatch.delenv("COSMOS_QUERY_RATE_LIMIT", raising=False)
    service = _service(graph, duckdb_connector, tmp_path, None)
    assert service.query_limiter is None
    client = TestClient(create_app(service, _authenticator(graph)))
    for _ in range(30):
        response = client.post("/v1/query", headers={"X-API-Key": "key-a"}, json=REQUEST)
        assert response.status_code == 200
    assert not _refusals(service)


# -- REST ------------------------------------------------------------------------------------


def test_rest_query_over_the_limit_is_a_429_with_retry_after(graph, duckdb_connector, tmp_path):
    service = _service(graph, duckdb_connector, tmp_path, "")
    clock = _limited(service, 2, 60.0)
    client = TestClient(create_app(service, _authenticator(graph)))
    a = {"X-API-Key": "key-a"}
    assert client.post("/v1/query", headers=a, json=REQUEST).status_code == 200
    assert client.post("/v1/query", headers=a, json=REQUEST).status_code == 200
    over = client.post("/v1/query", headers=a, json=REQUEST)
    assert over.status_code == 429
    assert over.json()["error"] == "RateLimitError"
    assert "2/minute" in over.json()["detail"]
    # Two per minute: one token back every 30 seconds.
    assert over.headers["Retry-After"] == "30"
    clock.now += 10
    again = client.post("/v1/query", headers=a, json=REQUEST)
    assert again.status_code == 429 and again.headers["Retry-After"] == "20"
    clock.now += 20
    assert client.post("/v1/query", headers=a, json=REQUEST).status_code == 200

    refusals = _refusals(service)
    assert len(refusals) == 2
    assert all(r["event"] == "query" and r["outcome"] == "error" for r in refusals)
    assert refusals[0]["principal"]["subject"] == "a@example.com"
    assert refusals[0]["request"]["metrics"] == ["order_count"]
    # Refused before anything was compiled or run.
    assert refusals[0]["sql"] is None and refusals[0]["row_count"] is None


def test_retry_after_rounds_up_to_whole_seconds(graph, duckdb_connector, tmp_path):
    service = _service(graph, duckdb_connector, tmp_path, "")
    clock = _limited(service, 1, 3600.0)
    client = TestClient(create_app(service, _authenticator(graph)))
    a = {"X-API-Key": "key-a"}
    assert client.post("/v1/query", headers=a, json=REQUEST).status_code == 200
    clock.now += 0.4
    over = client.post("/v1/query", headers=a, json=REQUEST)
    assert over.status_code == 429 and over.headers["Retry-After"] == "3600"


def test_callers_have_separate_limits(graph, duckdb_connector, tmp_path):
    service = _service(graph, duckdb_connector, tmp_path, "")
    _limited(service, 1, 60.0)
    client = TestClient(create_app(service, _authenticator(graph)))
    a, b = {"X-API-Key": "key-a"}, {"X-API-Key": "key-b"}
    assert client.post("/v1/query", headers=a, json=REQUEST).status_code == 200
    assert client.post("/v1/query", headers=a, json=REQUEST).status_code == 429
    assert client.post("/v1/query", headers=b, json=REQUEST).status_code == 200
    assert client.post("/v1/query", headers=b, json=REQUEST).status_code == 429


def test_the_anonymous_caller_is_limited(graph, duckdb_connector, tmp_path):
    service = _service(graph, duckdb_connector, tmp_path, "")
    _limited(service, 1, 60.0)
    client = TestClient(create_app(service, None, allow_anonymous=True))
    assert client.post("/v1/query", json=REQUEST).status_code == 200
    assert client.post("/v1/query", json=REQUEST).status_code == 429


def test_show_sql_is_not_limited(graph, duckdb_connector, tmp_path, monkeypatch):
    service = _service(graph, duckdb_connector, tmp_path, "")
    _limited(service, 1, 60.0)
    client = TestClient(create_app(service, _authenticator(graph)))
    a = {"X-API-Key": "key-a"}
    assert client.post("/v1/query", headers=a, json=REQUEST).status_code == 200
    assert client.post("/v1/query", headers=a, json=REQUEST).status_code == 429
    for _ in range(5):
        assert client.post("/v1/sql", headers=a, json=REQUEST).status_code == 200
    monkeypatch.setenv("COSMOS_API_KEY", "key-a")
    server = build_mcp(service, _authenticator(graph))
    shown = _call(server, "show_sql", metrics=["order_count"])
    assert "error" not in shown and shown["sql"]


def test_rest_values_and_explain_change_share_the_callers_limit(graph, duckdb_connector, tmp_path):
    service = _service(graph, duckdb_connector, tmp_path, "")
    _limited(service, 2, 60.0)
    client = TestClient(create_app(service, _authenticator(graph)))
    a = {"X-API-Key": "key-a"}
    assert client.get("/v1/dimensions/orders.status/values", headers=a).status_code == 200
    body = {"metric": "revenue", "before": BEFORE, "after": AFTER, "dimensions": ["orders.status"]}
    # One explain_change counts once, although it runs four queries.
    assert client.post("/v1/explain-change", headers=a, json=body).status_code == 200
    over = client.post("/v1/explain-change", headers=a, json=body)
    assert over.status_code == 429 and over.headers["Retry-After"] == "30"
    values = client.get("/v1/dimensions/orders.status/values", headers=a)
    assert values.status_code == 429
    assert [r["event"] for r in _refusals(service)] == ["explain_change", "dimension_values"]


# -- MCP -------------------------------------------------------------------------------------


def test_mcp_tools_over_the_limit_answer_an_error(graph, duckdb_connector, tmp_path, monkeypatch):
    service = _service(graph, duckdb_connector, tmp_path, "")
    _limited(service, 1, 60.0)
    server = build_mcp(service, _authenticator(graph))
    monkeypatch.setenv("COSMOS_API_KEY", "key-a")
    first = _call(server, "query", metrics=["order_count"])
    assert "error" not in first and first["row_count"] == 1
    for tool, arguments in [
        ("query", {"metrics": ["order_count"]}),
        ("dimension_values", {"name": "orders.status"}),
        (
            "explain_change",
            {
                "metric": "revenue",
                "before": BEFORE,
                "after": AFTER,
                "dimensions": ["orders.status"],
            },
        ),
    ]:
        refused = _call(server, tool, **arguments)
        assert refused["error"] == "RateLimitError", tool
        assert "try again in 60 seconds" in refused["detail"]
        assert refused["retry_after_seconds"] == 60
    assert [r["event"] for r in _refusals(service)] == [
        "query",
        "dimension_values",
        "explain_change",
    ]
    assert all(r["principal"]["channel"] == "mcp" for r in _refusals(service))

    # Another caller still has its own token.
    monkeypatch.setenv("COSMOS_API_KEY", "key-b")
    assert "error" not in _call(server, "query", metrics=["order_count"])


def test_rest_and_mcp_share_one_bucket_per_caller(graph, duckdb_connector, tmp_path, monkeypatch):
    service = _service(graph, duckdb_connector, tmp_path, "")
    _limited(service, 1, 60.0)
    client = TestClient(create_app(service, _authenticator(graph)))
    server = build_mcp(service, _authenticator(graph))
    assert client.post("/v1/query", headers={"X-API-Key": "key-a"}, json=REQUEST).status_code == 200
    monkeypatch.setenv("COSMOS_API_KEY", "key-a")
    assert _call(server, "query", metrics=["order_count"])["error"] == "RateLimitError"


# -- the limiter -------------------------------------------------------------------------------


def test_the_bucket_refills_at_the_rate_and_never_beyond_its_size():
    clock = Clock()
    limiter = QueryRateLimiter(3, 3.0, clock=clock)
    assert [limiter.take("k") for _ in range(3)] == [0.0, 0.0, 0.0]
    assert limiter.take("k") == pytest.approx(1.0)
    clock.now += 1.0
    assert limiter.take("k") == 0.0
    clock.now += 1000.0
    assert [limiter.take("k") for _ in range(3)] == [0.0, 0.0, 0.0]
    assert limiter.take("k") > 0


def test_memory_is_bounded():
    clock = Clock()
    limiter = QueryRateLimiter(1, 60.0, max_buckets=3, clock=clock)
    for key in ("a", "b", "c"):
        limiter.take(key)
    # Full: the least recently used bucket ("a") makes room.
    limiter.take("d")
    assert len(limiter) == 3
    assert limiter.take("a") == 0.0  # reset: it was dropped
    # Buckets untouched for a whole period have refilled and are dropped first.
    clock.now += 61.0
    limiter.take("e")
    assert len(limiter) == 1


def test_principals_are_keyed_by_a_hash_of_the_subject():
    key = QueryRateLimiter.rate_key(Principal(channel="api", subject="x" * 10_000))
    assert key.startswith("subject:") and len(key) == len("subject:") + 64
    assert key == QueryRateLimiter.rate_key(Principal(channel="mcp", subject="x" * 10_000))
    anonymous = Principal(channel="api", subject="anonymous", local_anonymous=True)
    assert QueryRateLimiter.rate_key(anonymous) == "anonymous"
    assert QueryRateLimiter.rate_key(Principal(channel="api", subject=None)) == "anonymous"
    # A credential whose subject is "anonymous" is not the local anonymous caller.
    assert QueryRateLimiter.rate_key(Principal(channel="api", subject="anonymous")) != "anonymous"


def test_the_limiter_is_thread_safe():
    limiter = QueryRateLimiter(100, 3600.0)
    admitted = []
    lock = threading.Lock()

    def worker():
        for _ in range(50):
            if limiter.take("k") == 0.0:
                with lock:
                    admitted.append(1)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(admitted) == 100


def test_service_query_raises_rate_limit_error_with_retry_after(graph, duckdb_connector, tmp_path):
    service = _service(graph, duckdb_connector, tmp_path, "1/minute")
    who = Principal(channel="api", subject="a@example.com", user={"region": "Midwest"})
    service.query(QueryRequest(**REQUEST), who)
    with pytest.raises(RateLimitError) as raised:
        service.query(QueryRequest(**REQUEST), who)
    assert 1 <= raised.value.retry_after <= 60


# -- replay ------------------------------------------------------------------------------------


def test_rest_replay_is_limited(graph, duckdb_connector, tmp_path):
    service = _service(graph, duckdb_connector, tmp_path, "")
    _limited(service, 2, 60.0)
    client = TestClient(create_app(service, _authenticator(graph)))
    a = {"X-API-Key": "key-a"}
    answer = client.post("/v1/query", headers=a, json=REQUEST)
    query_id = answer.json()["evidence"]["query_id"]
    replayed = client.post(f"/v1/replay/{query_id}", headers=a)
    assert replayed.status_code == 200 and replayed.json()["verdict"] == "identical"
    over = client.post(f"/v1/replay/{query_id}", headers=a)
    assert over.status_code == 429 and over.headers["Retry-After"] == "30"
    refusal = _refusals(service)[-1]
    assert refusal["event"] == "replay" and refusal["principal"]["subject"] == "a@example.com"
    # The command line (no requester) is not limited.
    assert service.replay(query_id)["verdict"] == "identical"
    # Another user's query is refused for ownership before the limit is consulted.
    b = {"X-API-Key": "key-b"}
    assert client.post(f"/v1/replay/{query_id}", headers=b).status_code == 403


def test_mcp_replay_is_limited(graph, duckdb_connector, tmp_path, monkeypatch):
    service = _service(graph, duckdb_connector, tmp_path, "")
    _limited(service, 2, 60.0)
    server = build_mcp(service, _authenticator(graph))
    monkeypatch.setenv("COSMOS_API_KEY", "key-a")
    query_id = _call(server, "query", metrics=["order_count"])["evidence"]["query_id"]
    assert _call(server, "replay", query_id=query_id)["verdict"] == "identical"
    refused = _call(server, "replay", query_id=query_id)
    assert refused["error"] == "RateLimitError" and refused["retry_after_seconds"] == 30
    refusal = _refusals(service)[-1]
    assert refusal["event"] == "replay" and refusal["principal"]["channel"] == "mcp"
