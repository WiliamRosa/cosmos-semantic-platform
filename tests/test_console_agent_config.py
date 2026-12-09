"""DEC-107: Connect an agent offers configuration files and a "Test the connection" button.

The console builds both in the browser with the pure helpers in ``console/lib/agent-config.ts``.
There is no new endpoint: the test asks its sample question over the MCP endpoint agents use,
with the signed-in user's own credential. These tests run the helpers as they are with Node
(skipped when Node cannot strip types), check that no file holds a credential, and send the very
messages the console builds to a real MCP endpoint: the answer is the one the REST API gives the
same user, it is audited on the `mcp` channel, and without a valid credential it is refused."""

from __future__ import annotations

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
from cosmos_semantic.mcp_server import build_mcp
from cosmos_semantic.service import SemanticService

AGENT_CONFIG_TS = Path(__file__).resolve().parents[1] / "console" / "lib" / "agent-config.ts"
MCP_URL = "https://cosmos.example.com/mcp/"
KEY = "console-key"

# Reads a list of [function, args] calls on stdin and prints their results as JSON.
DRIVER = """
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const helpers = await import(pathToFileURL(process.argv[1]).href);
const calls = JSON.parse(readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(calls.map(([fn, args]) =>
  typeof helpers[fn] === "function" ? helpers[fn](...args) : helpers[fn])));
"""


def _run(node: str, calls: list) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            node,
            "--experimental-strip-types",
            "--no-warnings",
            "--input-type=module",
            "-e",
            DRIVER,
            str(AGENT_CONFIG_TS),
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


@pytest.fixture(scope="module")
def ts(node):
    def _call(fn: str, *args):
        done = _run(node, [[fn, list(args)]])
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)[0]

    return _call


# --- configuration files -------------------------------------------------------------------


def test_files_for_claude_code_vscode_and_cursor_point_at_the_mcp_url(ts):
    files = {f["client"]: f for f in ts("clientConfigs", MCP_URL)}
    assert set(files) == {"claude-code", "vscode", "cursor"}
    assert files["claude-code"]["path"] == ".mcp.json"
    assert files["vscode"]["path"] == ".vscode/mcp.json"
    assert files["cursor"]["path"] == ".cursor/mcp.json"

    claude = json.loads(files["claude-code"]["content"])["mcpServers"]["cosmos-semantic"]
    assert claude == {
        "type": "http",
        "url": MCP_URL,
        "headers": {"Authorization": "Bearer ${COSMOS_API_KEY}"},
    }
    vscode = json.loads(files["vscode"]["content"])
    assert vscode["servers"]["cosmos-semantic"]["url"] == MCP_URL
    assert vscode["servers"]["cosmos-semantic"]["headers"] == {
        "Authorization": "Bearer ${input:cosmos-token}"
    }
    assert vscode["inputs"][0]["password"] is True
    cursor = json.loads(files["cursor"]["content"])["mcpServers"]["cosmos-semantic"]
    assert cursor == {
        "url": MCP_URL,
        "headers": {"Authorization": "Bearer ${env:COSMOS_API_KEY}"},
    }


def test_no_file_holds_a_credential(ts):
    """Every Authorization header is a placeholder the client resolves, never a value."""
    assert ts("TOKEN_VARIABLE") == "COSMOS_API_KEY"
    for f in ts("clientConfigs", MCP_URL):
        assert KEY not in f["content"]
        text = f["content"]
        for line in text.splitlines():
            if "Authorization" in line:
                assert "Bearer ${" in line, line


def test_the_url_is_written_as_json_not_pasted_into_it(ts):
    odd = 'https://h/mcp/"},"x":{"y":"z'
    for f in ts("clientConfigs", odd):
        parsed = json.loads(f["content"])
        servers = parsed.get("mcpServers") or parsed["servers"]
        assert list(servers) == ["cosmos-semantic"]
        assert servers["cosmos-semantic"]["url"] == odd


# --- the sample question -------------------------------------------------------------------


def test_sample_is_the_first_verified_question_with_only_query_fields(ts):
    verified = [
        {"id": "empty", "question": "No metric", "request": {"dimensions": ["orders.status"]}},
        {
            "id": "by_status",
            "question": "Net revenue by status?",
            "request": {
                "metrics": ["net_revenue"],
                "dimensions": ["orders.status"],
                "limit": 5,
                "unknown": "dropped",
            },
        },
    ]
    sample = ts("sampleQuestion", verified, [{"name": "revenue"}])
    assert sample == {
        "question": "Net revenue by status?",
        "id": "by_status",
        "metric": "net_revenue",
        "request": {"metrics": ["net_revenue"], "dimensions": ["orders.status"], "limit": 5},
    }


def test_sample_falls_back_to_the_first_metric(ts):
    sample = ts("sampleQuestion", [], [{"name": "revenue"}, {"name": "aov"}])
    assert sample == {
        "question": None,
        "id": None,
        "metric": "revenue",
        "request": {"metrics": ["revenue"]},
    }
    assert ts("sampleQuestion", None, []) is None


# --- MCP response parsing ------------------------------------------------------------------


def test_reads_json_and_event_stream_bodies(ts):
    message = {"jsonrpc": "2.0", "id": 3, "result": {"structuredContent": {"a": 1}}}
    assert ts("rpcResponse", json.dumps(message), 3) == message
    stream = (
        'event: message\r\ndata: {"jsonrpc":"2.0","method":"notifications/message"}\r\n\r\n'
        f"event: message\r\ndata: {json.dumps(message)}\r\n\r\n"
    )
    assert ts("rpcResponse", stream, 3) == message
    assert ts("rpcResponse", stream, 4) is None


def test_tool_errors_are_failures(ts):
    def outcome(result):
        return ts("toolOutcome", {"jsonrpc": "2.0", "id": 2, "result": result})

    assert outcome({"structuredContent": {"rows": []}}) == {"ok": True, "value": {"rows": []}}
    assert outcome({"content": [{"type": "text", "text": '{"rows": [1]}'}]}) == {
        "ok": True,
        "value": {"rows": [1]},
    }
    refused = outcome({"structuredContent": {"error": "PolicyError", "detail": "personal data"}})
    assert refused == {"ok": False, "error": "PolicyError: personal data"}
    assert outcome({"isError": True, "content": [{"type": "text", "text": "boom"}]}) == {
        "ok": False,
        "error": "boom",
    }
    rpc_error = ts("toolOutcome", {"jsonrpc": "2.0", "id": 2, "error": {"message": "no tool"}})
    assert rpc_error == {"ok": False, "error": "no tool"}
    assert ts("toolOutcome", None)["ok"] is False


# --- the console's messages against a real MCP endpoint --------------------------------------


@pytest.fixture(scope="module")
def client(graph, duckdb_connector, tmp_path_factory):
    engine = Engine(graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")}))
    engine._connectors["local"] = duckdb_connector
    settings = AuthSettings(dev_keys={KEY: DevKey(subject="analyst", user={"region": "Midwest"})})
    authenticator = Authenticator(settings, graph.project.user_context)
    audit = tmp_path_factory.mktemp("agent-test") / "audit.jsonl"
    service = SemanticService(engine, audit_path=audit)
    mcp_app = build_mcp(service, authenticator).streamable_http_app(
        streamable_http_path="/", host="testserver"
    )
    with TestClient(create_app(service, authenticator, mcp_app=mcp_app)) as test_client:
        test_client.audit_path = audit
        yield test_client


BASE = {"accept": "application/json, text/event-stream", "content-type": "application/json"}


def _console_test(ts, client, credential: dict[str, str]):
    """What `testConnection` in console/lib/mcp.ts does, with the messages it builds."""
    headers = BASE | credential
    init = client.post("/mcp/", json=ts("initializeMessage", "test"), headers=headers)
    if init.status_code != 200:
        return init
    answer = ts("rpcResponse", init.text, 1)
    session = headers | {
        "mcp-session-id": init.headers["mcp-session-id"],
        "mcp-protocol-version": answer["result"]["protocolVersion"],
    }
    assert client.post("/mcp/", json=ts("initializedMessage"), headers=session).status_code < 300

    def call(id_: int, tool: str, args: dict):
        response = client.post(
            "/mcp/", json=ts("toolCallMessage", id_, tool, args), headers=session
        )
        assert response.status_code == 200, response.text
        return ts("toolOutcome", ts("rpcResponse", response.text, id_))

    verified = call(2, "verified_questions", {})
    assert verified["ok"], verified
    sample = ts("sampleQuestion", verified["value"]["verified_questions"], None)
    result = call(3, "query", sample["request"])
    client.delete("/mcp/", headers=session)
    return sample, result


def test_console_test_answers_like_the_api_for_the_same_user(ts, client, graph):
    sample, result = _console_test(ts, client, {"x-api-key": KEY})
    first = graph.project.verified_questions[0]
    assert sample["id"] == first.id and sample["question"] == first.question
    assert result["ok"], result
    answer = result["value"]
    evidence = answer["evidence"]
    assert evidence["principal"]["channel"] == "mcp"
    assert evidence["principal"]["subject"] == "analyst"
    assert evidence["query_id"]

    rest = client.post("/v1/query", json=sample["request"], headers={"x-api-key": KEY}).json()

    # Same number everywhere; without `order_by` the row order is the database's own.
    def by_key(rows):
        return sorted(
            rows, key=lambda r: json.dumps({k: v for k, v in r.items() if k != "net_revenue"})
        )

    assert len(answer["rows"]) == len(rest["rows"]) > 0
    for got, want in zip(by_key(answer["rows"]), by_key(rest["rows"]), strict=True):
        assert got.keys() == want.keys()
        for key, value in want.items():
            assert got[key] == (pytest.approx(value) if isinstance(value, float) else value)
    assert evidence["policies"]["row_filters"] == rest["evidence"]["policies"]["row_filters"]
    # Answered as an agent, not as the console's API session.
    assert evidence["policies"]["sensitive_data_blocked_for_agents"] is True
    assert rest["evidence"]["policies"]["sensitive_data_blocked_for_agents"] is False

    audited = [json.loads(line) for line in client.audit_path.read_text().splitlines()]
    entry = next(e for e in audited if e.get("query_id") == evidence["query_id"])
    assert entry["principal"]["channel"] == "mcp"


def test_a_bearer_credential_works_too(ts, client):
    _sample, result = _console_test(ts, client, {"authorization": f"Bearer {KEY}"})
    assert result["ok"], result


def test_without_a_credential_the_test_is_refused(ts, client):
    response = _console_test(ts, client, {})
    assert response.status_code == 401
    assert "resource_metadata=" in response.headers["www-authenticate"]


def test_with_a_wrong_credential_the_test_is_refused(ts, client):
    response = _console_test(ts, client, {"x-api-key": "not-a-key"})
    assert response.status_code == 401


def test_agent_policies_apply_to_the_console_test(ts, client):
    """The console's session is an agent's: personal data is refused there, as for any agent."""
    headers = BASE | {"x-api-key": KEY}
    init = client.post("/mcp/", json=ts("initializeMessage", "test"), headers=headers)
    session = headers | {"mcp-session-id": init.headers["mcp-session-id"]}
    client.post("/mcp/", json=ts("initializedMessage"), headers=session)
    args = {"metrics": ["customer_count"], "dimensions": ["customers.health_plan"]}
    response = client.post("/mcp/", json=ts("toolCallMessage", 2, "query", args), headers=session)
    outcome = ts("toolOutcome", ts("rpcResponse", response.text, 2))
    assert outcome["ok"] is False and outcome["error"].startswith("PolicyError")


def test_cors_lets_the_dev_console_read_the_mcp_session(graph, duckdb_connector, monkeypatch):
    """With COSMOS_CORS_ORIGINS (the console's dev server), the browser may send and read the
    MCP session headers; other origins still get nothing."""
    monkeypatch.setenv("COSMOS_CORS_ORIGINS", "http://localhost:3000")
    engine = Engine(graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")}))
    engine._connectors["local"] = duckdb_connector
    settings = AuthSettings(dev_keys={KEY: DevKey(subject="analyst", user={"region": "Midwest"})})
    authenticator = Authenticator(settings, graph.project.user_context)
    service = SemanticService(engine)
    mcp_app = build_mcp(service, authenticator).streamable_http_app(
        streamable_http_path="/", host="testserver"
    )
    with TestClient(create_app(service, authenticator, mcp_app=mcp_app)) as c:
        preflight = c.options(
            "/mcp/",
            headers={
                "origin": "http://localhost:3000",
                "access-control-request-method": "POST",
                "access-control-request-headers": "x-api-key,mcp-session-id,mcp-protocol-version",
            },
        )
        assert preflight.status_code == 200
        allowed = preflight.headers["access-control-allow-headers"].lower()
        assert "mcp-session-id" in allowed and "mcp-protocol-version" in allowed
        init = c.post(
            "/mcp/",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "t", "version": "0"},
                },
            },
            headers=BASE | {"x-api-key": KEY, "origin": "http://localhost:3000"},
        )
        assert init.status_code == 200
        assert "mcp-session-id" in init.headers["access-control-expose-headers"].lower()
        other = c.options(
            "/mcp/",
            headers={"origin": "https://evil.example", "access-control-request-method": "POST"},
        )
        assert "access-control-allow-origin" not in other.headers
