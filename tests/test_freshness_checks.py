"""Stale data in ``cosmos check`` and on the console Checks page (DEC-90).

For each model that declares ``freshness`` (DEC-64), a check with a data source records
``data_through``, its age and whether it is stale, with the query an answer's evidence runs.
A stale model fails the check, or only warns with ``--freshness warn``; ``--github`` turns it
into an annotation. The console lists the latest freshness per model in the overview, and
withholds the day of a model whose freshness depends on the user."""

from __future__ import annotations

import datetime as dt
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from cosmos_semantic import demo_data
from cosmos_semantic.api import create_app
from cosmos_semantic.auth import Authenticator, AuthSettings, DevKey
from cosmos_semantic.checks import append_run, check_freshness, run_checks, run_ok
from cosmos_semantic.cli import app
from cosmos_semantic.connectors import ConnectionsFile, DataSourceConfig, connect
from cosmos_semantic.engine import Engine
from cosmos_semantic.evidence import EvidenceBuilder
from cosmos_semantic.service import SemanticService
from tests.test_freshness import NORTHEAST, REVENUE, SOURCES, _graph, _last_day, _service

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "ecommerce" / "semantic"
runner = CliRunner()


@pytest.fixture(scope="module")
def fresh_graph():
    # `customers` has a row filter on `$user.region`: its freshness differs per user.
    return _graph(**{"orders.ordered_at": "1 day", "customers.created_at": "2 weeks"})


# -- the query: the same day an answer reports, on every database -----------------------


@pytest.mark.parametrize("source", SOURCES)
def test_data_through_matches_hand_written_sql_and_the_answer(
    source, fresh_graph, request, tmp_path
):
    connector = request.getfixturevalue(source)
    entries = check_freshness(fresh_graph, connector)
    orders = next(e for e in entries if e["model"] == "orders")
    assert orders["data_through"] == _last_day(connector, "ordered_at", "public.orders")
    as_of = dt.date.fromisoformat(orders["as_of"])
    assert orders["age_days"] == (as_of - dt.date.fromisoformat(orders["data_through"])).days
    assert orders["status"] == ("stale" if orders["age_days"] > 1 else "ok")
    # Same number everywhere: an answer's evidence reports the same day.
    ev = _service(fresh_graph, connector, tmp_path).query(REVENUE, NORTHEAST)["evidence"]
    [entry] = ev["freshness"]
    assert entry["data_through"] == orders["data_through"]


def test_status_follows_max_age_at_as_of(fresh_graph, duckdb_connector):
    through = dt.date.fromisoformat(
        _last_day(duckdb_connector, "ordered_at", "public.orders") or ""
    )
    [fresh] = [
        e
        for e in check_freshness(fresh_graph, duckdb_connector, as_of=through)
        if e["model"] == "orders"
    ]
    assert fresh["status"] == "ok" and fresh["age_days"] == 0
    later = through + dt.timedelta(days=5)
    [stale] = [
        e
        for e in check_freshness(fresh_graph, duckdb_connector, as_of=later)
        if e["model"] == "orders"
    ]
    assert stale["status"] == "stale" and stale["age_days"] == 5
    assert stale["max_age"] == "1 day" and stale["max_age_days"] == 1
    # Never the SQL or a value.
    assert "sql" not in stale


def test_a_model_whose_row_filters_need_a_user_is_skipped(fresh_graph, duckdb_connector):
    customers = next(
        e for e in check_freshness(fresh_graph, duckdb_connector) if e["model"] == "customers"
    )
    assert customers["status"] == "skipped"
    assert customers["reason"] == "row_filters_need_user"
    assert "data_through" not in customers


def test_a_model_on_another_source_is_skipped(fresh_graph, duckdb_connector):
    entries = check_freshness(fresh_graph, duckdb_connector, source="local", default_source="other")
    assert {e["status"] for e in entries} == {"skipped"}
    assert check_freshness(fresh_graph, None) == []


def test_models_without_freshness_are_not_checked(graph, duckdb_connector):
    assert check_freshness(graph, duckdb_connector) == []
    run = run_checks(graph, model_hash="h", freshness=True, freshness_connector=duckdb_connector)
    assert "freshness" not in run and "freshness_mode" not in run


def test_a_stale_model_fails_the_run_unless_it_only_warns(fresh_graph, duckdb_connector):
    late = dt.date.today() + dt.timedelta(days=30)
    for mode, ok in (("fail", False), ("warn", True)):
        run = run_checks(
            fresh_graph,
            model_hash="h",
            freshness=True,
            freshness_mode=mode,
            freshness_connector=duckdb_connector,
            as_of=late,
        )
        assert run["freshness_mode"] == mode
        assert run_ok(run) is ok
    # A run recorded before DEC-90 (no mode) is judged as before.
    del run["freshness_mode"]
    run["rule_tests"]["failed"] = 0
    assert run_ok(run)
    with pytest.raises(ValueError):
        run_checks(
            fresh_graph,
            model_hash="h",
            freshness=True,
            freshness_mode="maybe",
            freshness_connector=duckdb_connector,
        )


# -- cosmos check -----------------------------------------------------------------------


@pytest.fixture
def project(tmp_path, monkeypatch):
    """The example model with freshness on orders (1 day) and customers (2 weeks), and a
    DuckDB file whose latest order is years old."""
    shutil.copytree(EXAMPLE, tmp_path / "semantic")
    sales = tmp_path / "semantic" / "sales.yml"
    text = sales.read_text(encoding="utf-8")
    old = "      - name: ordered_at\n        type: time\n"
    assert old in text
    sales.write_text(
        text.replace(old, old + "        freshness: {max_age: 1 day}\n", 1), encoding="utf-8"
    )
    tables = demo_data.generate(60, seed=7, anchor=dt.date(2020, 1, 31))
    connector = connect(DataSourceConfig(type="duckdb", path=str(tmp_path / "data.duckdb")))
    demo_data.load(connector, tables)
    connector.close()
    (tmp_path / "connections.yml").write_text(
        "default: local\ndata_sources:\n  local:\n    type: duckdb\n    path: data.duckdb\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COSMOS_RUNS_LOG", raising=False)
    return tmp_path


def _check(*args: str):
    return runner.invoke(app, ["check", "-m", "semantic", "--log", "runs.jsonl", *args])


def _last_run(project: Path) -> dict:
    return json.loads((project / "runs.jsonl").read_text(encoding="utf-8").splitlines()[-1])


def test_cli_check_fails_on_stale_data(project):
    result = _check("--freshness", "fail")
    assert result.exit_code == 1, result.output
    assert "freshness        0/1 fresh" in result.output
    assert "orders" in result.output and "stale" in result.output
    run = _last_run(project)
    assert run["freshness_mode"] == "fail"
    [orders] = run["freshness"]
    assert orders["status"] == "stale" and orders["data_through"].startswith("2020-01")
    # --freshness alone opens the data source for freshness only.
    assert run["reconciliations"] == []
    assert {q["outcome"] for q in run["verified_questions"]} == {"skipped"}


def test_cli_check_only_warns_with_freshness_warn(project):
    result = _check("--freshness", "warn")
    assert result.exit_code == 0, result.output
    assert "(stale data only warns)" in result.output
    assert _last_run(project)["freshness_mode"] == "warn"


def test_cli_check_without_a_data_source_checks_no_freshness(project):
    result = _check()
    assert result.exit_code == 0, result.output
    assert "freshness" not in _last_run(project)
    result = _check("--freshness", "off", "--run-questions")
    assert "freshness" not in _last_run(project)


def test_cli_check_github_annotates_a_stale_model(project):
    line = next(
        i
        for i, text in enumerate((project / "semantic" / "sales.yml").read_text().splitlines(), 1)
        if "name: ordered_at" in text
    )
    result = _check("--freshness", "fail", "--github")
    assert result.exit_code == 1
    [annotation] = [a for a in result.output.splitlines() if "title=freshness orders" in a]
    assert annotation.startswith(f"::error file=semantic/sales.yml,line={line},")
    assert "max_age is 1 day" in annotation
    result = _check("--freshness", "warn", "--github")
    assert result.exit_code == 0
    assert any(
        a.startswith("::warning ") and "title=freshness orders" in a
        for a in result.output.splitlines()
    )


# -- the console ------------------------------------------------------------------------


@pytest.fixture
def client(fresh_graph, duckdb_connector, tmp_path, monkeypatch):
    runs = tmp_path / "runs.jsonl"
    monkeypatch.setenv("COSMOS_RUNS_LOG", str(runs))
    monkeypatch.setenv("COSMOS_CONSOLE_ADMINS", "lead@example.com")
    engine = Engine(
        fresh_graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")})
    )
    engine._connectors["local"] = duckdb_connector
    service = SemanticService(engine)
    settings = AuthSettings(
        dev_keys={
            "analyst": DevKey(subject="analyst@example.com", user={"region": "South"}),
            "lead": DevKey(subject="lead@example.com", user={"region": "South"}),
        }
    )
    client = TestClient(
        create_app(service, Authenticator(settings, fresh_graph.project.user_context))
    )
    return client, runs


def test_console_overview_lists_freshness_per_model(client, fresh_graph, duckdb_connector):
    client, runs = client
    headers = {"X-API-Key": "analyst"}
    body = client.get("/v1/console/overview", headers=headers).json()
    assert [(f["model"], f["status"]) for f in body["freshness"]] == [
        ("customers", "not_checked"),
        ("orders", "not_checked"),
    ]
    run = run_checks(
        fresh_graph,
        model_hash=EvidenceBuilder(fresh_graph).model_hash,
        freshness=True,
        freshness_connector=duckdb_connector,
        as_of=dt.date.today() + dt.timedelta(days=30),
    )
    append_run(runs, run)
    body = client.get("/v1/console/overview", headers=headers).json()
    rows = {f["model"]: f for f in body["freshness"]}
    assert rows["orders"]["status"] == "stale" and rows["orders"]["data_through"]
    assert rows["orders"]["run_id"] == run["run_id"] and rows["orders"]["freshness_mode"] == "fail"
    assert rows["customers"]["status"] == "skipped"
    assert rows["customers"]["reason"] == "row_filters_need_user"
    summary = body["latest_check"]
    assert summary["ok"] is False
    assert summary["freshness"] == {"ok": 0, "stale": 1, "error": 0, "skipped": 1, "mode": "fail"}


def test_console_withholds_the_day_of_a_model_whose_freshness_needs_a_user(client):
    """A record measured before the model's row filters needed a user keeps no day for the
    console: one operator measurement cannot stand for every user."""
    client, runs = client
    entry = {
        "model": "customers",
        "time_dimension": "customers.created_at",
        "max_age": "2 weeks",
        "max_age_days": 14,
        "as_of": "2026-01-10",
        "data_through": "2026-01-09",
        "age_days": 1,
        "status": "ok",
    }
    append_run(
        runs,
        {
            "event": "check",
            "run_id": "run_old",
            "at": "2026-01-10T00:00:00+00:00",
            "model_hash": "old",
            "rule_tests": {"total": 0, "passed": 0, "failed": 0, "failures": []},
            "reconciliations": [],
            "freshness": [entry],
            "freshness_mode": "fail",
        },
    )
    headers = {"X-API-Key": "analyst"}
    rows = {
        f["model"]: f
        for f in client.get("/v1/console/overview", headers=headers).json()["freshness"]
    }
    assert rows["customers"]["status"] == "ok"
    assert rows["customers"]["data_through"] is None and rows["customers"]["age_days"] is None
    assert rows["customers"]["withheld"] == "row_filters"
    [run] = client.get("/v1/console/runs", headers=headers).json()["runs"]
    assert run["freshness"][0]["data_through"] is None
    assert run["freshness"][0]["withheld"] == "row_filters"


# -- review fixes: causes of a refusal, what is shown to whom ------------------------------


def test_a_sensitive_time_dimension_is_skipped_as_sensitive(duckdb_connector):
    graph = _graph(**{"orders.ordered_at": "1 day"})
    # `freshness` cannot be declared on sensitive data; a model changed in place still is not
    # listed, and is not mistaken for a row filter that needs a user.
    graph.models["orders"].spec.freshness_dimension().sensitivity = "personal"
    [orders] = check_freshness(graph, duckdb_connector)
    assert orders["status"] == "skipped" and orders["reason"] == "sensitive"
    assert "data_through" not in orders


def test_a_row_filter_on_an_undeclared_user_field_is_a_model_error(duckdb_connector):
    from cosmos_semantic.spec import RowFilter

    graph = _graph(**{"orders.ordered_at": "1 day"})
    # `cosmos validate` refuses this; a graph changed in place reaches the check anyway.
    graph.models["orders"].spec.row_filters.append(
        RowFilter(name="bad", filter="{status} = $user.nope")
    )
    details: dict[str, str] = {}
    [orders] = check_freshness(graph, duckdb_connector, details=details)
    assert orders["status"] == "error" and orders["reason"] == "model_error"
    assert orders["detail"] == "PolicyError"
    assert "nope" in details["orders"]
    run = {
        "rule_tests": {"failed": 0},
        "reconciliations": [],
        "freshness": [orders],
        "freshness_mode": "fail",
    }
    assert not run_ok(run)


def test_github_annotation_keeps_only_the_recorded_detail(capsys, tmp_path):
    from cosmos_semantic.cli import _print_check_annotations

    run = {
        "rule_tests": {"failures": []},
        "reconciliations": [],
        "freshness_mode": "fail",
        "freshness": [
            {
                "model": "orders",
                "time_dimension": "orders.ordered_at",
                "max_age": "1 day",
                "status": "error",
                "detail": "QueryError",
            }
        ],
    }
    _print_check_annotations(run, tmp_path, None, {"orders": "QueryError: SELECT secret"})
    out = capsys.readouterr().out
    assert "freshness could not be checked: QueryError" in out
    assert "secret" not in out


def test_console_shows_freshness_detail_to_admins_only(client):
    client, runs = client
    entry = {
        "model": "orders",
        "time_dimension": "orders.ordered_at",
        "max_age": "1 day",
        "status": "error",
        "detail": "QueryError",
        "reason": "model_error",
    }
    append_run(
        runs,
        {
            "event": "check",
            "run_id": "run_err",
            "at": "2026-01-10T00:00:00+00:00",
            "model_hash": "h",
            "rule_tests": {"total": 0, "passed": 0, "failed": 0, "failures": []},
            "reconciliations": [],
            "freshness": [entry],
            "freshness_mode": "fail",
        },
    )

    def seen(key):
        headers = {"X-API-Key": key}
        overview = client.get("/v1/console/overview", headers=headers).json()["freshness"]
        [run] = client.get("/v1/console/runs", headers=headers).json()["runs"]
        return next(f for f in overview if f["model"] == "orders"), run["freshness"][0]

    for row in seen("lead"):
        assert row["detail"] == "QueryError" and row["reason"] == "model_error"
    for row in seen("analyst"):
        assert "detail" not in row and row["reason"] == "model_error"
