"""DEC-111: the guided tour on the console's Get started page.

The five steps (pick a metric in the Catalog, ask in the Query explorer, open "Why this
number?", connect an agent, review Checks) come from the pure helpers in
``console/lib/tour.ts``. Like ``tests/test_console_why.py``, these tests run that file as it is
with Node and are skipped when Node is missing or too old. The server's state wins where it has
one; this browser's memory fills in only what the server cannot know, and a malformed or
missing memory never breaks the tour. The tour itself reads only ``GET /v1/console/onboarding``,
so the last test checks that the steps it relies on are still there."""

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
from cosmos_semantic.service import SemanticService

TOUR = Path(__file__).resolve().parents[1] / "console" / "lib" / "tour.ts"

DRIVER = """
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const tour = await import(pathToFileURL(process.argv[1]).href);
const calls = JSON.parse(readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => tour[fn](...args))));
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
            str(TOUR),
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


def call(node: str, *calls: tuple[str, list]) -> list:
    result = _run(node, [list(c) for c in calls])
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _server(**states: str) -> list[dict]:
    ids = ("data_source", "model", "identity", "first_answer", "agent_connected", "checks")
    return [{"id": i, "state": states.get(i, "todo")} for i in ids]


def _memory(*seen: str, dismissed: bool = False) -> dict:
    return {"dismissed": dismissed, "seen": {s: True for s in seen}}


def _done(steps: list[dict]) -> dict[str, str | None]:
    return {s["id"]: s["by"] for s in steps}


def test_five_steps_in_order_and_the_first_is_next(node):
    [steps] = call(node, ("tourSteps", [_server(), _memory()]))
    assert [s["id"] for s in steps] == ["catalog", "explore", "why", "agent", "health"]
    assert not any(s["done"] for s in steps)
    assert [s["id"] for s in steps if s["next"]] == ["catalog"]


def test_server_state_ticks_answers_agents_and_checks(node):
    server = _server(first_answer="done", agent_connected="done", checks="done")
    [steps] = call(node, ("tourSteps", [server, _memory()]))
    assert _done(steps) == {
        "catalog": None,
        "explore": "server",
        "why": None,
        "agent": "server",
        "health": "server",
    }
    assert [s["id"] for s in steps if s["next"]] == ["catalog"]


def test_browser_memory_fills_in_what_the_server_cannot_know(node):
    # With an audit log, Explore counts only the server's audited answers.
    [with_log, without_log] = call(
        node,
        ("tourSteps", [_server(), _memory("catalog", "why", "health")]),
        ("tourSteps", [_server(first_answer="unavailable"), _memory("why")]),
    )
    assert _done(with_log) == {
        "catalog": "browser",
        "explore": None,
        "why": "browser",
        "agent": None,
        "health": "browser",
    }
    assert [s["id"] for s in with_log if s["next"]] == ["explore"]
    assert _done(without_log)["explore"] == "browser"
    # Only the server knows whether an agent asked.
    [agent] = call(node, ("tourSteps", [_server(agent_connected="unavailable"), _memory("why")]))
    assert _done(agent)["agent"] is None


def test_all_done_has_no_next(node):
    server = _server(first_answer="done", agent_connected="done")
    [steps] = call(node, ("tourSteps", [server, _memory("catalog", "why", "health")]))
    assert all(s["done"] for s in steps) and not any(s["next"] for s in steps)


def test_memory_parsing_is_defensive(node):
    results = call(
        node,
        ("parseTour", [None]),
        ("parseTour", ["not json"]),
        ("parseTour", ['{"dismissed": "yes", "seen": {"catalog": 1, "why": true, "x": true}}']),
        ("parseTour", ['{"dismissed": true, "seen": ["catalog"]}']),
        ("parseTour", ["null"]),
    )
    assert results == [
        {"dismissed": False, "seen": {}},
        {"dismissed": False, "seen": {}},
        {"dismissed": False, "seen": {"why": True}},
        {"dismissed": True, "seen": {}},
        {"dismissed": False, "seen": {}},
    ]


def test_without_storage_nothing_breaks(node):
    """Node has no localStorage: reading gives an empty memory and writing is a no-op."""
    results = call(node, ("readTour", []), ("markTour", ["catalog"]), ("setTourDismissed", [True]))
    assert results[0] == {"dismissed": False, "seen": {}}
    assert results[2] == {"dismissed": True, "seen": {}}


def test_onboarding_has_the_steps_the_tour_reads(graph, duckdb_connector, tmp_path, monkeypatch):
    monkeypatch.setenv("COSMOS_RUNS_LOG", str(tmp_path / "runs.jsonl"))
    engine = Engine(graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")}))
    engine._connectors["local"] = duckdb_connector
    service = SemanticService(engine, audit_path=tmp_path / "audit.jsonl")
    keys = AuthSettings(dev_keys={"k": DevKey(subject="a@example.com", user={"region": "South"})})
    client = TestClient(create_app(service, Authenticator(keys, graph.project.user_context)))
    body = client.get("/v1/console/onboarding", headers={"X-API-Key": "k"}).json()
    ids = {s["id"] for s in body["steps"]}
    assert {"data_source", "first_answer", "agent_connected", "checks"} <= ids
    assert next(s for s in body["steps"] if s["id"] == "data_source")["code"] in {
        "no_source",
        "file_missing",
        "demo_data",
        "not_verified",
        "connected",
        "no_default",
    }
