"""Check runs (ADR 0012): rule tests and reconciliations, recorded over time.

``cosmos check`` runs every business rule's tests and, given reconciliation cases, compares
each governed metric with the legacy SQL a team already uses. Each run appends one record to
a JSONL log (``COSMOS_RUNS_LOG``), so the console can show health over time instead of only
the last terminal output. Schedule it in CI or cron; it reads the data source and never
writes to it. A case compares values within the tolerance its metric declares
(``reconciliation``, DEC-39), and each record states the tolerance that applied.

A run of ``cosmos check`` also checks the model's verified questions (DEC-104): each must plan
as an agent would ask it and, with a data source, return its expected rows.
"""

from __future__ import annotations

import datetime as dt
import json
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cosmos_semantic.errors import CosmosError
from cosmos_semantic.ontology import run_rule_tests

if TYPE_CHECKING:
    from cosmos_semantic.compiler import SemanticGraph
    from cosmos_semantic.connectors import Connector
    from cosmos_semantic.planner import Principal
    from cosmos_semantic.reconcile import ZooCase


def run_checks(
    graph: SemanticGraph,
    *,
    model_hash: str,
    connector: Connector | None = None,
    source: str | None = None,
    cases: list[ZooCase] | None = None,
    principal: Principal | None = None,
    reports: dict[str, dict[str, Any]] | None = None,
    verified_questions: bool = False,
    verified_details: dict[str, str] | None = None,
) -> dict[str, Any]:
    """One check run. Reconciliations need a connector; rule tests run on DuckDB alone.

    ``principal`` runs the governed side of every case as that user instead of the case's own
    ``user`` (the API and MCP, DEC-45). ``reports``, when given, receives each case's full
    reconciliation report (row diff, diagnosis) by case id; the run itself keeps a summary.
    ``verified_questions`` also checks the model's verified questions (DEC-104): planned
    without a connector, run and compared with their expected rows with one. The run keeps no
    value of their answers; ``verified_details``, when given, receives each question's full
    detail (the values that differ) by id, for the terminal."""
    from cosmos_semantic.reconcile import check_zoo_case

    started = time.perf_counter()
    tests = run_rule_tests(graph.project)
    reconciliations = []
    for case in cases or []:
        item: dict[str, Any] = {
            "id": case.id,
            "title": case.title,
            "metrics": case.request.metrics,
            "dimensions": case.request.dimensions,
        }
        if connector is None:
            item.update(outcome="skipped", detail="no data source")
        else:
            try:
                ok, report = check_zoo_case(case, graph, connector, principal)
                if reports is not None:
                    reports[case.id] = report
                item.update(
                    outcome="pass" if ok else "fail",
                    status=report["status"],
                    # One entry per cause: probes can report the same code more than once.
                    causes=list(
                        {
                            c["code"]: {"code": c["code"], "summary": c["summary"]}
                            for c in reversed(report["causes"])
                        }.values()
                    )[::-1],
                    rows=report.get("rows"),
                    totals=report.get("totals"),
                    # Which tolerance decided pass or fail: the metric's own (DEC-39) or the
                    # default.
                    tolerance=report.get("tolerance"),
                    expected=case.expect.model_dump() if case.expect else None,
                )
            except CosmosError as exc:
                # From the API or MCP (a principal is given) the runs log, which every
                # authenticated user can read, gets the error type only: a database message
                # may quote the case's hand-written SQL.
                detail = (
                    f"{type(exc).__name__}: case could not run"
                    if principal is not None
                    else f"{type(exc).__name__}: {exc}"
                )
                item.update(outcome="error", detail=detail)
        reconciliations.append(item)
    failed = [t for t in tests if not t.passed]
    run: dict[str, Any] = {
        "event": "check",
        "run_id": f"run_{uuid.uuid4().hex[:16]}",
        "at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "model_hash": model_hash,
        "data_source": source,
        "duration_ms": round((time.perf_counter() - started) * 1000, 1),
        "rule_tests": {
            "total": len(tests),
            "passed": len(tests) - len(failed),
            "failed": len(failed),
            "failures": [
                {
                    "rule": t.rule,
                    "test": t.index,
                    "version": t.version.isoformat() if t.version else None,
                    "detail": t.detail,
                }
                for t in failed
            ],
        },
        "reconciliations": reconciliations,
    }
    if verified_questions:
        run["verified_questions"] = _verified(graph, connector, verified_details)
        run["duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
    return run


def _verified(
    graph: SemanticGraph, connector: Connector | None, details: dict[str, str] | None
) -> list[dict[str, Any]]:
    from cosmos_semantic.readiness import check_verified_question, verified_question_issues

    problems = {i.location.split(".", 1)[1]: i.message for i in verified_question_issues(graph)}
    out = []
    for vq in graph.project.verified_questions:
        item: dict[str, Any] = {
            "id": vq.id,
            "question": vq.question,
            "checked": vq.expect is not None,
        }
        if vq.id in problems:
            item.update(outcome="error", detail=problems[vq.id])
        elif connector is None:
            item.update(outcome="skipped", detail="planned; no data source to run it")
        else:
            item, full = check_verified_question(vq, graph, connector)
            if details is not None:
                details[vq.id] = full
        out.append(item)
    return out


def run_ok(run: dict[str, Any]) -> bool:
    """A run is healthy when every rule test passes and no reconciliation or verified question
    fails or errors."""
    bad = {"fail", "error"}
    return run["rule_tests"]["failed"] == 0 and not any(
        r["outcome"] in bad for r in run["reconciliations"] + run.get("verified_questions", [])
    )


def append_run(path: str | Path, run: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(run, ensure_ascii=False, default=str) + "\n")


def read_runs(path: str | Path | None) -> Iterator[dict[str, Any]]:
    """Check runs in the order they were recorded; nothing when there is no log yet."""
    if path is None or not Path(path).exists():
        return
    with Path(path).open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                record = json.loads(line)
                if record.get("event") == "check":
                    yield record
