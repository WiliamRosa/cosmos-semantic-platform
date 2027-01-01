"""DEC-65: the console's detail panel for one reconciliation case.

``GET /v1/console/reconciliations/{case}`` returns the case's latest result from the runs log
and the latest report the service kept from a run through the API or MCP: the rows that do not
match (at most ``MAX_RECONCILE_DIFF_ROWS``), the likely causes and the tolerance. The rows are
data, so they are shown only to a viewer who could run the case. ``can_run`` (admins) decides
whether the console offers "Run now", which calls the existing ``POST /v1/reconcile/{case}``."""

from __future__ import annotations

import datetime as dt
import json

import pytest
import yaml
from fastapi.testclient import TestClient

from cosmos_semantic.api import create_app
from cosmos_semantic.auth import Authenticator, AuthSettings, DevKey
from cosmos_semantic.checks import append_run, run_checks
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.connectors import ConnectionsFile, DataSourceConfig
from cosmos_semantic.engine import Engine
from cosmos_semantic.errors import QueryError
from cosmos_semantic.evidence import EvidenceBuilder
from cosmos_semantic.reconcile import ZooCase
from cosmos_semantic.service import MAX_RECONCILE_DIFF_ROWS, SemanticService
from cosmos_semantic.spec import Project

ANALYST = {"X-API-Key": "analyst"}
ADMIN = {"X-API-Key": "lead"}

CASES = [
    {
        # Counts canceled orders too: divergent from the governed metric.
        "id": "R1",
        "title": "Finance revenue report",
        "request": {"metrics": ["completed_revenue"], "dimensions": ["orders.status"]},
        "sql": "SELECT status, SUM(amount) FROM public.orders GROUP BY status",
    },
    {
        # Grouped by a personal dimension of a model with a row filter.
        "id": "EMAIL",
        "title": "Customers by email",
        "request": {"metrics": ["customer_count"], "dimensions": ["customers.email"]},
        "sql": "SELECT email, COUNT(*) FROM public.customers GROUP BY email",
    },
]


def _client(graph, duckdb_connector, tmp_path):
    cases = tmp_path / "cases.yml"
    cases.write_text(yaml.safe_dump({"cases": CASES}), encoding="utf-8")
    engine = Engine(graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")}))
    engine._connectors["local"] = duckdb_connector
    service = SemanticService(
        engine,
        audit_path=tmp_path / "audit.jsonl",
        cases_path=cases,
        runs_path=tmp_path / "runs.jsonl",
        admins={"lead@example.com"},
        reconcile_min_interval=0.0,
    )
    settings = AuthSettings(
        dev_keys={
            "lead": DevKey(subject="lead@example.com", user={"region": "Midwest"}),
            "analyst": DevKey(subject="analyst@example.com", user={"region": "South"}),
        }
    )
    authenticator = Authenticator(settings, graph.project.user_context)
    return TestClient(create_app(service, authenticator)), service


@pytest.fixture
def setup(graph, duckdb_connector, tmp_path):
    return _client(graph, duckdb_connector, tmp_path)


def _detail(client, case: str, headers) -> dict:
    response = client.get(f"/v1/console/reconciliations/{case}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_needs_credentials(setup):
    client, _ = setup
    assert client.get("/v1/console/reconciliations/R1").status_code == 401


def test_unknown_case_is_404_without_reflecting_the_id(setup):
    client, _ = setup
    response = client.get("/v1/console/reconciliations/<img src=x onerror=alert(1)>", headers=ADMIN)
    assert response.status_code == 404
    assert response.json()["error"] == "NotFoundError"
    assert "onerror" not in response.text


def test_before_any_run_there_is_no_report(setup):
    client, service = setup
    body = _detail(client, "R1", ANALYST)
    assert body["case"] == {"id": "R1", "title": "Finance revenue report"}
    assert body["latest"] is None and body["report"] is None
    assert body["report_withheld"] == "not_kept"
    assert body["can_run"] is False and body["max_rows"] == MAX_RECONCILE_DIFF_ROWS
    # Reading runs nothing and records nothing.
    assert not service.health.runs_path.exists()


def test_failed_case_shows_rows_causes_and_tolerance(setup):
    client, service = setup
    ran = client.post("/v1/reconcile/R1", headers=ANALYST).json()
    for headers, admin in ((ANALYST, False), (ADMIN, True)):
        body = _detail(client, "R1", headers)
        assert body["can_run"] is admin
        assert body["latest"]["outcome"] == "fail"
        assert body["latest"]["run_id"] == ran["evidence"]["run_id"]
        assert body["report_withheld"] is None
        report = body["report"]
        assert report["run_id"] == ran["evidence"]["run_id"]
        assert report["diff"] == ran["diff"] and report["diff"]
        assert report["tolerance"] == ran["tolerance"]
        assert report["totals"] == ran["totals"] and report["rows"] == ran["rows"]
        assert report["diff_truncated"] is ran["diff_truncated"]
        assert report["diff_truncated"] is (
            sum(ran["rows"][k] for k in ("differing", "only_in_cosmos", "only_in_legacy"))
            > len(report["diff"])
        )
        assert [c["code"] for c in report["causes"]] == [c["code"] for c in ran["causes"]]
    # The SQL of the case never reaches the console.
    assert "SELECT" not in json.dumps(body)


def test_report_is_capped(setup):
    client, service = setup
    client.post("/v1/reconcile/R1", headers=ANALYST)
    stored = service.reconcile_reports["R1"]
    row = stored["diff"][0]
    stored["diff"] = [row] * (MAX_RECONCILE_DIFF_ROWS + 100)
    stored["diff_truncated"] = False
    report = _detail(client, "R1", ADMIN)["report"]
    assert len(report["diff"]) == MAX_RECONCILE_DIFF_ROWS
    assert report["diff_truncated"] is True


def test_a_newer_run_supersedes_the_stored_report(setup, graph, duckdb_connector):
    client, service = setup
    client.post("/v1/reconcile/R1", headers=ANALYST)
    full = run_checks(
        graph,
        model_hash=EvidenceBuilder(graph).model_hash,
        connector=duckdb_connector,
        source="local",
        cases=[ZooCase.model_validate(CASES[0])],
    )
    append_run(service.health.runs_path, full)
    body = _detail(client, "R1", ADMIN)
    assert body["latest"]["run_id"] == full["run_id"] and body["latest"]["partial"] is False
    # A readable log still computes `superseded` (DEC-190 changes only an unreadable one).
    assert body["runs_log_unreadable"] is False
    assert body["report"] is None and body["report_withheld"] == "superseded"


def test_an_unreadable_runs_log_withholds_the_report(setup, caplog):
    """DEC-190: without the runs log the stored report cannot be checked for ``superseded``,
    so it is withheld rather than shown when it may be out of date."""
    client, service = setup
    client.post("/v1/reconcile/R1", headers=ANALYST)
    assert _detail(client, "R1", ADMIN)["report"] is not None
    with service.health.runs_path.open("a", encoding="utf-8") as fh:
        fh.write('{"event": "check", "secret": "SECRET-MARKER"\n')
    for headers in (ANALYST, ADMIN):
        body = _detail(client, "R1", headers)
        assert body["runs_log_unreadable"] is True
        assert body["latest"] is None
        assert body["report"] is None and body["report_withheld"] == "runs_log_unreadable"
        assert "SECRET-MARKER" not in json.dumps(body)
    assert "SECRET-MARKER" not in caplog.text
    # The report is withheld, not discarded: a readable log shows it again.
    lines = service.health.runs_path.read_text(encoding="utf-8").splitlines(keepends=True)
    service.health.runs_path.write_text("".join(lines[:-1]), encoding="utf-8")
    body = _detail(client, "R1", ADMIN)
    assert body["runs_log_unreadable"] is False
    assert body["report"] is not None and body["report_withheld"] is None


def test_a_missing_runs_log_withholds_a_kept_report(setup):
    """DEC-198: a kept report's run was appended to the runs log; when the log is gone since
    (deleted or rotated), the report cannot be checked for ``superseded`` either, so it is
    withheld. A missing log is not an unreadable one: ``runs_log_unreadable`` stays false,
    as on the Overview (DEC-191)."""
    client, service = setup
    client.post("/v1/reconcile/R1", headers=ANALYST)
    assert _detail(client, "R1", ADMIN)["report"] is not None
    service.health.runs_path.unlink()
    for headers in (ANALYST, ADMIN):
        body = _detail(client, "R1", headers)
        assert body["runs_log_unreadable"] is False
        assert body["available"] is True and body["latest"] is None
        assert body["report"] is None and body["report_withheld"] == "runs_log_missing"
    # Reading records nothing: the log is not recreated by the console.
    assert not service.health.runs_path.exists()
    # Running the case again writes a new log and keeps a report it can vouch for.
    client.post("/v1/reconcile/R1", headers=ANALYST)
    body = _detail(client, "R1", ADMIN)
    assert body["latest"]["run_id"] == body["report"]["run_id"]
    assert body["report_withheld"] is None


def test_a_missing_runs_log_without_a_kept_report_is_a_first_run(setup):
    """DEC-198 changes nothing before the first run: no log and no kept report is
    ``not_kept``, not ``runs_log_missing``."""
    client, service = setup
    assert not service.health.runs_path.exists()
    body = _detail(client, "R1", ADMIN)
    assert body["runs_log_unreadable"] is False
    assert body["report"] is None and body["report_withheld"] == "not_kept"


def test_without_a_configured_runs_log_a_kept_report_is_shown(setup):
    """No ``COSMOS_RUNS_LOG`` at all is not a missing log: every run through the API replaces
    the kept report, so it is shown as before DEC-198."""
    client, service = setup
    service.health.runs_path = None
    client.post("/v1/reconcile/R1", headers=ANALYST)
    body = _detail(client, "R1", ADMIN)
    assert body["latest"] is None
    assert body["report"] is not None and body["report_withheld"] is None


def test_a_changed_case_withholds_the_report(setup):
    client, service = setup
    client.post("/v1/reconcile/R1", headers=ANALYST)
    changed = [{**CASES[0], "sql": "SELECT status, SUM(amount) * 2 FROM public.orders GROUP BY 1"}]
    service.cases_path.write_text(yaml.safe_dump({"cases": changed}), encoding="utf-8")
    body = _detail(client, "R1", ADMIN)
    assert body["report"] is None and body["report_withheld"] == "case_changed"


def test_personal_data_and_row_filters_withhold_the_report(setup):
    """A report keyed by a personal dimension: never to non-admins; and a model with row
    filters withholds it from everyone, as `POST /v1/reconcile` refuses the case."""
    client, service = setup
    _, cases_hash = service._load_cases()
    # A kept report comes with a runs log; without one it is `runs_log_missing` (DEC-198).
    service.health.runs_path.touch()
    service.reconcile_reports["EMAIL"] = {
        "run_id": "run_x",
        "at": "2026-01-01T00:00:00+00:00",
        "cases_hash": cases_hash,
        "dialect": "duckdb",
        "status": "divergent",
        "rows": {},
        "totals": {},
        "tolerance": {},
        "causes": [],
        "diff": [{"key": ["someone@example.com"], "cosmos": 1, "legacy": 2}],
        "diff_truncated": False,
        "tolerated": [],
    }
    analyst = _detail(client, "EMAIL", ANALYST)
    assert analyst["report"] is None and analyst["report_withheld"] == "personal_data"
    admin = _detail(client, "EMAIL", ADMIN)
    assert admin["report"] is None and admin["report_withheld"] == "row_filters"
    assert "someone@example.com" not in json.dumps([analyst, admin])


def test_stale_latest_result(graph, duckdb_connector, tmp_path):
    data = graph.project.model_dump(mode="json")
    data["health"] = {"max_age": "7 days"}
    aged = compile_project(Project.model_validate(data))
    client, service = _client(aged, duckdb_connector, tmp_path)
    old = (dt.datetime.now(dt.UTC) - dt.timedelta(days=30)).isoformat(timespec="seconds")
    run = run_checks(
        aged,
        model_hash=EvidenceBuilder(aged).model_hash,
        connector=duckdb_connector,
        source="local",
        cases=[ZooCase.model_validate(CASES[0])],
    )
    append_run(service.health.runs_path, {**run, "at": old})
    body = _detail(client, "R1", ADMIN)
    assert body["stale"] is True and body["max_age"] == "7 days"
    assert body["latest"]["at"] == old and body["latest"]["tolerance"]
    assert body["report_withheld"] == "not_kept"


def test_an_errored_run_drops_the_kept_report(setup, monkeypatch):
    """Without a runs log, a later run that errors must not leave the older rows on show."""
    client, service = setup
    client.post("/v1/reconcile/R1", headers=ANALYST)
    assert "R1" in service.reconcile_reports
    service.health.runs_path = None

    def broken(*args, **kwargs):
        raise QueryError("boom")

    monkeypatch.setattr("cosmos_semantic.reconcile.reconcile_sql", broken)
    assert client.post("/v1/reconcile/R1", headers=ANALYST).status_code == 400
    assert "R1" not in service.reconcile_reports
    body = _detail(client, "R1", ADMIN)
    assert body["report"] is None and body["report_withheld"] == "not_kept"
