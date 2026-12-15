"""The console's Get started checklist (`GET /v1/console/onboarding`): state from the server."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from cosmos_semantic.api import create_app
from cosmos_semantic.auth import Authenticator, AuthSettings, DevKey
from cosmos_semantic.checks import append_run, run_checks
from cosmos_semantic.connectors import ConnectionsFile, DataSourceConfig
from cosmos_semantic.engine import Engine
from cosmos_semantic.evidence import EvidenceBuilder
from cosmos_semantic.planner import Principal, QueryRequest
from cosmos_semantic.service import SemanticService

KEYS = AuthSettings(
    dev_keys={
        "lead-secret-key": DevKey(subject="lead@example.com", user={"region": "Midwest"}),
        "analyst-secret-key": DevKey(subject="analyst@example.com", user={"region": "South"}),
    }
)
LEAD = {"X-API-Key": "lead-secret-key"}
ISSUER = "https://login.example.com/tenant/v2.0"


def _service(graph, duckdb_connector, tmp_path, monkeypatch, *, audit=True, runs=True, **source):
    monkeypatch.delenv("COSMOS_AUDIT_LOG", raising=False)
    if runs:
        monkeypatch.setenv("COSMOS_RUNS_LOG", str(tmp_path / "runs.jsonl"))
    else:
        monkeypatch.delenv("COSMOS_RUNS_LOG", raising=False)
    config = DataSourceConfig(type="duckdb", **source)
    engine = Engine(graph, ConnectionsFile(data_sources={"local": config}))
    engine._connectors["local"] = duckdb_connector
    return SemanticService(engine, audit_path=tmp_path / "audit.jsonl" if audit else None)


def _get(service, graph, settings=KEYS, headers=LEAD, **kwargs) -> dict:
    authenticator = Authenticator(settings, graph.project.user_context) if settings else None
    client = TestClient(create_app(service, authenticator, **kwargs))
    response = client.get("/v1/console/onboarding", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _steps(body: dict) -> dict[str, dict]:
    return {s["id"]: s for s in body["steps"]}


@pytest.fixture
def service(graph, duckdb_connector, tmp_path, monkeypatch):
    return _service(graph, duckdb_connector, tmp_path, monkeypatch)


def test_needs_credentials(service, graph):
    client = TestClient(create_app(service, Authenticator(KEYS, graph.project.user_context)))
    assert client.get("/v1/console/onboarding").status_code == 401


def test_fresh_server(service, graph):
    body = _get(service, graph)
    steps = _steps(body)
    assert list(steps) == [
        "data_source",
        "model",
        "identity",
        "first_answer",
        "agent_connected",
        "checks",
        "ownership",
    ]
    assert all(s["state"] in ("done", "todo", "unavailable") for s in body["steps"])
    # In-memory DuckDB, nothing asked yet: configured but not verified.
    assert steps["data_source"]["state"] == "todo"
    assert steps["data_source"]["code"] == "not_verified"
    assert steps["data_source"]["params"]["demo"] is False
    assert steps["model"]["state"] == "done"
    assert steps["model"]["params"]["metrics"] == len(graph.metrics)
    assert steps["model"]["params"]["models"] == len(graph.models)
    assert steps["model"]["params"]["rules"] == len(graph.rules)
    assert steps["first_answer"]["state"] == "todo"
    assert steps["agent_connected"]["state"] == "todo"
    assert steps["checks"]["state"] == "todo"
    assert body["api_url"] == "http://testserver"
    assert body["mcp_url"] is None  # no MCP app mounted in this test app


def test_answers_checks_and_agents(service, graph, duckdb_connector, tmp_path):
    request = QueryRequest(metrics=["order_count"])
    service.query(request, Principal(subject="a@example.com", channel="api", user={"region": "x"}))
    steps = _steps(_get(service, graph))
    assert steps["data_source"]["state"] == "done"
    assert steps["data_source"]["params"]["verified_by"] == "answers"
    assert steps["first_answer"] == {
        "id": "first_answer",
        "state": "done",
        "code": "answered",
        "params": {"answers": 1},
    }
    assert steps["agent_connected"]["state"] == "todo"

    service.query(request, Principal(subject="bot", channel="mcp", user={"region": "x"}))
    run = run_checks(
        graph,
        model_hash=EvidenceBuilder(graph).model_hash,
        connector=duckdb_connector,
        source="local",
        cases=[],
    )
    append_run(tmp_path / "runs.jsonl", run)
    body = _get(service, graph)
    steps = _steps(body)
    assert steps["agent_connected"]["state"] == "done"
    assert steps["agent_connected"]["params"] == {"answers": 1}
    assert steps["checks"]["state"] == "done"
    assert steps["checks"]["params"]["runs"] == 1
    # Booleans and counts only: no subject of any answer appears.
    text = json.dumps(body)
    assert "a@example.com" not in text and "bot" not in text


def test_verified_by_check_run(service, graph, duckdb_connector, tmp_path):
    run = run_checks(
        graph,
        model_hash=EvidenceBuilder(graph).model_hash,
        connector=duckdb_connector,
        source="local",
        cases=[],
    )
    append_run(tmp_path / "runs.jsonl", run)
    steps = _steps(_get(service, graph))
    assert steps["data_source"]["state"] == "done"
    assert steps["data_source"]["params"]["verified_by"] == "checks"


def test_without_logs_steps_are_unavailable(graph, duckdb_connector, tmp_path, monkeypatch):
    service = _service(graph, duckdb_connector, tmp_path, monkeypatch, audit=False, runs=False)
    steps = _steps(_get(service, graph))
    for step in ("first_answer", "agent_connected"):
        assert steps[step]["state"] == "unavailable"
        assert steps[step]["code"] == "no_audit_log"
    assert steps["checks"]["state"] == "unavailable"
    assert steps["checks"]["code"] == "no_runs_log"


def test_demo_duckdb_file(graph, duckdb_connector, tmp_path, monkeypatch):
    path = tmp_path / "data" / "ecommerce.duckdb"
    service = _service(graph, duckdb_connector, tmp_path, monkeypatch, path=str(path))
    steps = _steps(_get(service, graph))
    assert steps["data_source"]["code"] == "file_missing"
    path.parent.mkdir()
    path.write_bytes(b"")
    steps = _steps(_get(service, graph))
    assert steps["data_source"]["state"] == "todo"
    assert steps["data_source"]["code"] == "demo_data"
    assert steps["data_source"]["params"]["demo"] is True
    assert steps["data_source"]["params"]["verified_by"] == "file"


def test_tpch_demo_duckdb_file(graph, duckdb_connector, tmp_path, monkeypatch):
    """DEC-111: `cosmos init --demo tpch` points at data/tpch.duckdb, also demo data."""
    path = tmp_path / "data" / "tpch.duckdb"
    path.parent.mkdir()
    path.write_bytes(b"")
    service = _service(graph, duckdb_connector, tmp_path, monkeypatch, path=str(path))
    step = _steps(_get(service, graph))["data_source"]
    assert (step["state"], step["code"]) == ("todo", "demo_data")
    assert step["params"]["demo"] is True


def test_own_duckdb_file(graph, duckdb_connector, tmp_path, monkeypatch):
    path = tmp_path / "warehouse.duckdb"
    path.write_bytes(b"")
    service = _service(graph, duckdb_connector, tmp_path, monkeypatch, path=str(path))
    step = _steps(_get(service, graph))["data_source"]
    assert step["state"] == "done"
    assert step["code"] == "connected"
    assert step["params"]["demo"] is False


def test_identity_api_keys(service, graph):
    body = _get(service, graph)
    identity = _steps(body)["identity"]
    assert identity == {"id": "identity", "state": "todo", "code": "api_keys", "params": {}}
    text = json.dumps(body)
    for secret in ("lead-secret-key", "analyst-secret-key", "lead@example.com", "Midwest"):
        assert secret not in text


def test_identity_anonymous(service, graph):
    body = _get(service, graph, settings=None, headers={}, allow_anonymous=True)
    assert _steps(body)["identity"]["code"] == "anonymous"
    assert _steps(body)["identity"]["state"] == "todo"


def test_identity_oidc(service, graph, monkeypatch):
    settings = AuthSettings(
        issuer=ISSUER,
        audience="api://cosmos-audience",
        dev_keys={"lead-secret-key": DevKey(subject="lead@example.com")},
    )
    authenticator = Authenticator(settings, graph.project.user_context)
    client = TestClient(
        create_app(service, authenticator, public_url="https://cosmos.example.com/")
    )
    body = client.get("/v1/console/onboarding", headers=LEAD).json()
    identity = _steps(body)["identity"]
    assert identity["state"] == "done"
    assert identity["code"] == "oidc"
    assert identity["params"] == {"issuer": ISSUER, "api_keys": True}
    # The issuer is public already (protected resource metadata); nothing else is.
    published = client.get("/.well-known/oauth-protected-resource/mcp").json()
    assert published["authorization_servers"] == [ISSUER]
    text = json.dumps(body)
    assert "lead-secret-key" not in text and "cosmos-audience" not in text
    assert body["api_url"] == "https://cosmos.example.com"


def test_mcp_url_uses_base_url(service, graph):
    from starlette.applications import Starlette

    body = _get(service, graph, mcp_app=Starlette(), public_url="https://cosmos.example.com")
    assert body["mcp_url"] == "https://cosmos.example.com/mcp/"


def test_ownership(service, graph):
    step = _steps(_get(service, graph))["ownership"]
    params = step["params"]
    assert params["metrics"] == len(graph.metrics)
    assert params["described"] == sum(1 for m in graph.metrics.values() if m.description)
    assert params["complete"] <= min(params["with_owner"], params["described"])
    expected = "done" if params["complete"] == params["metrics"] else "todo"
    assert step["state"] == expected
