"""Ready for agents and verified questions (DEC-104)."""

from __future__ import annotations

import datetime as dt
import json
import math

import pytest
import yaml
from typer.testing import CliRunner

from cosmos_semantic import demo_data
from cosmos_semantic.checks import append_run, run_checks, run_ok
from cosmos_semantic.cli import app
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.connectors import DataSourceConfig, connect
from cosmos_semantic.evidence import EvidenceBuilder
from cosmos_semantic.loader import load_project, locate_members
from cosmos_semantic.readiness import (
    agent_examples,
    readiness_report,
    verified_question_issues,
)
from cosmos_semantic.spec import Project

from .conftest import EXAMPLE

runner = CliRunner()


def _project(**extra) -> dict:
    project = {
        "version": 1,
        "semantic_models": [
            {
                "name": "orders",
                "table": "public.orders",
                "owner": "sales",
                "entities": [
                    {"name": "order", "type": "primary", "expr": "order_id"},
                    {"name": "customer", "type": "foreign", "expr": "customer_id"},
                ],
                "dimensions": [{"name": "status", "type": "categorical"}],
                "measures": [{"name": "revenue", "agg": "sum", "expr": "amount"}],
            },
            {
                "name": "customers",
                "table": "public.customers",
                "entities": [{"name": "customer", "type": "primary", "expr": "customer_id"}],
                "dimensions": [
                    {"name": "segment", "type": "categorical"},
                    {"name": "email", "type": "categorical", "sensitivity": "personal"},
                ],
            },
        ],
        "metrics": [
            {
                "name": "gross_revenue",
                "type": "simple",
                "measure": "revenue",
                "owner": "sales",
                "description": "Sum of order values",
            },
            {"name": "bare_revenue", "type": "simple", "measure": "revenue"},
        ],
        "glossary": [
            {
                "concept": "gross_revenue",
                "pref_label": {"en": "Gross revenue"},
                "alt_labels": {"en": ["sales"], "pt": ["faturamento"]},
                "maps_to": "metric:gross_revenue",
            }
        ],
        "verified_questions": [
            {
                "id": "revenue_by_status",
                "question": "Revenue by status?",
                "request": {"metrics": ["gross_revenue"], "dimensions": ["orders.status"]},
            }
        ],
    }
    project.update(extra)
    return project


def _graph(**extra):
    return compile_project(Project.model_validate(_project(**extra)))


def _metric(report, name):
    return next(m for m in report["metrics"] if m["name"] == name)


def test_a_metric_with_every_check_is_ready():
    report = readiness_report(_graph())
    ready = _metric(report, "gross_revenue")
    assert ready["ready"] and ready["score"] == 100
    assert ready["verified_questions"] == ["revenue_by_status"]
    assert all(c["ok"] and "fix" not in c for c in ready["checks"])


def test_each_gap_says_how_to_fix_it():
    bare = _metric(readiness_report(_graph()), "bare_revenue")
    assert not bare["ready"] and bare["score"] == 20  # only personal data passes
    fixes = {c["check"]: c["fix"] for c in bare["checks"] if not c["ok"]}
    assert set(fixes) == {"description", "owner", "synonyms", "examples"}
    assert "`description`" in fixes["description"]
    assert "`owner`" in fixes["owner"]
    assert "maps_to: metric:bare_revenue" in fixes["synonyms"]
    assert "`bare_revenue`" in fixes["examples"]


def test_a_concept_without_synonyms_does_not_count():
    project = _project()
    project["glossary"][0]["alt_labels"] = {"en": []}
    check = _metric(readiness_report(_graph(glossary=project["glossary"])), "gross_revenue")
    synonyms = next(c for c in check["checks"] if c["check"] == "synonyms")
    assert not synonyms["ok"] and "alt_labels" in synonyms["fix"]


def test_personal_data_names_the_unclassified_dimensions_an_agent_could_reach():
    project = _project()
    # `tax_id` on a joined model looks like personal data and has no sensitivity.
    project["semantic_models"][1]["dimensions"].append({"name": "tax_id", "type": "categorical"})
    report = readiness_report(_graph(semantic_models=project["semantic_models"]))
    check = next(
        c for c in _metric(report, "gross_revenue")["checks"] if c["check"] == "personal_data"
    )
    assert not check["ok"]
    assert check["dimensions"] == ["customers.tax_id"]
    assert "`customers.tax_id`" in check["fix"] and "sensitivity" in check["fix"]


def test_approved_for_agents_is_computed_from_the_checks_and_the_runs():
    project = _project(metrics=_project()["metrics"][:1])
    project["verified_questions"][0]["expect"] = [{"orders__status": "completed"}]
    graph = compile_project(Project.model_validate(project))
    model = "hash_now"

    def run(outcome: str, model_hash: str = model, run_id: str = "run_x") -> dict:
        return {
            "at": "2026-12-07T00:00:00+00:00",
            "run_id": run_id,
            "model_hash": model_hash,
            "verified_questions": [{"id": "revenue_by_status", "outcome": outcome}],
        }

    def reasons(runs) -> list[dict]:
        return readiness_report(graph, runs, model_hash=model)["reasons"]

    # Every metric is ready, but nothing proves the question yet.
    not_run = [{"code": "verified_not_run", "count": 1}]
    assert readiness_report(graph, [], model_hash=model)["approved"] is False
    assert reasons([]) == not_run
    # Planned only (no data source) is not proof.
    assert reasons([run("skipped")]) == not_run
    # A pass on another version of the model is not proof either.
    assert reasons([run("pass", model_hash="hash_before")]) == not_run
    # Without the current model's hash, no run counts.
    assert readiness_report(graph, [run("pass")])["approved"] is False
    # A failure on this model.
    report = readiness_report(graph, [run("fail")], model_hash=model)
    assert report["reasons"] == [{"code": "verified_failing", "count": 1}]
    assert report["verified_questions"][0]["latest"]["outcome"] == "fail"
    # A later passing run on the same model approves it.
    report = readiness_report(graph, [run("fail"), run("pass", run_id="run_y")], model_hash=model)
    assert report["approved"] is True and report["reasons"] == []
    assert report["verified_questions"][0]["latest"]["run_id"] == "run_y"

    # A question without `expect` runs, but its values are not checked: not verified.
    unchecked = compile_project(Project.model_validate(_project(metrics=project["metrics"])))
    report = readiness_report(unchecked, [run("pass")], model_hash=model)
    assert report["reasons"] == [{"code": "verified_unchecked", "count": 1}]

    # Not ready metrics and no verified questions are reasons too.
    report = readiness_report(_graph(verified_questions=[]))
    assert {r["code"] for r in report["reasons"]} == {"metrics_not_ready", "no_verified_questions"}


def test_invalid_questions_count_neither_as_examples_nor_for_agents():
    bad = {"id": "bad", "question": "?", "request": {"metrics": ["gross_revenue"], "x": 1}}
    graph = _graph(verified_questions=[bad])
    examples = next(
        c
        for c in _metric(readiness_report(graph), "gross_revenue")["checks"]
        if c["check"] == "examples"
    )
    assert not examples["ok"]
    assert agent_examples(graph) == []


@pytest.mark.parametrize(
    ("request_", "user", "expected"),
    [
        ({"metrics": ["gross_revenue"], "colour": 1}, {}, "invalid request"),
        ({"metrics": ["unknown_metric"]}, {}, "an agent cannot ask it"),
        # Personal data never reaches agents, so a question grouped by it cannot be verified.
        (
            {"metrics": ["gross_revenue"], "dimensions": ["customers.email"]},
            {},
            "PolicyError",
        ),
    ],
)
def test_a_question_an_agent_cannot_ask_is_an_error(request_, user, expected):
    question = {"id": "bad", "question": "?", "request": request_, "user": user}
    issues = verified_question_issues(_graph(verified_questions=[question]))
    assert len(issues) == 1 and issues[0].severity == "error"
    assert issues[0].location == "verified_questions.bad" and expected in issues[0].message


def test_duplicate_ids_are_an_error():
    question = _project()["verified_questions"][0]
    issues = verified_question_issues(_graph(verified_questions=[question, question]))
    assert [i.message for i in issues] == ["duplicate verified question id"]


def test_the_example_loads_and_locates_its_verified_questions():
    graph = compile_project(load_project(EXAMPLE))
    ids = [q.id for q in graph.project.verified_questions]
    assert ids == [
        "net_revenue_by_status",
        "discount_rate_overall",
        "average_order_value_by_discount",
    ]
    assert verified_question_issues(graph) == []
    assert "verified_questions.net_revenue_by_status" in locate_members(EXAMPLE)
    assert [e["id"] for e in agent_examples(graph, "net_revenue")] == ["net_revenue_by_status"]


@pytest.fixture(scope="module")
def default_data():
    """The data `cosmos demo-data` loads by default, which the example's `expect` describes."""
    connector = connect(DataSourceConfig(type="duckdb"))
    demo_data.load(connector, demo_data.generate(2_000, seed=42, anchor=dt.date(2026, 1, 15)))
    yield connector
    connector.close()


def _expected(question_id: str) -> list[dict]:
    with (EXAMPLE / "verified_questions.yml").open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return next(q["expect"] for q in data["verified_questions"] if q["id"] == question_id)


def test_the_example_expected_values_match_hand_written_sql(default_data):
    rows = default_data.execute(
        "SELECT status, SUM(amount) - SUM(discount) AS net FROM public.orders GROUP BY status"
    ).to_pylist()
    want = {r["orders__status"]: r["net_revenue"] for r in _expected("net_revenue_by_status")}
    assert {r["status"] for r in rows} == set(want)
    for r in rows:
        assert math.isclose(r["net"], want[r["status"]], rel_tol=1e-6)
    rate = default_data.execute(
        "SELECT SUM(discount) / SUM(amount) AS rate FROM public.orders"
    ).to_pylist()[0]["rate"]
    assert round(rate, 4) == _expected("discount_rate_overall")[0]["discount_rate"]


def test_check_runs_the_verified_questions_and_compares_the_rows(default_data):
    graph = compile_project(load_project(EXAMPLE))
    run = run_checks(graph, model_hash="h", connector=default_data, verified_questions=True)
    outcomes = {q["id"]: q["outcome"] for q in run["verified_questions"]}
    assert outcomes == dict.fromkeys(outcomes, "pass")
    assert run_ok(run)

    # A wrong expected value fails the run.
    project = graph.project.model_copy(deep=True)
    project.verified_questions[1].expect = [{"discount_rate": 0.5}]
    wrong = compile_project(project)
    run = run_checks(wrong, model_hash="h", connector=default_data, verified_questions=True)
    failed = next(q for q in run["verified_questions"] if q["id"] == "discount_rate_overall")
    # The run (and so the console) gets no value; the terminal gets them through details.
    assert failed["outcome"] == "fail"
    assert failed["detail"] == "values differ in ['discount_rate']"
    assert "0.5" not in json.dumps(run["verified_questions"])
    details: dict[str, str] = {}
    run_checks(
        wrong,
        model_hash="h",
        connector=default_data,
        verified_questions=True,
        verified_details=details,
    )
    assert "expected {'discount_rate': 0.5}" in details["discount_rate_overall"]
    assert not run_ok(run)

    # Without a data source they are planned only; partial runs (no flag) leave them out.
    planned = run_checks(graph, model_hash="h", verified_questions=True)
    assert {q["outcome"] for q in planned["verified_questions"]} == {"skipped"}
    assert run_ok(planned)
    assert "verified_questions" not in run_checks(graph, model_hash="h")


def test_check_reports_a_column_the_answer_lacks(default_data):
    question = {
        "id": "by_status",
        "question": "Revenue by status?",
        "request": {"metrics": ["revenue"], "dimensions": ["orders.status"]},
        "expect": [{"status": "completed", "revenue": 1}],
    }
    graph = compile_project(load_project(EXAMPLE))
    project = graph.project.model_copy(update={"verified_questions": []})
    project = Project.model_validate(
        {**json.loads(project.model_dump_json(exclude_none=True)), "verified_questions": [question]}
    )
    run = run_checks(
        compile_project(project), model_hash="h", connector=default_data, verified_questions=True
    )
    item = run["verified_questions"][0]
    assert item["outcome"] == "fail" and "['status']" in item["detail"]


def _write(tmp_path, project: dict):
    path = tmp_path / "model.yml"
    path.write_text(yaml.safe_dump(project), encoding="utf-8")
    return path


def test_cli_validate_reports_a_broken_verified_question(tmp_path):
    question = {"id": "bad", "question": "?", "request": {"metrics": ["nope"]}}
    path = _write(tmp_path, _project(verified_questions=[question]))
    result = runner.invoke(app, ["validate", "-m", str(path), "--json"])
    assert result.exit_code == 1, result.output
    issues = json.loads(result.output)["issues"]
    issue = next(i for i in issues if i["member"] == "verified_questions.bad")
    assert issue["severity"] == "error" and issue["line"]


def test_cli_check_plans_verified_questions_and_fails_on_a_broken_one(tmp_path):
    log = tmp_path / "runs.jsonl"
    result = runner.invoke(app, ["check", "-m", str(EXAMPLE), "--log", str(log)])
    assert result.exit_code == 0, result.output
    assert "verified questions 0/3 pass, 3 planned only" in result.output
    run = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert len(run["verified_questions"]) == 3

    question = {"id": "bad", "question": "?", "request": {"metrics": ["nope"]}}
    path = _write(tmp_path, _project(verified_questions=[question]))
    result = runner.invoke(app, ["check", "-m", str(path), "--github"])
    assert result.exit_code == 1
    assert "::error file=" in result.output and "title=verified_questions.bad" in result.output


def test_console_readiness_view(graph, duckdb_connector, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from cosmos_semantic.api import create_app
    from cosmos_semantic.auth import Authenticator, AuthSettings, DevKey
    from cosmos_semantic.connectors import ConnectionsFile
    from cosmos_semantic.engine import Engine
    from cosmos_semantic.service import SemanticService

    runs = tmp_path / "runs.jsonl"
    monkeypatch.setenv("COSMOS_RUNS_LOG", str(runs))
    # The test data (seed 7) is not the data the example's `expect` describes: those fail.
    append_run(
        runs,
        run_checks(
            graph,
            model_hash=EvidenceBuilder(graph).model_hash,
            connector=duckdb_connector,
            verified_questions=True,
        ),
    )
    engine = Engine(graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")}))
    engine._connectors["local"] = duckdb_connector
    service = SemanticService(engine, audit_path=tmp_path / "audit.jsonl")
    settings = AuthSettings(dev_keys={"k": DevKey(subject="a@example.com", user={"region": "S"})})
    client = TestClient(create_app(service, Authenticator(settings, graph.project.user_context)))
    assert client.get("/v1/console/readiness").status_code == 401
    body = client.get("/v1/console/readiness", headers={"X-API-Key": "k"}).json()
    assert body["approved"] is False
    assert body["checks"] == ["description", "owner", "synonyms", "personal_data", "examples"]
    assert {r["code"] for r in body["reasons"]} >= {"metrics_not_ready", "verified_failing"}
    net = next(m for m in body["metrics"] if m["name"] == "net_revenue")
    assert net["score"] == 100 and net["ready"]
    assert all(
        "got" not in (q["latest"].get("detail") or "") for q in body["verified_questions"]
    ), "no value of a failing question reaches the console"
    latest = {q["id"]: q["latest"]["outcome"] for q in body["verified_questions"]}
    assert latest == {
        "net_revenue_by_status": "fail",
        "discount_rate_overall": "fail",
        "average_order_value_by_discount": "pass",
    }
