"""DEC-183: every console view that reads the check runs log answers ``runs_log_unreadable``
instead of a 500 when a line of the log is malformed (DEC-175 covered freshness, trust and
health). The valid runs before the bad line are not shown: skipping the line could present an
older check as the latest one. Nothing from the bad line or the log's path reaches the answer
or the logs."""

from __future__ import annotations

import pytest
import yaml
from fastapi.testclient import TestClient

from cosmos_semantic.api import create_app
from cosmos_semantic.auth import Authenticator
from cosmos_semantic.connectors import ConnectionsFile, DataSourceConfig
from cosmos_semantic.engine import Engine
from cosmos_semantic.service import SemanticService
from cosmos_semantic.trust import local_today
from tests.test_data_freshness import (
    ADMIN,
    ANALYST,
    MALFORMED,
    SETTINGS,
    _entry,
    _NoQueries,
    _with_malformed_line,
)
from tests.test_data_freshness import _graph as _declared_graph

# The runs log carries a fixed timestamp; "today" is frozen to agree with it (DEC-189).
pytestmark = pytest.mark.usefixtures("frozen_today")

CASE = {
    "id": "R1",
    "title": "Finance revenue report",
    "request": {"metrics": ["completed_revenue"], "dimensions": ["orders.status"]},
    "sql": "SELECT status, SUM(amount) FROM public.orders GROUP BY status",
}


@pytest.fixture(scope="module")
def declared():
    return _declared_graph()


def _client(graph, tmp_path, runs_path):
    cases = tmp_path / "cases.yml"
    cases.write_text(yaml.safe_dump({"cases": [CASE]}), encoding="utf-8")
    engine = Engine(graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")}))
    engine._connectors["local"] = _NoQueries()
    service = SemanticService(
        engine, runs_path=runs_path, cases_path=cases, admins={"admin@example.com"}
    )
    authenticator = Authenticator(SETTINGS, graph.project.user_context)
    return TestClient(create_app(service, authenticator), raise_server_exceptions=False)


def _get(client, path, tmp_path, caplog, headers=ANALYST):
    response = client.get(path, headers=headers)
    assert response.status_code == 200, response.text
    assert "SECRET-MARKER" not in response.text and str(tmp_path) not in response.text
    assert "SECRET-MARKER" not in caplog.text and str(tmp_path) not in caplog.text
    return response.json()


@pytest.fixture(params=MALFORMED)
def broken(request, declared, tmp_path):
    runs = _with_malformed_line(tmp_path / "runs.jsonl", declared, request.param)
    return _client(declared, tmp_path, runs)


@pytest.fixture
def healthy(declared, tmp_path):
    from tests.test_data_freshness import _write_runs

    today = local_today(declared)
    runs = _write_runs(
        tmp_path / "runs.jsonl",
        declared,
        _entry("orders", "orders.ordered_at", "1 day", 1, "ok", as_of=today, through=today),
    )
    return _client(declared, tmp_path, runs)


def test_overview(broken, tmp_path, caplog):
    body = _get(broken, "/v1/console/overview", tmp_path, caplog)
    assert body["runs_log_unreadable"] is True
    assert body["latest_check"] is None and body["checks"] == []
    assert body["freshness"] and all(f["status"] == "not_checked" for f in body["freshness"])
    assert body["governance"]["metric_health"]["unchecked"] > 0


def test_runs_page(broken, tmp_path, caplog):
    body = _get(broken, "/v1/console/runs", tmp_path, caplog)
    assert body["runs_log_unreadable"] is True
    assert (body["runs"], body["total"]) == ([], 0)
    assert body["available"] is True


def test_reconciliation_detail(broken, tmp_path, caplog):
    body = _get(broken, "/v1/console/reconciliations/R1", tmp_path, caplog)
    assert body["runs_log_unreadable"] is True
    assert body["latest"] is None
    assert body["report"] is None


def test_readiness(broken, tmp_path, caplog):
    body = _get(broken, "/v1/console/readiness", tmp_path, caplog)
    assert body["runs_log_unreadable"] is True
    assert "metrics" in body


def test_member(broken, tmp_path, caplog):
    body = _get(broken, "/v1/console/members/metric:completed_revenue", tmp_path, caplog)
    assert body["runs_log_unreadable"] is True
    assert body["reconciliations"] == []


def test_onboarding(broken, tmp_path, caplog):
    body = _get(broken, "/v1/console/onboarding", tmp_path, caplog, headers=ADMIN)
    checks = next(s for s in body["steps"] if s["id"] == "checks")
    assert (checks["state"], checks["code"]) == ("todo", "runs_log_unreadable")


@pytest.mark.parametrize("path", ["/v1/console/processes", "/v1/console/graph"])
def test_health_views(broken, tmp_path, caplog, path):
    _get(broken, path, tmp_path, caplog)


@pytest.mark.parametrize(
    "path",
    [
        "/v1/console/overview",
        "/v1/console/runs",
        "/v1/console/reconciliations/R1",
        "/v1/console/readiness",
        "/v1/console/members/metric:completed_revenue",
    ],
)
def test_a_readable_log_says_so(healthy, path):
    body = healthy.get(path, headers=ANALYST).json()
    assert body["runs_log_unreadable"] is False


def test_a_readable_log_shows_its_runs(healthy):
    assert healthy.get("/v1/console/runs", headers=ANALYST).json()["total"] == 1
