"""`cosmos diff` (DEC-80): what a change between two versions of a model does to its metrics,
to the SQL of known requests and to the teams that own what it affects.

It is read-only: both versions are compiled, nothing runs on a data source. Members come from
``impact.changed_members``; definitions are shown expanded as the evidence envelope shows them
(``EvidenceBuilder.formula``); requests are planned on both versions and compared by
``evidence.sql_hash``; the owners and processes affected come from ``impact.analyze``.
"""

from __future__ import annotations

import datetime as dt
import json
import subprocess
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from cosmos_semantic import errors
from cosmos_semantic.compiler import SemanticGraph
from cosmos_semantic.evidence import EvidenceBuilder, sql_hash
from cosmos_semantic.impact import analyze, changed_members
from cosmos_semantic.planner import Planner, Principal, QueryRequest

# Kinds whose definition is shown before and after; other changed kinds (concepts, systems,
# processes, models) are listed by name and reach the report through their impact.
DETAILED = ("metric", "measure", "dimension", "rule")


def _members(graph: SemanticGraph, kind: str) -> dict[str, Any]:
    if kind == "metric":
        return graph.metrics
    if kind == "rule":
        return graph.rules
    if kind == "measure":
        return {n: graph.models[o].measures[n] for n, o in graph.measure_owner.items()}
    if kind == "dimension":
        return {
            f"{m}.{d}": spec
            for m, node in graph.models.items()
            for d, spec in node.dimensions.items()
            if d not in graph.rules
        }
    return {}


def _definition(graph: SemanticGraph, kind: str, name: str) -> dict[str, Any] | None:
    """The member as declared, with the expanded formula for metrics and measures."""
    spec = _members(graph, kind).get(name)
    if spec is None:
        return None
    out: dict[str, Any] = {"spec": spec.model_dump(mode="json", exclude_none=True)}
    if kind in ("metric", "measure"):
        try:
            out["formula"] = EvidenceBuilder(graph).formula(name)
        except Exception:  # a formula the envelope cannot expand is still a changed member
            out["formula"] = None
    return out


def _changed_fields(before: dict | None, after: dict | None) -> list[str]:
    a = (before or {}).get("spec", {})
    b = (after or {}).get("spec", {})
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))


def member_changes(old: SemanticGraph, new: SemanticGraph) -> list[dict[str, Any]]:
    """Every member that was added, removed or changed, with its definition before and after
    for metrics, measures, dimensions and rules."""
    out = []
    for target in changed_members(old, new):
        kind, _, name = target.partition(":")
        entry: dict[str, Any] = {"kind": kind, "name": name}
        if kind in DETAILED:
            before = _definition(old, kind, name)
            after = _definition(new, kind, name)
            change = "added" if before is None else "removed" if after is None else "changed"
            entry |= {
                "change": change,
                "fields": _changed_fields(before, after),
                "before": before,
                "after": after,
            }
        else:
            entry["change"] = "changed"
        out.append(entry)
    return out


def load_requests(path: str | Path) -> list[dict[str, Any]]:
    """The requests of a cases file (reference queries, reconciliation cases, the divergence
    zoo): each case with an ``id`` and a ``request``; other cases are skipped."""
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise errors.ModelError(f"{path}: {exc}") from exc
    cases = data.get("cases", []) if isinstance(data, dict) else data
    if not isinstance(cases, list):
        raise errors.ModelError(f"{path}: `cases` must be a list")
    out = []
    for case in cases:
        if not isinstance(case, dict) or not case.get("request") or "id" not in case:
            continue
        try:
            request = QueryRequest.model_validate(case["request"])
        except ValidationError as exc:
            raise errors.ModelError(f"{path}: case {case['id']}: {exc}") from exc
        out.append(
            {
                "file": path,
                "id": str(case["id"]),
                "title": case.get("title"),
                "request": request,
                "principal": Principal(
                    user=case.get("user") or {}, channel=case.get("channel", "cli")
                ),
            }
        )
    return out


def _plan(graph: SemanticGraph, dialect: str, case: dict[str, Any]) -> dict[str, Any]:
    try:
        compiled = Planner(graph, dialect).plan(case["request"], case["principal"])
    except errors.CosmosError as exc:
        return {"sql_hash": None, "error": str(exc)}
    return {"sql_hash": sql_hash(compiled.sql), "error": None}


def request_changes(
    old: SemanticGraph,
    new: SemanticGraph,
    cases: list[dict[str, Any]],
    *,
    dialect: str,
    as_of: dt.date,
) -> list[dict[str, Any]]:
    """The requests whose generated SQL differs between the two versions, or that plan on one
    version only. ``as_of`` pins "today" for requests without their own, so the SQL of both
    versions is generated under the same date."""
    out = []
    for case in cases:
        request = case["request"]
        if request.as_of is None:
            case = case | {"request": request.model_copy(update={"as_of": as_of})}
        before, after = _plan(old, dialect, case), _plan(new, dialect, case)
        if before["sql_hash"] == after["sql_hash"] and (before["error"] is None) == (
            after["error"] is None
        ):
            continue
        if before["error"] is None and after["error"] is None:
            change = "sql_changed"
        elif after["error"] is not None and before["error"] is None:
            change = "now_fails"
        elif before["error"] is not None and after["error"] is None:
            change = "now_plans"
        else:
            continue  # fails on both versions
        out.append(
            {
                "file": case["file"],
                "id": case["id"],
                "title": case["title"],
                "change": change,
                "before": before,
                "after": after,
            }
        )
    return out


def diff(
    old: SemanticGraph,
    new: SemanticGraph,
    *,
    cases: list[dict[str, Any]] | None = None,
    dialect: str = "duckdb",
    as_of: dt.date | None = None,
) -> dict[str, Any]:
    """The report of ``cosmos diff``. ``changed`` is false when no member differs and no
    request's SQL changes."""
    members = member_changes(old, new)
    cases = cases or []
    requests = request_changes(old, new, cases, dialect=dialect, as_of=as_of or dt.date.today())
    impact: dict[str, Any] | None = None
    if members:
        removed: list[str] = []
        report = analyze(new, [f"{m['kind']}:{m['name']}" for m in members], removed=removed)
        impact = {
            "affected": report["affected"],
            "owners": report["owners"],
            "removed": report.get("removed", []),
        }
    return {
        "changed": bool(members or requests),
        "dialect": dialect,
        "members": members,
        "requests": {"compared": len(cases), "changed": requests},
        "impact": impact,
    }


def model_at(ref: str, model: Path, into: Path) -> Path:
    """Writes the model files at ``model`` (a folder or file in a Git work tree) as of the
    commit ``ref`` under ``into``, and returns the path that holds them there."""
    if ref.startswith("-"):
        raise errors.ModelError(f"`{ref}` is not a Git reference")
    model = model.resolve()
    where = model if model.is_dir() else model.parent

    def git(*args: str) -> bytes:
        done = subprocess.run(
            ["git", "-C", str(where), *args], capture_output=True, check=False, timeout=60
        )
        if done.returncode != 0:
            detail = done.stderr.decode("utf-8", "replace").strip()
            raise errors.ModelError(f"git {args[0]} failed: {detail}")
        return done.stdout

    try:
        root = Path(git("rev-parse", "--show-toplevel").decode("utf-8").strip()).resolve()
        git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    except FileNotFoundError as exc:
        raise errors.ModelError("`--base` needs Git on the PATH") from exc
    rel = model.relative_to(root).as_posix()
    listing = git("-C", str(root), "ls-tree", "-r", "-z", "--name-only", ref, "--", rel)
    files = [
        f
        for f in listing.decode("utf-8").split("\0")
        if f.endswith((".yml", ".yaml")) and (f == rel or f.startswith(f"{rel}/"))
    ]
    if not files:
        raise errors.ModelError(f"`{rel}` has no model files at `{ref}`")
    base = into.resolve()
    for name in files:
        target = into / name
        # A crafted tree entry such as `semantic/../../x.yml` must not write outside `into`.
        if ".." in Path(name).parts or not target.resolve().is_relative_to(base):
            raise errors.ModelError(f"`{name}` at `{ref}` is not a safe model path")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(git("-C", str(root), "show", f"{ref}:{name}"))
    return into / rel


def summary(report: dict[str, Any]) -> str:
    members = report["members"]
    requests = report["requests"]
    return (
        f"{len(members)} member{'s' * (len(members) != 1)} changed, "
        f"{len(requests['changed'])} of {requests['compared']} requests with different SQL"
    )


def compact(definition: dict[str, Any] | None, fields: list[str], *, formula: bool = True) -> str:
    """One line for a definition: its expanded formula, or the fields that changed."""
    if definition is None:
        return "-"
    if formula and definition.get("formula"):
        return definition["formula"]
    spec = definition["spec"]
    shown = {k: spec[k] for k in fields if k in spec} or spec
    return json.dumps(shown, ensure_ascii=False, sort_keys=True)


def before_after(entry: dict[str, Any]) -> tuple[str, str]:
    """The definition before and after, one line each: the expanded formulas when they differ
    (or the member was added or removed), otherwise the fields that changed."""
    before, after = entry.get("before"), entry.get("after")
    same = (
        before is not None and after is not None and before.get("formula") == after.get("formula")
    )
    fields = entry.get("fields", [])
    return (
        compact(before, fields, formula=not same),
        compact(after, fields, formula=not same),
    )
