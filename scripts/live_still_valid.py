"""Decide whether a `live` success still counts for a later head (DEC-171, ADR 0019).

The local runner sets the commit status `live` on the head it tested. When the branch later
takes in `main` (or gets another commit), the head changes and the status does not follow it.
The result still counts when the commits added since the tested commit change none of the files
that shape the SQL sent to Databricks and BigQuery.

Usage, in a clone where both commits are present (for example after
`git fetch origin main pull/<n>/head`):

    python scripts/live_still_valid.py <live-sha> <head-sha> [--repo PATH]

Exit code 0: the `live` success still counts for <head-sha>. Exit code 1: it does not, or the
input is unusable; a new live run is needed. The reasons are printed.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import PurePosixPath

PACKAGE = "src/cosmos_semantic"

# ADR 0019's SQL-generation files, plus the spec, the ontology, the engine and the
# reference-case runner. A module that
# becomes a package (dialects.py -> dialects/) stays protected.
PROTECTED_MODULES = frozenset(
    {
        "dialects",
        "connectors",
        "planner",
        "compiler",
        "expressions",
        "bootstrap",
        "demo_data",
        "spec",
        "reference",
        "ontology",
        "engine",
    }
)
# Dependency pins (sqlglot renders the SQL, the drivers run it) and the export with a live test.
PROTECTED_FILES = frozenset({"pyproject.toml", "uv.lock", f"{PACKAGE}/interchange/databricks.py"})
# The reference queries.
PROTECTED_DIRS = ("reference",)


def is_protected(path: str) -> bool:
    """True when a change to `path` can change the SQL a live run tested."""
    parts = PurePosixPath(path).parts
    if not parts:
        return False
    if PurePosixPath(path).as_posix() in PROTECTED_FILES:
        return True
    if parts[0] in PROTECTED_DIRS:
        return True
    package = PurePosixPath(PACKAGE).parts
    if parts[: len(package)] == package and len(parts) > len(package):
        name = parts[len(package)]
        module = name[:-3] if name.endswith(".py") else name
        return module in PROTECTED_MODULES
    return False


def _git(repo: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, check=False)


def _resolve(repo: str, rev: str) -> str | None:
    result = _git(repo, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{rev}^{{commit}}")
    return result.stdout.strip() if result.returncode == 0 else None


def check(repo: str, live_sha: str, head_sha: str) -> tuple[bool, list[str]]:
    """Return (valid, reasons)."""
    live = _resolve(repo, live_sha)
    head = _resolve(repo, head_sha)
    if live is None or head is None:
        missing = [s for s, r in ((live_sha, live), (head_sha, head)) if r is None]
        return False, [f"not a commit in this clone (fetch it first): {s}" for s in missing]
    if live == head:
        return True, [f"{head} is the commit the live run tested"]
    if _git(repo, "merge-base", "--is-ancestor", live, head).returncode != 0:
        return False, [f"{live} is not an ancestor of {head} (history was rewritten)"]
    diff = _git(repo, "diff", "--name-only", "--no-renames", "-z", live, head)
    if diff.returncode != 0:
        return False, [f"git diff failed: {diff.stderr.strip()}"]
    changed = [p for p in diff.stdout.split("\0") if p]
    protected = sorted(p for p in changed if is_protected(p))
    if protected:
        return False, [f"changed since the live run: {p}" for p in protected]
    return True, [
        f"{len(changed)} file(s) changed since {live}, none of them SQL-generation files, "
        "spec.py, ontology.py, engine.py, the Databricks export or the dependency files"
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("live_sha", help="commit with the `live` success")
    parser.add_argument("head_sha", help="current head of the pull request")
    parser.add_argument("--repo", default=".", help="path to the Git clone (default: .)")
    args = parser.parse_args(argv)
    valid, reasons = check(args.repo, args.live_sha, args.head_sha)
    for reason in reasons:
        print(reason)
    print("live still valid" if valid else "live NOT valid: a new live run is needed")
    return 0 if valid else 1


if __name__ == "__main__":
    sys.exit(main())
