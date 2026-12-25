"""Check runs (ADR 0012): rule tests and reconciliations, recorded over time.

``cosmos check`` runs every business rule's tests and, given reconciliation cases, compares
each governed metric with the legacy SQL a team already uses. Each run appends one record to
a JSONL log (``COSMOS_RUNS_LOG``), so the console can show health over time instead of only
the last terminal output. Schedule it in CI or cron; it reads the data source and never
writes to it. A case compares values within the tolerance its metric declares
(``reconciliation``, DEC-39), and each record states the tolerance that applied.

A run of ``cosmos check`` also checks the model's verified questions (DEC-104): each must plan
as an agent would ask it and, with a data source, return its expected rows.

With a data source, a run also checks the freshness of each model that declares it (DEC-90,
recorded as DEC-116 reads it): the same query an answer's evidence runs (DEC-64), at the run's
``as_of``, under the model's own row filters, as an operator with no user context. Each entry
keeps the model, the latest day with rows (``data_through``), its age, ``max_age`` and a
status (``ok``, ``stale``, ``error`` or ``skipped``); never a metric value, the SQL or a
database message. The run records ``freshness_mode``: under ``fail`` (the default) a stale or
failed freshness check fails the run; under ``warn`` it is only reported.

With a data source, a run also evaluates the model's threshold alerts (DEC-110, see
``alerts``): each entry keeps the alert, the periods checked, its status (``firing``, ``ok``,
``skipped`` or ``error``) and the evidence hashes of its answer; never a metric value. The run
records ``alerts_mode``: under ``warn`` (the default) a firing alert is only reported; under
``fail`` it fails the run.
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
    freshness: bool = False,
    freshness_mode: str = "fail",
    freshness_connector: Connector | None = None,
    freshness_details: dict[str, str] | None = None,
    default_source: str | None = None,
    as_of: dt.date | None = None,
    alerts: bool = False,
    alerts_mode: str = "warn",
    alerts_connector: Connector | None = None,
    alert_values: dict[str, list[dict[str, Any]]] | None = None,
    alert_details: dict[str, str] | None = None,
) -> dict[str, Any]:
    """One check run. Reconciliations need a connector; rule tests run on DuckDB alone.

    ``principal`` runs the governed side of every case as that user instead of the case's own
    ``user`` (the API and MCP, DEC-45). ``reports``, when given, receives each case's full
    reconciliation report (row diff, diagnosis) by case id; the run itself keeps a summary.
    ``verified_questions`` also checks the model's verified questions (DEC-104): planned
    without a connector, run and compared with their expected rows with one. The run keeps no
    value of their answers; ``verified_details``, when given, receives each question's full
    detail (the values that differ) by id, for the terminal. ``freshness`` also checks the
    freshness of every model that declares it (see ``check_freshness``), on
    ``freshness_connector`` when given, else on ``connector``; ``freshness_mode`` (``fail`` or
    ``warn``, DEC-90) says whether a stale model fails the run. ``alerts`` also evaluates the
    model's threshold alerts (DEC-110, ``alerts.check_alerts``) on ``alerts_connector`` when
    given, else on ``connector``; ``alerts_mode`` (``warn`` or ``fail``) says whether a firing
    alert fails the run. ``alert_values`` receives each alert's values per period, which the
    run never keeps."""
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
    if freshness:
        if freshness_mode not in FRESHNESS_MODES:
            raise ValueError(f"freshness_mode must be one of {', '.join(FRESHNESS_MODES)}")
        entries = check_freshness(
            graph,
            freshness_connector or connector,
            source=source,
            default_source=default_source,
            as_of=as_of,
            details=freshness_details,
        )
        if entries:
            run["freshness"] = entries
            run["freshness_mode"] = freshness_mode
    if alerts:
        from cosmos_semantic.alerts import ALERT_MODES, check_alerts

        if alerts_mode not in ALERT_MODES:
            raise ValueError(f"alerts_mode must be one of {', '.join(ALERT_MODES)}")
        evaluated = check_alerts(
            graph,
            alerts_connector or connector,
            source=source,
            default_source=default_source,
            as_of=as_of,
            values=alert_values,
            details=alert_details,
        )
        if evaluated:
            run["alerts"] = evaluated
            run["alerts_mode"] = alerts_mode
    run["duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
    return run


FRESHNESS_MODES = ("fail", "warn")


def check_freshness(
    graph: SemanticGraph,
    connector: Connector | None,
    *,
    source: str | None = None,
    default_source: str | None = None,
    as_of: dt.date | None = None,
    details: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """The freshness of each model that declares it (DEC-90), for the run and the runs log.

    The query is the one an answer's evidence runs (DEC-64, ``plan_time_range``): the latest
    local day with rows of the model, under the model's own row filters (DEC-91), reading no
    day after ``as_of`` (default: today in the project's time zone, as an answer's), and
    ``age_days`` and ``stale`` come from ``evidence.freshness_entry``, so a check and an
    answer judge the same day the same way. It runs as an operator with no user context, so a
    model whose row filters need one is ``skipped`` (``reason: row_filters_need_user``): its
    freshness differs per user. A personal or sensitive time dimension is ``skipped``
    (``reason: sensitive``), and a model refused for another reason, such as a row filter on
    an undeclared ``$user`` field, is an ``error`` (``reason: model_error``). A model runs on its own ``data_source``, or on
    ``default_source`` when it names none, as answers resolve it; a model on another source
    than the run's ``source`` is ``skipped``. Without a connector nothing is checked (an empty
    list). ``status`` is ``ok`` or ``stale`` (``age_days`` above ``max_age``), or ``error``
    when the query failed or no row passed the filters. The entry keeps the error type only,
    since a database message may quote the SQL; ``details``, when given, receives the full
    message by model, for the terminal."""
    from cosmos_semantic.errors import PolicyError
    from cosmos_semantic.evidence import freshness_entry
    from cosmos_semantic.planner import Planner, Principal
    from cosmos_semantic.service import _iso_day

    out: list[dict[str, Any]] = []
    if connector is None:
        return out
    planner = Planner(graph, connector.dialect, connector.config.schema_map)
    for name, node in graph.models.items():
        dim = node.spec.freshness_dimension()
        if dim is None or dim.freshness is None:
            continue
        item: dict[str, Any] = {
            "model": name,
            "time_dimension": f"{name}.{dim.name}",
            "max_age": dim.freshness.max_age,
            "max_age_days": dim.freshness.max_age_days(),
        }
        # The source an answer would read the model from (Engine._source_name).
        wanted = node.spec.data_source or default_source
        if source is not None and wanted != source:
            item["status"] = "skipped"
            item["detail"] = (
                f"on data source `{wanted}`, not `{source}`"
                if wanted
                else f"no data source named for it, and `{source}` is not the default"
            )
            out.append(item)
            continue
        if dim.sensitivity:
            # Personal or sensitive data (LGPD): its range is never listed.
            item.update(status="skipped", reason="sensitive")
            out.append(item)
            continue
        day = as_of or planner.now().date()
        item["as_of"] = day.isoformat()
        try:
            ranged = planner.plan_time_range(
                item["time_dimension"], Principal(channel="cli"), as_of=day
            )
        except PolicyError as exc:
            item.update(_policy_cause(planner, item["time_dimension"], day))
            if item["status"] == "error" and details is not None:
                details[name] = f"{type(exc).__name__}: {exc}"
            out.append(item)
            continue
        except CosmosError as exc:
            _freshness_error(item, exc, details)
            out.append(item)
            continue
        try:
            table = connector.execute(ranged.sql)
            row = table.to_pylist()[0] if table.num_rows else {}
            through = _iso_day(row.get("max_day"))
        except CosmosError as exc:
            _freshness_error(item, exc, details)
            out.append(item)
            continue
        except ValueError:
            item.update(status="error", detail="the latest day is not a date")
            out.append(item)
            continue
        entry = freshness_entry(item | {"data_through": through}, day)
        item.update(data_through=entry["data_through"], age_days=entry["age_days"])
        if "error" in entry:
            item.update(status="error", detail=entry["error"])
        elif entry["data_through"] is None:
            item.update(status="error", detail="no row passes the model's row filters")
        else:
            item["status"] = "stale" if entry["stale"] else "ok"
        out.append(item)
    return out


def _policy_cause(planner: Any, member: str, day: dt.date) -> dict[str, Any]:
    """Why the freshness query of ``member`` was refused without a user context: when it
    plans with every declared user attribute set, a row filter needs a user attribute
    (``skipped``, ``row_filters_need_user``: one record cannot stand for every user);
    otherwise the model itself is wrong, such as a row filter on an undeclared ``$user``
    field (``error``, ``model_error``)."""
    from cosmos_semantic.errors import PolicyError
    from cosmos_semantic.planner import Principal

    # Placeholder values, only to plan: this SQL never runs.
    anyone = Principal(user={f: "x" for f in planner.graph.project.user_context}, channel="cli")
    try:
        planner.plan_time_range(member, anyone, as_of=day)
    except PolicyError:
        return {"status": "error", "reason": "model_error", "detail": "PolicyError"}
    except CosmosError as exc:
        return {"status": "error", "reason": "model_error", "detail": type(exc).__name__}
    return {
        "status": "skipped",
        "reason": "row_filters_need_user",
        "detail": "a row filter needs a user attribute",
    }


def _freshness_error(
    item: dict[str, Any], exc: CosmosError, details: dict[str, str] | None
) -> None:
    item.update(status="error", detail=type(exc).__name__)
    if details is not None:
        details[item["model"]] = f"{type(exc).__name__}: {exc}"


def freshness_failed(run: dict[str, Any]) -> list[dict[str, Any]]:
    """The freshness entries of a run that are stale or failed (DEC-90), whatever its mode."""
    return [f for f in run.get("freshness") or [] if f.get("status") in ("stale", "error")]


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
    """A run is healthy when every rule test passes, no reconciliation or verified question
    fails or errors and, under ``freshness_mode: fail`` (DEC-90), no model is stale or failed
    its freshness check, and under ``alerts_mode: fail`` (DEC-110), no alert fired or failed to
    be checked. A run recorded without a mode (before DEC-90) is judged as before."""
    from cosmos_semantic.alerts import alerts_failed

    bad = {"fail", "error"}
    if run.get("freshness_mode") == "fail" and freshness_failed(run):
        return False
    if run.get("alerts_mode") == "fail" and alerts_failed(run):
        return False
    return run["rule_tests"]["failed"] == 0 and not any(
        r["outcome"] in bad for r in run["reconciliations"] + run.get("verified_questions", [])
    )


def append_run(path: str | Path, run: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(run, ensure_ascii=False, default=str) + "\n")


class RunsLogError(ValueError):
    """A line of the check runs log is not valid JSON, or not a record of the shape ``cosmos
    check`` writes (DEC-175). The message gives the line number only, never the file's path
    or contents, and callers log only the exception's type."""


def _is_str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _check_record_shape(record: dict[str, Any]) -> bool:
    """Whether a check record has the shape its readers rely on: ``freshness`` a list of
    objects whose ``model``, when present, is a string; ``reconciliations`` a list of objects
    with a string ``id``, a string ``outcome`` and a list of string ``metrics``. Other keys are
    read defensively."""
    freshness = record.get("freshness")
    if freshness is not None:
        if not isinstance(freshness, list):
            return False
        for entry in freshness:
            if not isinstance(entry, dict):
                return False
            if "model" in entry and not isinstance(entry["model"], str):
                return False
    cases = record.get("reconciliations")
    if cases is not None:
        if not isinstance(cases, list):
            return False
        for case in cases:
            if not isinstance(case, dict) or not isinstance(case.get("id"), str):
                return False
            if not isinstance(case.get("outcome"), str):
                return False
            if not _is_str_list(case.get("metrics", [])):
                return False
    return True


def read_runs(path: str | Path | None) -> Iterator[dict[str, Any]]:
    """Check runs in the order they were recorded; nothing when there is no log yet.

    Raises ``RunsLogError`` (a ``ValueError``) when a line is not valid JSON, not an object,
    or a check record of the wrong shape (DEC-175). One bad line makes the whole log
    unreadable rather than being skipped: skipping it could present an older check as the
    latest one."""
    if path is None or not Path(path).exists():
        return
    with Path(path).open(encoding="utf-8") as fh:
        for number, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except ValueError:
                # `from None`: the parse error's message can quote the line.
                raise RunsLogError(f"line {number} of the check runs log is not JSON") from None
            if not isinstance(record, dict):
                raise RunsLogError(f"line {number} of the check runs log is not an object")
            if record.get("event") == "check":
                if not _check_record_shape(record):
                    raise RunsLogError(f"line {number} of the check runs log is not a check record")
                yield record
