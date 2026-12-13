"""Threshold alerts on metrics (DEC-110): they notify and never act.

A model declares ``alerts``, such as "daily net revenue below 1000 for 3 days". With a data
source, ``cosmos check`` evaluates each one: it asks for the metric at the alert's grain over
the last ``for`` complete periods before the run's ``as_of`` (the current, partial period is
left out), through the same planner and the same evidence as any answer, with
``fill_periods`` so a period without facts is still a period. The alert fires when every one
of those periods is strictly below (or above) the threshold; a period with no value (no facts
for a sum, or NULL) does not meet the condition, and a value equal to the threshold does not
either.

The check runs as an operator with no user context, as the freshness check (DEC-90) does: an
alert on a metric whose row filters need a user is ``skipped`` (``row_filters_need_user``).

The runs log reaches every console user, so an entry keeps the alert's status, its periods and
the evidence hashes (``sql_hash``, ``result_hash``) but never a metric value. The values go to
the terminal of the person who ran the check, to ``--json`` and to the webhook.

Delivery, in this first slice, is a webhook only: one HTTP POST of a JSON payload when at
least one alert fires (``send_webhook``). Email is a later slice.
"""

from __future__ import annotations

import datetime as dt
import decimal
import ipaddress
import json
import math
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from pydantic import ValidationError

from cosmos_semantic.compiler import TIME_GRAINS, Issue
from cosmos_semantic.errors import CosmosError, PolicyError

if TYPE_CHECKING:
    from cosmos_semantic.compiler import SemanticGraph
    from cosmos_semantic.connectors import Connector
    from cosmos_semantic.planner import QueryRequest
    from cosmos_semantic.spec import Alert

ALERT_MODES = ("fail", "warn")
# Statuses of an evaluated alert.
FIRING, OK, SKIPPED, ERROR = "firing", "ok", "skipped", "error"
WEBHOOK_TIMEOUT = 10.0
_PLAN_DIALECT = "duckdb"
_LOCAL_HOSTS = ("localhost",)


# -- periods -----------------------------------------------------------------------------------


def period_start(day: dt.date, grain: str) -> dt.date:
    """The first day of the period at ``grain`` (day, week from Monday, month) that holds
    ``day``."""
    if grain == "week":
        return day - dt.timedelta(days=day.weekday())
    if grain == "month":
        return day.replace(day=1)
    return day


def _shift(start: dt.date, grain: str, count: int) -> dt.date:
    """``start`` (a period start) moved by ``count`` periods."""
    if grain == "month":
        year, month = divmod(start.year * 12 + start.month - 1 + count, 12)
        return dt.date(year, month + 1, 1)
    return start + dt.timedelta(days=count * (7 if grain == "week" else 1))


def alert_periods(as_of: dt.date, grain: str, count: int) -> list[dt.date]:
    """The starts of the ``count`` complete periods just before the period of ``as_of``,
    oldest first. ``as_of`` is "today", so its own period is still partial and left out."""
    current = period_start(as_of, grain)
    return [_shift(current, grain, -i) for i in range(count, 0, -1)]


def alert_request(alert: Alert, as_of: dt.date) -> QueryRequest:
    """The request an alert asks: its metric at its grain over its periods, every period
    returned (``fill_periods``), under the alert's filters, at ``as_of``."""
    from cosmos_semantic.planner import QueryRequest

    periods = alert_periods(as_of, alert.grain, alert.for_periods)
    end = period_start(as_of, alert.grain)
    # The bounds are typed date literals, as in reference cases A85 to A87: Trino does not
    # compare a timestamp with a text value. Both are ISO dates the engine computed.
    ref = "{" + alert.time_dimension + "}"
    return QueryRequest(
        metrics=[alert.metric],
        dimensions=[f"{alert.time_dimension}__{alert.grain}"],
        filters=[
            *alert.filters,
            f"{ref} >= DATE '{periods[0].isoformat()}'",
            f"{ref} < DATE '{end.isoformat()}'",
        ],
        fill_periods=True,
        as_of=as_of,
    )


# -- the condition -----------------------------------------------------------------------------


def _number(value: Any) -> float | None:
    """A metric value as a float; None for NULL, NaN or anything that is not a number."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, decimal.Decimal):
        value = float(value)
    if not isinstance(value, (int, float)) or (isinstance(value, float) and math.isnan(value)):
        return None
    return float(value)


def condition_met(value: Any, condition: str, threshold: float) -> bool:
    """Whether one period's value meets the condition: strictly below or above the
    threshold. A value equal to it, or no value at all (NULL, NaN), does not."""
    number = _number(value)
    if number is None:
        return False
    return number < threshold if condition == "below" else number > threshold


def consecutive_met(values: Sequence[Any], condition: str, threshold: float) -> int:
    """How many of the latest periods in a row meet the condition (``values`` oldest
    first)."""
    count = 0
    for value in reversed(values):
        if not condition_met(value, condition, threshold):
            break
        count += 1
    return count


# -- validation --------------------------------------------------------------------------------


def alert_issues(graph: SemanticGraph) -> list[Issue]:
    """Errors for ``cosmos validate``: a duplicate name, an unknown metric, a time dimension
    that is not one, or a request the planner refuses (such as a cumulative metric, which
    ``fill_periods`` does not take yet). Planned with every declared user attribute set, so a
    row filter that needs a user is not an error here; ``cosmos check`` skips that alert."""
    from cosmos_semantic.planner import Planner, Principal

    issues: list[Issue] = []
    seen: set[str] = set()
    planner = Planner(graph, _PLAN_DIALECT)
    anyone = Principal(user={f: "x" for f in graph.project.user_context}, channel="cli")
    today = planner.now().date()
    for alert in graph.project.alerts:
        where = f"alerts.{alert.name}"
        if alert.name in seen:
            issues.append(Issue("error", where, "duplicate alert name"))
            continue
        seen.add(alert.name)
        problem = _shape_problem(graph, alert)
        if problem:
            issues.append(Issue("error", where, problem))
            continue
        try:
            planner.plan(alert_request(alert, today), anyone)
        except (CosmosError, ValidationError) as exc:
            issues.append(Issue("error", where, f"cannot be checked: {type(exc).__name__}: {exc}"))
    return issues


def _shape_problem(graph: SemanticGraph, alert: Alert) -> str | None:
    if alert.metric not in graph.metrics and alert.metric not in graph.measure_owner:
        return f"unknown metric or measure `{alert.metric}`"
    try:
        ref = graph.resolve_dimension(alert.time_dimension)
        dim = graph.dimension(ref)
    except (CosmosError, KeyError, ValueError):
        return f"unknown time dimension `{alert.time_dimension}`"
    if dim.type != "time" or getattr(ref, "grain", None):
        return f"`{alert.time_dimension}` is not a time dimension (write it without a grain)"
    sensitive = _sensitive_refs(graph, [alert.time_dimension, *_filter_members(alert)])
    if sensitive:
        # The check runs as an operator, whom the planner lets filter by personal data; the
        # values per period could then describe one person and reach an off-box webhook.
        return (
            f"an alert cannot read personal or sensitive data (LGPD): {', '.join(sensitive)} "
            "has a `sensitivity`"
        )
    return None


def _filter_members(alert: Alert) -> list[str]:
    from cosmos_semantic.expressions import filter_refs

    return [ref for item in alert.filters for ref in filter_refs(item)]


def _sensitive_refs(graph: SemanticGraph, members: list[str]) -> list[str]:
    """The dimensions with a ``sensitivity`` that ``members`` may read, as
    ``model.dimension``. A member that could mean several dimensions (a bare name on several
    models, a rule that applies to several) counts every one of them, so an ambiguous
    reference fails closed. A reference that matches nothing is left to the planner."""
    found: list[str] = []
    for member in members:
        for model, name in _candidates(graph, member):
            node = graph.models.get(model)
            dim = node.dimensions.get(name) if node is not None else None
            label = f"`{model}.{name}`"
            if dim is not None and dim.sensitivity and label not in found:
                found.append(label)
    return found


def _candidates(graph: SemanticGraph, member: str) -> list[tuple[str, str]]:
    """Every ``(model, dimension)`` that ``member`` can resolve to, whatever the context:
    the planner resolves a rule per model and a bare name by the query's models, so the
    personal-data check must not depend on which one it picks."""
    head, _, tail = member.rpartition("__")
    if head and tail in TIME_GRAINS:
        member = head
    if member.startswith("rule."):
        name = member[5:]
        return [(m, name) for m in graph.rule_models.get(name, [])]
    if "." in member:
        model, name = member.split(".", 1)
        return [(model, name)]
    return [(m, member) for m, node in graph.models.items() if member in node.dimensions]


# -- evaluation --------------------------------------------------------------------------------


def check_alerts(
    graph: SemanticGraph,
    connector: Connector | None,
    *,
    source: str | None = None,
    default_source: str | None = None,
    as_of: dt.date | None = None,
    values: dict[str, list[dict[str, Any]]] | None = None,
    details: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Evaluates every alert of the model (DEC-110) on ``connector``, for the run and the
    runs log. Without a connector, or without alerts, nothing is checked (an empty list).

    Each entry has the alert, its condition, the periods checked, how many of the latest ones
    in a row meet the condition (``periods_met``), a status (``firing``, ``ok``, ``skipped`` or
    ``error``) and the answer's evidence hashes; never a metric value nor a database message.
    ``values``, when given, receives each evaluated alert's periods with their values, and
    ``details`` the full error message, by alert name, for the terminal and the webhook. An
    alert whose metric is on another data source than ``source`` is ``skipped``, as freshness
    entries are."""
    from cosmos_semantic.evidence import EvidenceBuilder
    from cosmos_semantic.planner import Planner, Principal
    from cosmos_semantic.service import _iso_day

    out: list[dict[str, Any]] = []
    if connector is None or not graph.project.alerts:
        return out
    planner = Planner(graph, connector.dialect, connector.config.schema_map)
    builder = EvidenceBuilder(graph)
    principal = Principal(channel="cli")
    day = as_of or planner.now().date()
    seen: set[str] = set()
    for alert in graph.project.alerts:
        condition, threshold = alert.condition
        periods = alert_periods(day, alert.grain, alert.for_periods)
        item: dict[str, Any] = {
            "name": alert.name,
            "metric": alert.metric,
            "time_dimension": alert.time_dimension,
            "grain": alert.grain,
            "condition": condition,
            "threshold": threshold,
            "for": alert.for_periods,
            "as_of": day.isoformat(),
            "periods": [p.isoformat() for p in periods],
        }
        if alert.owner:
            item["owner"] = alert.owner
        out.append(item)
        if alert.name in seen:
            item.update(status=ERROR, detail="duplicate alert name")
            continue
        seen.add(alert.name)
        problem = _shape_problem(graph, alert)
        if problem:
            item.update(status=ERROR, reason="model_error", detail=problem)
            continue
        request = alert_request(alert, day)
        try:
            compiled = planner.plan(request, principal)
        except PolicyError as exc:
            item.update(_policy_cause(planner, request))
            if item["status"] == ERROR and details is not None:
                details[alert.name] = f"{type(exc).__name__}: {exc}"
            continue
        except CosmosError as exc:
            _error(item, exc, details, "model_error")
            continue
        wanted = compiled.data_source or default_source
        if source is not None and wanted != source:
            item.update(
                status=SKIPPED,
                detail=f"on data source `{wanted}`, not `{source}`"
                if wanted
                else f"no data source named for it, and `{source}` is not the default",
            )
            continue
        try:
            table = connector.execute(compiled.sql)
        except CosmosError as exc:
            _error(item, exc, details)
            continue
        evidence = builder.build(
            request=request,
            compiled=compiled,
            principal=principal,
            data_source=source or wanted,
            table=table,
        )
        item["evidence"] = {
            "query_id": evidence["query_id"],
            "model_hash": evidence["model_hash"],
            "sql_hash": evidence["sql"]["hash"],
            "result_hash": evidence["result"]["hash"],
        }
        period_col = next(c.name for c in compiled.columns if c.kind == "dimension")
        metric_col = next(c.name for c in compiled.columns if c.kind == "metric")
        by_period: dict[str, Any] = {}
        try:
            for row in table.to_pylist():
                by_period[_iso_day(row.get(period_col)) or ""] = row.get(metric_col)
        except ValueError:
            item.update(status=ERROR, detail="a period is not a date")
            continue
        # A period the answer lacks has no value: it does not meet the condition.
        series = [by_period.get(p) for p in item["periods"]]
        met = consecutive_met(series, condition, threshold)
        item["periods_met"] = met
        item["periods_without_value"] = sum(1 for v in series if _number(v) is None)
        item["status"] = FIRING if met >= alert.for_periods else OK
        if values is not None:
            values[alert.name] = [
                {"period": p, "value": _number(v), "met": condition_met(v, condition, threshold)}
                for p, v in zip(item["periods"], series, strict=True)
            ]
    return out


def _policy_cause(planner: Any, request: QueryRequest) -> dict[str, Any]:
    """Why an alert's request was refused without a user context (as for freshness, DEC-90):
    when it plans with every declared user attribute set, a row filter needs a user
    (``skipped``: one evaluation cannot stand for every user); otherwise the model is wrong."""
    from cosmos_semantic.planner import Principal

    # Placeholder values, only to plan: this SQL never runs.
    anyone = Principal(user={f: "x" for f in planner.graph.project.user_context}, channel="cli")
    try:
        planner.plan(request, anyone)
    except CosmosError as exc:
        return {"status": ERROR, "reason": "model_error", "detail": type(exc).__name__}
    return {
        "status": SKIPPED,
        "reason": "row_filters_need_user",
        "detail": "a row filter needs a user attribute",
    }


def _error(
    item: dict[str, Any], exc: CosmosError, details: dict[str, str] | None, reason: str = ""
) -> None:
    # The entry keeps the error type only: a database message may quote the SQL.
    item.update(status=ERROR, detail=type(exc).__name__)
    if reason:
        item["reason"] = reason
    if details is not None:
        details[item["name"]] = f"{type(exc).__name__}: {exc}"


def alerts_failed(run: dict[str, Any]) -> list[dict[str, Any]]:
    """The alerts of a run that fired or could not be checked, whatever its mode."""
    return [a for a in run.get("alerts") or [] if a.get("status") in (FIRING, ERROR)]


def describe(item: dict[str, Any]) -> str:
    """``net_revenue below 1000 for 3 days``, without any value of the metric."""
    count = item["for"]
    unit = item["grain"] + ("" if count == 1 else "s")
    return f"{item['metric']} {item['condition']} {item['threshold']:g} for {count} {unit}"


# -- delivery: a webhook -----------------------------------------------------------------------


def redact_url(url: str) -> str:
    """The scheme and host of a webhook URL, never its path, query or credentials: they can
    carry a secret token."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or "?"
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        return "<invalid URL>"
    if ":" in host:
        host = f"[{host}]"
    return f"{parts.scheme or '?'}://{host}{port}/…"


def _is_local(host: str) -> bool:
    if host.lower() in _LOCAL_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def webhook_problem(url: str, *, allow_local_http: bool = False) -> str | None:
    """Why a webhook URL is refused, or None. Only ``https``; ``http`` only to this machine
    (localhost or a loopback address) and only with ``allow_local_http``."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
        _ = parts.port
    except ValueError:
        return "the alerts webhook is not a valid URL"
    if not host:
        return "the alerts webhook URL has no host"
    if parts.scheme == "https":
        return None
    if parts.scheme == "http":
        if allow_local_http and _is_local(host):
            return None
        return (
            "the alerts webhook must use https; http is accepted only to localhost, with "
            "--alerts-webhook-allow-local-http"
        )
    return "the alerts webhook must be an https URL"


def alert_payload(
    run: dict[str, Any], values: dict[str, list[dict[str, Any]]], graph: SemanticGraph
) -> dict[str, Any]:
    """The JSON a webhook receives: the run and every firing alert, with its values per period
    and the evidence hashes of the answer they came from."""
    declared = {a.name: a for a in graph.project.alerts}
    fired = []
    for item in run.get("alerts") or []:
        if item.get("status") != FIRING:
            continue
        alert = declared.get(item["name"])
        fired.append(
            {
                "name": item["name"],
                "summary": describe(item),
                "description": alert.description if alert else None,
                "owner": item.get("owner"),
                "metric": item["metric"],
                "time_dimension": item["time_dimension"],
                "grain": item["grain"],
                "filters": list(alert.filters) if alert else [],
                "condition": item["condition"],
                "threshold": item["threshold"],
                "for": item["for"],
                "as_of": item["as_of"],
                "periods": values.get(item["name"], []),
                "evidence": item.get("evidence"),
            }
        )
    return {
        "event": "cosmos.alerts.firing",
        "run_id": run.get("run_id"),
        "at": run.get("at"),
        "model_hash": run.get("model_hash"),
        "data_source": run.get("data_source"),
        "alerts": fired,
    }


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is not followed: it would send the payload to a host nobody configured."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


def send_webhook(
    url: str,
    payload: dict[str, Any],
    *,
    allow_local_http: bool = False,
    timeout: float = WEBHOOK_TIMEOUT,
) -> dict[str, Any]:
    """POSTs ``payload`` as JSON to ``url``. Never raises: the result says ``sent`` (a 2xx
    answer) or ``failed`` with a detail that never holds the URL beyond its host, nor the
    answer's body. A redirect is a failure; it is not followed."""
    from cosmos_semantic.evidence import engine_version

    result: dict[str, Any] = {"target": redact_url(url), "alerts": len(payload.get("alerts", []))}
    problem = webhook_problem(url, allow_local_http=allow_local_http)
    if problem:
        return result | {"status": "failed", "detail": problem}
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"),
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": f"cosmos-semantic/{engine_version()}",
        },
        method="POST",
    )
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=timeout) as response:
            status = response.status
    except urllib.error.HTTPError as exc:
        kind = "a redirect, not followed" if 300 <= exc.code < 400 else "an error"
        return result | {"status": "failed", "detail": f"HTTP {exc.code} ({kind})"}
    except (urllib.error.URLError, OSError, ValueError) as exc:
        # The type only: a message may quote the URL.
        reason = getattr(exc, "reason", None)
        kind = type(reason).__name__ if isinstance(reason, BaseException) else type(exc).__name__
        return result | {"status": "failed", "detail": f"could not connect ({kind})"}
    if not 200 <= status < 300:
        return result | {"status": "failed", "detail": f"HTTP {status}"}
    return result | {"status": "sent", "http_status": status}
