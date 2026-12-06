"""`cosmos diff` (DEC-80): what a model change does to metrics, SQL and owners. Read-only: both
versions are compiled and planned, nothing runs on a data source."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cosmos_semantic import diff as diff_module
from cosmos_semantic import errors
from cosmos_semantic.cli import app
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.diff import diff, load_requests
from cosmos_semantic.loader import load_project

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "ecommerce" / "semantic"
CASES = ROOT / "reference" / "queries.yml"
OLD_FILTER = "filter: \"{status} = 'completed'\""
NEW_FILTER = "filter: \"{status} IN ('completed', 'pending')\""


@pytest.fixture
def versions(tmp_path, monkeypatch) -> tuple[Path, Path]:
    """Two copies of the example model, with the working directory at their parent."""
    shutil.copytree(EXAMPLE, tmp_path / "old")
    shutil.copytree(EXAMPLE, tmp_path / "new")
    monkeypatch.chdir(tmp_path)
    return Path("old"), Path("new")


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _change_completed_revenue(model: Path) -> None:
    _edit(model / "sales.yml", OLD_FILTER, NEW_FILTER)


def _run(*args: str):
    return CliRunner().invoke(app, [str(a) for a in args])


def _graph(path: Path):
    return compile_project(load_project(path))


def test_unchanged_model_gives_an_empty_diff(versions):
    old, new = versions
    report = diff(_graph(old), _graph(new), cases=load_requests(CASES))
    assert report["changed"] is False
    assert report["members"] == []
    assert report["requests"] == {"compared": len(load_requests(CASES)), "changed": []}
    assert report["impact"] is None

    result = _run("diff", old, new, "--cases", CASES)
    assert result.exit_code == 0, result.output
    assert result.output.strip() == "no changes between the two model versions"


def test_changed_metric_shows_its_definition_sql_and_owners(versions):
    old, new = versions
    _change_completed_revenue(new)
    report = diff(_graph(old), _graph(new), cases=load_requests(CASES))

    assert report["changed"] is True
    [member] = report["members"]
    assert member["kind"] == "metric" and member["name"] == "completed_revenue"
    assert member["change"] == "changed"
    assert member["fields"] == ["filter"]
    assert member["before"]["formula"] == "SUM(orders.amount) WHERE {status} = 'completed'"
    assert member["after"]["formula"] == (
        "SUM(orders.amount) WHERE {status} IN ('completed', 'pending')"
    )
    # Only the reference requests that use the metric get a different SQL hash.
    changed = report["requests"]["changed"]
    assert changed and all(r["change"] == "sql_changed" for r in changed)
    for item in changed:
        assert item["before"]["sql_hash"] != item["after"]["sql_hash"]
    using = {c["id"] for c in load_requests(CASES) if "completed_revenue" in c["request"].metrics}
    assert {r["id"] for r in changed} == using
    assert report["impact"]["owners"] == {"sales-leadership": ["metric:completed_revenue"]}


def test_changed_measure_reaches_the_metrics_and_processes_built_on_it(versions):
    old, new = versions
    _edit(new / "sales.yml", "        expr: discount\n", "        expr: discount * 2\n")
    report = diff(_graph(old), _graph(new))
    [member] = report["members"]
    assert (member["kind"], member["name"], member["fields"]) == ("measure", "discounts", ["expr"])
    assert member["after"]["formula"] == "SUM(orders.discount * 2)"
    affected = report["impact"]["affected"]
    assert {"net_revenue", "discount_rate"} <= set(affected["metrics"])
    assert "order_to_cash" in affected["processes"]
    assert "process:order_to_cash" in report["impact"]["owners"]["controllership"]


def test_added_and_removed_metrics(versions):
    old, new = versions
    _edit(
        new / "sales.yml",
        "  - name: completed_revenue\n",
        "  - name: big_revenue\n    type: simple\n    owner: sales-leadership\n"
        "    measure: revenue\n    filter: \"{status} = 'completed'\"\n"
        "  - name: completed_revenue\n",
    )
    old_graph, new_graph = _graph(old), _graph(new)
    report = diff(old_graph, new_graph)
    [added] = report["members"]
    assert (added["name"], added["change"], added["before"]) == ("big_revenue", "added", None)

    report = diff(new_graph, old_graph, cases=load_requests(CASES))
    [removed] = report["members"]
    assert (removed["name"], removed["change"], removed["after"]) == (
        "big_revenue",
        "removed",
        None,
    )
    assert report["impact"]["removed"] == ["metric:big_revenue"]
    assert report["requests"]["changed"] == []


def test_a_request_that_no_longer_plans(versions, tmp_path):
    old, new = versions
    cases = tmp_path / "cases.yml"
    cases.write_text(
        "cases:\n"
        "  - id: C1\n    request: { metrics: [completed_revenue] }\n"
        "  - id: C2\n    request: { metrics: [revenue] }\n"
        "  - id: Q1\n    question: what is revenue\n",
        encoding="utf-8",
    )
    _edit(new / "sales.yml", "  - name: completed_revenue\n", "  - name: finished_revenue\n")
    report = diff(_graph(old), _graph(new), cases=load_requests(cases))
    assert report["requests"]["compared"] == 2
    [item] = report["requests"]["changed"]
    assert (item["id"], item["change"]) == ("C1", "now_fails")
    assert item["after"]["sql_hash"] is None and "completed_revenue" in item["after"]["error"]

    back = diff(_graph(new), _graph(old), cases=load_requests(cases))
    assert [(r["id"], r["change"]) for r in back["requests"]["changed"]] == [("C1", "now_plans")]


def test_text_output(versions):
    old, new = versions
    _change_completed_revenue(new)
    result = _run("diff", old, new, "--cases", CASES)
    assert result.exit_code == 0, result.output
    out = result.output
    assert out.startswith("model diff: 1 member changed, ")
    assert "  changed   metric completed_revenue (filter)" in out
    assert "before: SUM(orders.amount) WHERE {status} = 'completed'" in out
    assert "after:  SUM(orders.amount) WHERE {status} IN ('completed', 'pending')" in out
    assert "  request   R14 (" in out and "the generated SQL changes" in out
    assert "  owner     sales-leadership: metric:completed_revenue" in out


def test_json_output(versions):
    old, new = versions
    _change_completed_revenue(new)
    result = _run("diff", old, new, "--cases", CASES, "--json")
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["changed"] is True and report["dialect"] == "duckdb"
    assert report["members"][0]["name"] == "completed_revenue"
    assert report["requests"]["compared"] == len(load_requests(CASES))
    assert all(r["file"] == CASES.as_posix() for r in report["requests"]["changed"])
    assert report["impact"]["owners"] == {"sales-leadership": ["metric:completed_revenue"]}

    same = json.loads(_run("diff", old, old, "--json").output)
    assert same["changed"] is False and same["members"] == []


def test_github_output(versions):
    old, new = versions
    _change_completed_revenue(new)
    result = _run("diff", old, new, "--cases", CASES, "--github")
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    line = next(
        i
        for i, t in enumerate((new / "sales.yml").read_text().splitlines(), 1)
        if "- name: completed_revenue" in t
    )
    assert lines[0] == (
        f"::notice file=new/sales.yml,line={line},title=metric completed_revenue changed::"
        "before: SUM(orders.amount) WHERE {status} = 'completed'%0A"
        "after: SUM(orders.amount) WHERE {status} IN ('completed', 'pending')"
    )
    requests = [t for t in lines if t.startswith("::warning ")]
    assert requests and all("title=request " in t for t in requests)
    assert "::notice title=affected owner sales-leadership::metric:completed_revenue" in lines
    assert lines[-1].startswith("model diff: 1 member changed")


def test_dialect_changes_the_hashes_not_the_members(versions):
    old, new = versions
    _change_completed_revenue(new)
    duck = diff(_graph(old), _graph(new), cases=load_requests(CASES))
    tsql = diff(_graph(old), _graph(new), cases=load_requests(CASES), dialect="tsql")
    assert duck["members"] == tsql["members"]
    assert [r["id"] for r in duck["requests"]["changed"]] == [
        r["id"] for r in tsql["requests"]["changed"]
    ]
    assert duck["requests"]["changed"][0]["after"] != tsql["requests"]["changed"][0]["after"]


def test_arguments_are_checked(versions):
    old, new = versions
    assert _run("diff", old).exit_code == 2
    assert _run("diff", old, new, "--base", "HEAD").exit_code == 2
    assert _run("diff", old, new, "--json", "--github").exit_code == 2
    assert _run("diff", old, new, "--dialect", "nope").exit_code == 2
    broken = _run("diff", old, Path("missing"))
    assert broken.exit_code == 1


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_base_compares_with_a_git_reference(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    shutil.copytree(EXAMPLE, repo / "semantic")
    _git(repo, "init", "-q")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "model")
    monkeypatch.chdir(repo)

    result = _run("diff", "--base", "HEAD", "-m", "semantic")
    assert result.exit_code == 0, result.output
    assert result.output.strip() == "no changes between the two model versions"

    _change_completed_revenue(repo / "semantic")
    result = _run("diff", "--base", "HEAD", "-m", "semantic", "--json")
    assert result.exit_code == 0, result.output
    assert [m["name"] for m in json.loads(result.output)["members"]] == ["completed_revenue"]

    for ref in ("no-such-ref", "--output=x"):
        result = _run("diff", "--base", ref, "-m", "semantic")
        assert result.exit_code == 1


def test_base_refuses_a_tree_entry_outside_the_model(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    shutil.copytree(EXAMPLE, repo / "semantic")
    _git(repo, "init", "-q")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "model")
    real_run = diff_module.subprocess.run

    def crafted(args, **kwargs):
        done = real_run(args, **kwargs)
        if "ls-tree" in args:
            done.stdout = b"semantic/../../escaped.yml\0" + done.stdout
        return done

    monkeypatch.setattr(diff_module.subprocess, "run", crafted)
    into = tmp_path / "out"
    with pytest.raises(errors.ModelError, match="not a safe model path"):
        diff_module.model_at("HEAD", repo / "semantic", into)
    assert not (tmp_path / "escaped.yml").exists()
