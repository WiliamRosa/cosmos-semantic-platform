"""`cosmos validate --json` and `--github`, `cosmos check --github` (DEC-76): output formats to
gate a model in CI. The text output and the exit codes stay as they were."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cosmos_semantic.cli import _annotation, _locate_cases, _print_check_annotations, app
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.evidence import row_filter_gaps
from cosmos_semantic.loader import load_project, locate_members, member_source

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "ecommerce" / "semantic"
# The models with measures that the example's `customers` row filter does not reach (DEC-83):
# `cosmos validate` warns about them.
ROW_FILTER_GAPS = ["orders", "order_items", "payments"]


@pytest.fixture
def model(tmp_path, monkeypatch) -> Path:
    """A copy of the example model, with the working directory at its parent."""
    shutil.copytree(EXAMPLE, tmp_path / "semantic")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COSMOS_RUNS_LOG", raising=False)
    return Path("semantic")


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _line_of(path: Path, needle: str) -> int:
    lines = path.read_text(encoding="utf-8").splitlines()
    return next(i for i, line in enumerate(lines, 1) if needle in line)


def _break(model: Path) -> None:
    """A broken glossary reference (error) and a rule without an owner (warning)."""
    ontology = model / "ontology.yml"
    _edit(ontology, "maps_to: dimension:customers.region", "maps_to: dimension:customers.nowhere")
    _edit(
        ontology,
        "  - name: order_size_band\n    kind: classification\n    owner: sales-leadership\n",
        "  - name: order_size_band\n    kind: classification\n",
    )


def _run(*args: str):
    return CliRunner().invoke(app, list(args))


# validate --json


def test_validate_json_on_a_valid_model(model):
    text = _run("validate", "-m", str(model))
    result = _run("validate", "-m", str(model), "--json")
    assert result.exit_code == text.exit_code == 0, result.output
    report = json.loads(result.output)
    issues = report.pop("issues")
    assert report == {"ok": True, "models": 6, "measures": 15, "metrics": 22}
    assert [(i["severity"], i["member"]) for i in issues] == [
        ("warning", f"semantic_models.{m}") for m in ROW_FILTER_GAPS
    ]
    assert text.output.endswith("\nok: 6 models, 15 measures, 22 metrics\n")
    assert text.output.count("[warning] semantic_models.") == len(ROW_FILTER_GAPS)


def test_validate_json_lists_issues_with_their_file_and_line(model):
    _break(model)
    result = _run("validate", "-m", str(model), "--json")
    assert result.exit_code == 1, result.output
    report = json.loads(result.output)
    assert report["ok"] is False
    assert set(report) == {"ok", "models", "measures", "metrics", "issues"}
    by_member = {i["member"]: i for i in report["issues"]}
    for issue in report["issues"]:
        assert (
            {"severity", "member", "message"}
            <= set(issue)
            <= {
                "severity",
                "member",
                "message",
                "file",
                "line",
            }
        )
        assert issue["severity"] in ("error", "warning")
    glossary = by_member["glossary.customer_region"]
    assert glossary["severity"] == "error"
    assert "customers.nowhere" in glossary["message"]
    assert glossary["file"] == "semantic/ontology.yml"
    assert glossary["line"] == _line_of(model / "ontology.yml", "concept: customer_region")
    rule = by_member["business_rules.order_size_band"]
    assert rule["severity"] == "warning"
    assert rule["file"] == "semantic/ontology.yml"
    assert rule["line"] == _line_of(model / "ontology.yml", "name: order_size_band")


def test_validate_json_omits_the_file_when_no_member_is_named(model):
    # A duplicate concept is reported on `glossary` as a whole, which no single file declares.
    (model / "extra.yml").write_text(
        "version: 1\nglossary:\n  - concept: customer_region\n    pref_label: { en: Region }\n",
        encoding="utf-8",
    )
    result = _run("validate", "-m", str(model), "--json")
    assert result.exit_code == 1
    issue = next(i for i in json.loads(result.output)["issues"] if i["member"] == "glossary")
    assert issue["message"] == "duplicate concept"
    assert "file" not in issue and "line" not in issue


def test_validate_text_output_and_exit_code_are_unchanged(model):
    _break(model)
    result = _run("validate", "-m", str(model))
    graph = compile_project(load_project(model), strict=False)
    issues = graph.issues + row_filter_gaps(graph)
    assert result.exit_code == 1
    assert result.output == "".join(f"{issue}\n" for issue in issues)


def test_validate_json_on_a_file_that_does_not_load(model):
    (model / "broken.yml").write_text("- just\n- a list\n", encoding="utf-8")
    text = _run("validate", "-m", str(model))
    result = _run("validate", "-m", str(model), "--json")
    assert result.exit_code == text.exit_code == 1
    assert "error: semantic/broken.yml: the file must contain a YAML mapping" in text.output
    report = json.loads(result.output)
    assert report["ok"] is False and report["models"] is None
    assert report["issues"] == [
        {
            "severity": "error",
            "member": None,
            "message": "the file must contain a YAML mapping",
            "file": "semantic/broken.yml",
        }
    ]


# validate --github


def test_validate_github_prints_annotations_with_the_same_exit_code(model):
    _break(model)
    result = _run("validate", "-m", str(model), "--github")
    assert result.exit_code == 1
    line = _line_of(model / "ontology.yml", "concept: customer_region")
    rule_line = _line_of(model / "ontology.yml", "name: order_size_band")
    lines = result.output.splitlines()
    assert any(
        out.startswith(
            f"::error file=semantic/ontology.yml,line={line},title=glossary.customer_region::"
        )
        and "customers.nowhere" in out
        for out in lines
    ), result.output
    assert any(
        out.startswith(
            f"::warning file=semantic/ontology.yml,line={rule_line},"
            "title=business_rules.order_size_band::no `owner`"
        )
        for out in lines
    ), result.output
    assert all(out.startswith("::") for out in lines)


def test_validate_github_on_a_valid_model_keeps_the_summary(model):
    result = _run("validate", "-m", str(model), "--github")
    assert result.exit_code == 0
    *warnings, summary = result.output.splitlines()
    assert summary == "ok: 6 models, 15 measures, 22 metrics"
    # The example's only warnings: the `customers` row filter does not reach these models
    # (DEC-83).
    titles = [w.split("title=", 1)[1].split("::", 1)[0] for w in warnings]
    assert all(w.startswith("::warning file=semantic/sales.yml,line=") for w in warnings)
    assert titles == [f"semantic_models.{m}" for m in ROW_FILTER_GAPS]


def test_validate_github_on_a_file_that_does_not_load(model):
    (model / "broken.yml").write_text("- just\n- a list\n", encoding="utf-8")
    result = _run("validate", "-m", str(model), "--github")
    assert result.exit_code == 1
    assert (
        "::error file=semantic/broken.yml::the file must contain a YAML mapping\n" in result.output
    )


def test_json_and_github_together_are_refused(model):
    assert _run("validate", "-m", str(model), "--json", "--github").exit_code == 2
    assert _run("check", "-m", str(model), "--json", "--github").exit_code == 2


# Annotation escaping


def test_annotation_escapes_message_and_properties():
    line = _annotation(
        "error",
        "100% wrong\r\nsecond line",
        file=Path("/elsewhere/a,b:c.yml"),
        line=7,
        title="metrics.x: a,b%",
    )
    assert line == (
        "::error file=/elsewhere/a%2Cb%3Ac.yml,line=7,title=metrics.x%3A a%2Cb%25"
        "::100%25 wrong%0D%0Asecond line"
    )
    assert _annotation("warning", "plain") == "::warning::plain"


# Locating members


def test_member_source_takes_the_longest_declared_prefix(tmp_path):
    (tmp_path / "m.yml").write_text(
        "semantic_models:\n"
        "  - name: orders\n"
        "    row_filters:\n"
        "      - name: region\n"
        "        filter: x\n"
        "business_rules:\n"
        "  - name: active\n",
        encoding="utf-8",
    )
    (tmp_path / "bad.yml").write_text("key: [unclosed\n", encoding="utf-8")
    members = locate_members(tmp_path)
    file = tmp_path / "m.yml"
    assert member_source("semantic_models.orders.row_filters.region", members) == (file, 4)
    assert member_source("semantic_models.orders", members) == (file, 2)
    assert member_source("business_rules.active@2024-01-01", members) == (file, 7)
    assert member_source("metrics.unknown", members) is None
    assert member_source("timezone", members) is None


# check --github


def test_check_github_puts_a_failing_rule_test_on_its_rule(model):
    ontology = model / "ontology.yml"
    _edit(
        ontology,
        "      - given: { amount: 7200 }\n        expect: Large",
        "      - given: { amount: 7200 }\n        expect: Small",
    )
    text = _run("check", "-m", str(model))
    result = _run("check", "-m", str(model), "--github")
    assert result.exit_code == text.exit_code == 1
    assert "  FAIL order_size_band #0:" in text.output
    line = _line_of(ontology, "name: order_size_band")
    assert (
        f"::error file=semantic/ontology.yml,line={line},title=business_rules.order_size_band"
        "::rule test #0 failed:" in result.output
    ), result.output
    assert "FAIL" not in result.output
    # The rest of the output is the text mode's.
    out = result.output.splitlines()
    assert out[0] == text.output.splitlines()[0] == "rule tests       7/8 pass"
    assert out[2:] == [line for line in text.output.splitlines()[1:] if "FAIL" not in line]


def test_check_github_on_a_passing_model_prints_the_text_output(model):
    text = _run("check", "-m", str(model))
    result = _run("check", "-m", str(model), "--github")
    assert result.exit_code == text.exit_code == 0
    assert result.output == text.output


def test_check_github_on_an_invalid_model_annotates_its_errors(model):
    _break(model)
    text = _run("check", "-m", str(model))
    result = _run("check", "-m", str(model), "--github")
    assert result.exit_code == text.exit_code == 1
    assert "::error file=semantic/ontology.yml," in result.output
    assert "title=glossary.customer_region::" in result.output
    assert "warning" not in result.output.split("error: invalid model")[0]


def test_check_annotations_for_reconciliation_cases(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cases = tmp_path / "cases.yml"
    cases.write_text(
        "cases:\n  - id: FIN-01\n    title: Finance\n  - id: OPS-02\n    title: Operations\n",
        encoding="utf-8",
    )
    assert _locate_cases(cases) == {"FIN-01": 2, "OPS-02": 4}
    run = {
        "rule_tests": {"failures": []},
        "reconciliations": [
            {"id": "FIN-01", "title": "Finance", "outcome": "pass"},
            {
                "id": "OPS-02",
                "title": "Operations",
                "outcome": "fail",
                "status": "diverges",
                "causes": [{"code": "canceled_included", "summary": "counts canceled orders"}],
            },
            {"id": "NEW-03", "title": "New", "outcome": "error", "detail": "QueryError: boom"},
        ],
    }
    _print_check_annotations(run, tmp_path, cases)
    assert capsys.readouterr().out.splitlines() == [
        "::error file=cases.yml,line=4,title=reconciliation OPS-02::Operations: diverges; "
        "likely causes: canceled_included (counts canceled orders)",
        "::error file=cases.yml,title=reconciliation NEW-03::New: QueryError: boom",
    ]


def test_check_with_freshness_records_each_declared_model(model, tmp_path, tables):
    """`cosmos check --freshness warn` records the latest day of each model that declares
    freshness, dates and a status only, and the console's Fresh badge reads it (DEC-116);
    under `warn` (DEC-90) stale data does not change the exit code."""
    from cosmos_semantic import demo_data
    from cosmos_semantic.connectors import DataSourceConfig, connect

    _edit(
        model / "sales.yml",
        "      - name: ordered_at\n        type: time\n",
        "      - name: ordered_at\n        type: time\n        freshness: {max_age: 1 day}\n",
    )
    db = tmp_path / "data.duckdb"
    connector = connect(DataSourceConfig(type="duckdb", path=str(db)))
    demo_data.load(connector, tables)
    connections = tmp_path / "connections.yml"
    connections.write_text(
        f"data_sources:\n  local:\n    type: duckdb\n    path: {db.as_posix()}\n", encoding="utf-8"
    )
    log = tmp_path / "runs.jsonl"
    args = ["check", "-m", str(model), "-c", str(connections), "--log", str(log)]
    result = _run(*args, "--freshness", "warn", "--alerts", "off")
    assert result.exit_code == 0, result.output
    assert "freshness " in result.output and "orders " in result.output
    [run] = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    [entry] = run["freshness"]
    assert entry["model"] == "orders" and entry["status"] in ("ok", "stale")
    # The latest order day up to the run's as_of, by hand-written SQL.
    sql = (
        "SELECT MAX(CAST(ordered_at AS DATE)) AS d FROM public.orders "
        f"WHERE CAST(ordered_at AS DATE) <= DATE '{entry['as_of']}'"
    )
    connector = connect(DataSourceConfig(type="duckdb", path=str(db)))
    expected = connector.execute(sql).to_pylist()[0]["d"]
    connector.close()
    assert entry["data_through"] == expected.isoformat()
    assert set(entry) == {
        "model",
        "time_dimension",
        "max_age",
        "max_age_days",
        "as_of",
        "data_through",
        "age_days",
        "status",
    }
    # The Fresh badge reads this record (DEC-116), without a data query.
    import datetime as dt

    from cosmos_semantic.impact import DependencyGraph
    from cosmos_semantic.trust import TrustBadges

    graph = compile_project(load_project(model))
    badges = TrustBadges(
        graph,
        DependencyGraph(graph),
        model_hash=run["model_hash"],
        declared_cases=None,
        runs=[run],
        latest_cases=[],
        today=dt.date.fromisoformat(entry["as_of"]),
    )
    fresh = badges.fresh({"model:orders"})
    assert fresh["status"] == ("yes" if entry["status"] == "ok" else "no")
    assert fresh["reasons"][0]["data_through"] == entry["data_through"]
    # Without a data source the output and the record are as before: no freshness.
    plain = _run("check", "-m", str(model), "--log", str(log))
    assert plain.exit_code == 0, plain.output
    assert "freshness " not in plain.output
    last = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert "freshness" not in last
    # Another source than the default: models without `data_source` are not measured on it.
    connections.write_text(
        f"default: local\ndata_sources:\n  local:\n    type: duckdb\n    path: {db.as_posix()}\n"
        f"  other:\n    type: duckdb\n    path: {db.as_posix()}\n",
        encoding="utf-8",
    )
    result = _run(*args, "--freshness", "warn", "--alerts", "off", "--source", "other")
    assert result.exit_code == 0, result.output
    last = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert last["freshness"][0]["status"] == "skipped"
