"""scripts/live_still_valid.py: when a `live` success survives a new head (DEC-171)."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "live_still_valid.py"
_spec = importlib.util.spec_from_file_location("live_still_valid", SCRIPT)
lsv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lsv)

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def git(repo: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    out = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True, env=env
    )
    return out.stdout.strip()


def commit(repo: Path, files: dict[str, str], message: str = "c") -> str:
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        git(repo, "add", name)
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q", "-b", "main")
    commit(
        tmp_path,
        {
            "README.md": "x\n",
            "CHANGELOG.md": "x\n",
            "src/cosmos_semantic/planner.py": "x\n",
            "src/cosmos_semantic/api.py": "x\n",
            "reference/queries.yml": "x\n",
        },
    )
    return tmp_path


def feature_with_live(repo: Path) -> str:
    """A branch `feature` changing the planner, with a live success on its head."""
    git(repo, "checkout", "-q", "-b", "feature")
    return commit(repo, {"src/cosmos_semantic/planner.py": "y\n"}, "planner change")


def merge_main(repo: Path) -> str:
    git(repo, "checkout", "-q", "feature")
    git(repo, "merge", "-q", "--no-edit", "main")
    return git(repo, "rev-parse", "HEAD")


def on_main(repo: Path, files: dict[str, str]) -> None:
    git(repo, "checkout", "-q", "main")
    commit(repo, files, "main moves")


@pytest.mark.parametrize(
    "path",
    [
        "src/cosmos_semantic/dialects.py",
        "src/cosmos_semantic/connectors.py",
        "src/cosmos_semantic/planner.py",
        "src/cosmos_semantic/compiler.py",
        "src/cosmos_semantic/expressions.py",
        "src/cosmos_semantic/bootstrap.py",
        "src/cosmos_semantic/demo_data.py",
        "src/cosmos_semantic/spec.py",
        "src/cosmos_semantic/reference.py",
        "src/cosmos_semantic/dialects/bigquery.py",
        "reference/queries.yml",
        "reference/new_case.yml",
        "src/cosmos_semantic/ontology.py",
        "src/cosmos_semantic/engine.py",
        "pyproject.toml",
        "uv.lock",
        "src/cosmos_semantic/interchange/databricks.py",
    ],
)
def test_protected_paths(path: str) -> None:
    assert lsv.is_protected(path)


@pytest.mark.parametrize(
    "path",
    [
        "CHANGELOG.md",
        "docs/decisions/0019-autonomous-agent-team.md",
        "src/cosmos_semantic/api.py",
        "src/cosmos_semantic/console.py",
        "tests/test_planner.py",
        "docs/reference/cli.md",
        "console/src/planner.ts",
    ],
)
def test_unprotected_paths(path: str) -> None:
    assert not lsv.is_protected(path)


def test_same_commit_is_valid(repo: Path) -> None:
    live = feature_with_live(repo)
    assert lsv.check(str(repo), live, live)[0]


def test_merging_harmless_main_keeps_live(repo: Path) -> None:
    live = feature_with_live(repo)
    on_main(repo, {"CHANGELOG.md": "y\n", "src/cosmos_semantic/api.py": "y\n"})
    head = merge_main(repo)
    valid, reasons = lsv.check(str(repo), live, head)
    assert valid, reasons


def test_harmless_branch_commit_keeps_live(repo: Path) -> None:
    live = feature_with_live(repo)
    head = commit(repo, {"CHANGELOG.md": "entry\n"})
    assert lsv.check(str(repo), live, head)[0]


@pytest.mark.parametrize(
    "path",
    ["src/cosmos_semantic/dialects.py", "src/cosmos_semantic/spec.py", "reference/queries.yml"],
)
def test_main_touching_protected_file_needs_new_run(repo: Path, path: str) -> None:
    live = feature_with_live(repo)
    on_main(repo, {path: "changed\n", "README.md": "y\n"})
    head = merge_main(repo)
    valid, reasons = lsv.check(str(repo), live, head)
    assert not valid
    assert reasons == [f"changed since the live run: {path}"]


def test_branch_commit_touching_planner_needs_new_run(repo: Path) -> None:
    live = feature_with_live(repo)
    head = commit(repo, {"src/cosmos_semantic/planner.py": "z\n"})
    assert not lsv.check(str(repo), live, head)[0]


def test_rename_out_of_protected_path_is_caught(repo: Path) -> None:
    live = feature_with_live(repo)
    git(repo, "mv", "reference/queries.yml", "docs_queries.yml")
    git(repo, "commit", "-q", "-m", "move")
    head = git(repo, "rev-parse", "HEAD")
    valid, reasons = lsv.check(str(repo), live, head)
    assert not valid
    assert "changed since the live run: reference/queries.yml" in reasons


def test_rewritten_history_needs_new_run(repo: Path) -> None:
    live = feature_with_live(repo)
    git(repo, "commit", "-q", "--amend", "-m", "reworded")
    head = git(repo, "rev-parse", "HEAD")
    valid, reasons = lsv.check(str(repo), live, head)
    assert not valid
    assert "not an ancestor" in reasons[0]


def test_head_behind_live_is_not_valid(repo: Path) -> None:
    base = git(repo, "rev-parse", "HEAD")
    live = feature_with_live(repo)
    assert not lsv.check(str(repo), live, base)[0]


def test_unknown_commit_is_not_valid(repo: Path) -> None:
    live = feature_with_live(repo)
    valid, reasons = lsv.check(str(repo), live, "0" * 40)
    assert not valid
    assert "not a commit" in reasons[0]
    option = f"--output={repo / 'leak'}"
    assert not lsv.check(str(repo), option, live)[0]
    assert not (repo / "leak").exists()


def test_cli_exit_codes(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    live = feature_with_live(repo)
    harmless = commit(repo, {"README.md": "docs\n"})
    assert lsv.main([live, harmless, "--repo", str(repo)]) == 0
    assert "live still valid" in capsys.readouterr().out
    risky = commit(repo, {"src/cosmos_semantic/compiler.py": "x\n"})
    assert lsv.main([live, risky, "--repo", str(repo)]) == 1
    out = capsys.readouterr().out
    assert "src/cosmos_semantic/compiler.py" in out
    assert "NOT valid" in out
