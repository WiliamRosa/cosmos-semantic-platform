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

Delivery is a webhook, an email, or both, and happens once per run when at least one alert
fires: one HTTP POST of a JSON payload (``send_webhook``), and one plain-text email over SMTP
with the same payload (``send_email``), through STARTTLS or implicit TLS; plaintext only to
this machine, with an explicit opt-in. The SMTP password is read from ``COSMOS_SMTP_PASSWORD``
only, and neither the password, the user nor the recipients are ever printed or recorded.
"""

from __future__ import annotations

import datetime as dt
import decimal
import ipaddress
import json
import math
import re
import smtplib
import ssl
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from pydantic import ValidationError

from cosmos_semantic.compiler import TIME_GRAINS, Issue
from cosmos_semantic.errors import CosmosError, PolicyError

if TYPE_CHECKING:
    from cosmos_semantic.compiler import DimensionRef, SemanticGraph
    from cosmos_semantic.connectors import Connector
    from cosmos_semantic.planner import QueryRequest
    from cosmos_semantic.spec import Alert

ALERT_MODES = ("fail", "warn")
# Statuses of an evaluated alert.
FIRING, OK, SKIPPED, ERROR = "firing", "ok", "skipped", "error"
WEBHOOK_TIMEOUT = 10.0
EMAIL_TIMEOUT = 10.0
SMTP_SECURITY = ("starttls", "tls")
_DEFAULT_PORTS = {"starttls": 587, "tls": 465, "plain": 25}
_PLAN_DIALECT = "duckdb"
_LOCAL_HOSTS = ("localhost",)
# The name ``_masked`` gives a reference in a metric filter; ``_columns`` leaves it out.
_PLACEHOLDER = "__cosmos_alert_ref"
# Identifier quoting that standard SQL does not read (MySQL backticks, T-SQL brackets).
_DIALECT_QUOTING = re.compile(r"[`\[\]]")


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


def alert_issues(
    graph: SemanticGraph, dialects: Mapping[str | None, str] | None = None
) -> list[Issue]:
    """Errors for ``cosmos validate``: a duplicate name, an unknown metric, a time dimension
    that is not one, or a request the planner refuses (such as a cumulative metric, which
    ``fill_periods`` does not take yet). Planned with every declared user attribute set, so a
    row filter that needs a user is not an error here; ``cosmos check`` skips that alert.

    ``dialects`` maps each data source's name to its dialect, with ``None`` for the default
    source (``cosmos validate --connections``). An alert whose metric lives on one of them is
    then read and planned in that dialect, as ``cosmos check`` does, so a MySQL backtick or a
    T-SQL bracket is not refused. Otherwise its expressions are read as standard SQL, and
    dialect-specific quoting fails closed (see ``_columns``)."""
    from cosmos_semantic.planner import Planner, Principal

    issues: list[Issue] = []
    seen: set[str] = set()
    planners = {_PLAN_DIALECT: Planner(graph, _PLAN_DIALECT)}
    planner = planners[_PLAN_DIALECT]
    anyone = Principal(user={f: "x" for f in graph.project.user_context}, channel="cli")
    today = planner.now().date()
    for alert in graph.project.alerts:
        where = f"alerts.{alert.name}"
        if alert.name in seen:
            issues.append(Issue("error", where, "duplicate alert name"))
            continue
        seen.add(alert.name)
        dialect = _alert_dialect(graph, alert, dialects)
        problem = _shape_problem(graph, alert, dialect)
        if problem:
            issues.append(Issue("error", where, problem))
            continue
        if dialect is not None and dialect not in planners:
            planners[dialect] = Planner(graph, dialect)
        try:
            planners[dialect or _PLAN_DIALECT].plan(alert_request(alert, today), anyone)
        except (CosmosError, ValidationError) as exc:
            issues.append(Issue("error", where, f"cannot be checked: {type(exc).__name__}: {exc}"))
    return issues


def _alert_dialect(
    graph: SemanticGraph, alert: Alert, dialects: Mapping[str | None, str] | None
) -> str | None:
    """The dialect of the data source the alert's metric lives on, from ``dialects``, or None
    when it is not known: no ``dialects``, an unknown metric, measures on more than one data
    source (the planner refuses that), or a source ``dialects`` does not name."""
    from cosmos_semantic.compiler import metric_refs, metrics_under

    if not dialects:
        return None
    if alert.metric in graph.measure_owner:
        measures = [alert.metric]
    elif alert.metric in graph.metrics:
        measures = [
            ref
            for name in metrics_under(graph, alert.metric)
            for ref in metric_refs(graph.metrics[name])
            if ref in graph.measure_owner
        ]
    else:
        return None
    sources = {graph.models[graph.measure_owner[m]].spec.data_source for m in measures}
    if len(sources) != 1:
        return None
    return dialects.get(next(iter(sources)))


def _shape_problem(graph: SemanticGraph, alert: Alert, dialect: str | None = None) -> str | None:
    """Why ``alert`` cannot be checked, or None. ``dialect`` is the data source's, when known
    (``cosmos check``); without it (``cosmos validate``), an expression is read as standard
    SQL and one with dialect-specific quoting fails closed (see ``_columns``)."""
    if alert.metric not in graph.metrics and alert.metric not in graph.measure_owner:
        return f"unknown metric or measure `{alert.metric}`"
    try:
        ref = graph.resolve_dimension(alert.time_dimension)
        dim = graph.dimension(ref)
    except (CosmosError, KeyError, ValueError):
        return f"unknown time dimension `{alert.time_dimension}`"
    if dim.type != "time" or getattr(ref, "grain", None):
        return f"`{alert.time_dimension}` is not a time dimension (write it without a grain)"
    members = [alert.time_dimension, *_filter_members(alert), *_metric_filter_members(graph, alert)]
    bound = _rule_binding_refs(graph, members, dialect) + _metric_filter_column_refs(
        graph, alert.metric, dialect
    )
    if bound:
        # A rule input bound to a column or SQL expression rather than a dimension, or a metric
        # filter written with column names, has no `sensitivity` of its own: it is refused
        # when it reads the column of a dimension that has one.
        return f"an alert cannot read personal or sensitive data (LGPD): {'; '.join(bound)}"
    sensitive = list(
        dict.fromkeys(
            _sensitive_refs(graph, members) + _measure_sensitive_refs(graph, alert.metric, dialect)
        )
    )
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


def _metric_filter_members(graph: SemanticGraph, alert: Alert) -> list[str]:
    """The members the filters of the alert's metric, and of every metric it uses, read."""
    from cosmos_semantic.compiler import metrics_under
    from cosmos_semantic.expressions import REF_RE

    out: list[str] = []
    for name in metrics_under(graph, alert.metric):
        own = getattr(graph.metrics[name], "filter", None)
        if own:
            out += REF_RE.findall(own)
    return out


def _sensitive_refs(graph: SemanticGraph, members: list[str]) -> list[str]:
    """The dimensions with a ``sensitivity`` that ``members`` may read, as
    ``model.dimension``. A member that could mean several dimensions (a bare name on several
    models, a rule that applies to several) counts every one of them, so an ambiguous
    reference fails closed. A reference that matches nothing is left to the planner."""
    found: list[str] = []
    for member in members:
        for ref in _candidates(graph, member):
            label = f"`{ref.model}.{ref.name}`"
            if graph.dimension(ref).sensitivity and label not in found:
                found.append(label)
    return found


def _metric_filter_column_refs(
    graph: SemanticGraph, metric: str, dialect: str | None = None
) -> list[str]:
    """For the alert's metric and every metric it uses: the filter's column names (outside its
    ``{member}`` references, which ``_metric_filter_members`` checks) that read the column of
    a dimension with a ``sensitivity``, described for the message.

    The planner applies a metric's filter to every measure under that metric, on the measure's
    model, so the filter is checked against the model of each of those measures: a filter over
    several models fails closed on all of them."""
    from cosmos_semantic.compiler import metric_refs, metrics_under

    found: list[str] = []
    for name in metrics_under(graph, metric):
        own = getattr(graph.metrics[name], "filter", None)
        if not own:
            continue
        models = dict.fromkeys(
            graph.measure_owner[ref]
            for under in metrics_under(graph, name)
            for ref in metric_refs(graph.metrics[under])
            if ref in graph.measure_owner
        )
        read = _columns(_masked(own), dialect)
        for model in models:
            personal = _sensitive_dims(graph, model, read, dialect)
            text = (
                f"the filter of metric `{name}` (`{own}`) reads {', '.join(personal)} "
                "(with a `sensitivity`)"
            )
            if personal and text not in found:
                found.append(text)
    return found


def _masked(sql: str) -> str:
    """``sql`` with its ``{member}`` references and ``$user`` fields replaced by placeholder
    names, which ``_columns`` leaves out, so only the raw column names it reads remain."""
    from cosmos_semantic.expressions import REF_RE, USER_RE

    return USER_RE.sub(_PLACEHOLDER, REF_RE.sub(_PLACEHOLDER, sql))


def _rule_binding_refs(
    graph: SemanticGraph, members: list[str], dialect: str | None = None
) -> list[str]:
    """For the business rules among ``members``, on every model the member may mean: each
    input bound to a column or SQL expression (not a dimension) that reads the column of a
    dimension with a ``sensitivity``, described for the message."""
    found: list[str] = []
    for member in members:
        for ref in _candidates(graph, member):
            rule = graph.rules.get(ref.name)
            if rule is None:
                continue
            node = graph.models[ref.model]
            for binding in rule.applies_to:
                if binding.model != ref.model:
                    continue
                for name, target in binding.bind.items():
                    if target in node.dimensions:
                        continue  # the rule dimension already carries its sensitivity
                    personal = _sensitive_dims(graph, ref.model, _columns(target, dialect), dialect)
                    text = (
                        f"the rule `{ref.model}.{ref.name}` binds `{name}` to `{target}`, which "
                        f"reads {', '.join(personal)} (with a `sensitivity`)"
                    )
                    if personal and text not in found:
                        found.append(text)
    return found


def _candidates(graph: SemanticGraph, member: str) -> list[DimensionRef]:
    """Every dimension that ``member`` can resolve to, whatever the context: the planner
    resolves a rule per model and a bare name by the query's models, so the personal-data
    check must not depend on which one it picks. Each is what ``resolve_dimension`` gives in
    the context of one model; the grain is left out, since any grain reads the same column."""
    head, _, tail = member.rpartition("__")
    if head and tail in TIME_GRAINS:
        member = head
    found: list[DimensionRef] = []
    for context in [None, *graph.models]:
        try:
            ref = graph.resolve_dimension(member, context=context)
        except CosmosError:
            continue
        if ref not in found:
            found.append(ref)
    return found


def _measure_sensitive_refs(
    graph: SemanticGraph, metric: str, dialect: str | None = None
) -> list[str]:
    """The dimensions with a ``sensitivity`` whose columns a measure of ``metric`` (directly
    or through the metrics it uses) aggregates, as ``model.dimension``: a sum or a count of a
    personal column, filtered down to one person, would describe that person."""
    from cosmos_semantic.compiler import metric_refs, metrics_under

    if metric in graph.measure_owner:
        measures = [metric]
    else:
        measures = [
            ref
            for name in metrics_under(graph, metric)
            for ref in metric_refs(graph.metrics[name])
            if ref in graph.measure_owner
        ]
    found: list[str] = []
    for measure in dict.fromkeys(measures):
        node, spec = graph.measure(measure)
        if spec.expr is None and spec.agg == "count":
            continue  # counts rows, reads no column
        read = _columns(spec.expr or spec.name, dialect)
        for label in _sensitive_dims(graph, node.name, read, dialect):
            if label not in found:
                found.append(label)
    return found


def _sensitive_dims(
    graph: SemanticGraph, model: str, read: set[str], dialect: str | None = None
) -> list[str]:
    """The dimensions of ``model`` with a ``sensitivity`` whose columns are among ``read``,
    as ``model.dimension``."""
    return [
        f"`{model}.{dim.name}`"
        for dim in graph.models[model].dimensions.values()
        if dim.sensitivity and read & _columns(dim.expr or dim.name, dialect)
    ]


def _columns(sql: str, dialect: str | None = None) -> set[str]:
    """The column names an expression reads, lower case, without ``_masked`` placeholders.

    It is read as the planner reads it (``read_expression``): standard SQL first, then the
    data source's ``dialect`` for what standard SQL cannot read (a T-SQL ``[column]``, a MySQL
    backtick). When the expression does not parse, or when the dialect is unknown and the
    expression has dialect-specific quoting (backticks, brackets), every identifier in it
    counts as well, so the check fails closed."""
    import sqlglot
    from sqlglot import exp

    from cosmos_semantic.expressions import STANDARD_SQL, read_expression

    words = {w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", sql)}
    try:
        tree = read_expression(sql, dialect or STANDARD_SQL)
    except (CosmosError, sqlglot.errors.SqlglotError):
        names = words
    else:
        names = {c.name.lower() for c in tree.find_all(exp.Column)}
        if dialect is None and _DIALECT_QUOTING.search(sql):
            names |= words
    return {n for n in names if not n.startswith(_PLACEHOLDER)}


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
        problem = _shape_problem(graph, alert, connector.dialect)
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


def format_alert_value(value: float | None) -> str:
    """A period's value as people read it, the same on the terminal and in the email: `-` for
    none, a whole number without decimals, otherwise up to four decimals."""
    if value is None:
        return "-"
    return f"{int(value):,}" if float(value).is_integer() else f"{round(value, 4):,}"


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


# -- delivery: an email ------------------------------------------------------------------------


@dataclass(frozen=True)
class EmailSettings:
    """Where and how a run's firing alerts are emailed. ``password`` comes from
    ``COSMOS_SMTP_PASSWORD`` only and is left out of ``repr``."""

    recipients: tuple[str, ...]
    host: str | None
    port: int | None
    sender: str | None
    user: str | None = None
    password: str | None = field(default=None, repr=False)
    security: str = "starttls"
    allow_local_plaintext: bool = False

    @property
    def mode(self) -> str:
        """``starttls``, ``tls`` or, only to this machine with the opt-in, ``plain``."""
        if self.allow_local_plaintext and self.host and _is_local(self.host):
            return "plain"
        return self.security

    @property
    def target(self) -> str:
        """The server and the number of recipients, never an address, the user or the
        password: the runs log reaches every console user."""
        host = self.host or "?"
        if ":" in host:
            host = f"[{host}]"
        port = self.port or _DEFAULT_PORTS.get(self.mode, 587)
        count = len(self.recipients)
        return f"smtp+{self.mode}://{host}:{port} ({count} recipient{'' if count == 1 else 's'})"


def email_settings(
    recipients: str | None,
    *,
    host: str | None = None,
    port: int | None = None,
    sender: str | None = None,
    user: str | None = None,
    security: str | None = None,
    allow_local_plaintext: bool = False,
    env: Mapping[str, str] | None = None,
) -> EmailSettings | None:
    """The email settings from the options, falling back on ``COSMOS_ALERTS_EMAIL``,
    ``COSMOS_SMTP_HOST``, ``COSMOS_SMTP_PORT``, ``COSMOS_SMTP_FROM``, ``COSMOS_SMTP_USER`` and
    ``COSMOS_SMTP_SECURITY``; the password only from ``COSMOS_SMTP_PASSWORD``. None when no
    recipient is named. A port that is not a number is kept as 0, which ``email_problem``
    refuses."""
    import os

    env = os.environ if env is None else env
    to = recipients or env.get("COSMOS_ALERTS_EMAIL") or ""
    if not to.strip():
        return None
    raw_port: Any = port if port is not None else env.get("COSMOS_SMTP_PORT") or None
    try:
        number = int(raw_port) if raw_port is not None else None
    except ValueError:
        number = 0
    mode = (security or env.get("COSMOS_SMTP_SECURITY") or "").strip().lower()
    if not mode:
        mode = "tls" if number == 465 else "starttls"
    return EmailSettings(
        recipients=tuple(r.strip() for r in to.split(",")),
        host=(host or env.get("COSMOS_SMTP_HOST") or "").strip() or None,
        port=number,
        sender=(sender or env.get("COSMOS_SMTP_FROM") or "").strip() or None,
        user=(user or env.get("COSMOS_SMTP_USER") or "").strip() or None,
        password=env.get("COSMOS_SMTP_PASSWORD") or None,
        security=mode,
        allow_local_plaintext=allow_local_plaintext,
    )


def _address_problem(address: str) -> bool:
    """Whether ``address`` is not one plain ``local@domain`` address."""
    if not address or any(c in address for c in '\r\n\0,;<>"() \t'):
        return True
    name, addr = parseaddr(address)
    if name or addr != address:
        return True
    local, _, domain = address.rpartition("@")
    return not local or not domain or "@" in local or "." not in domain.strip(".")


def email_problem(settings: EmailSettings) -> str | None:
    """Why the email settings are refused, or None. The recipients and the sender must be
    plain addresses; the server needs a host and a valid port; the connection uses STARTTLS
    or implicit TLS, and plaintext only to localhost or a loopback address with the opt-in;
    a user needs ``COSMOS_SMTP_PASSWORD``. The message never quotes an address or a secret."""
    bad = sum(1 for r in settings.recipients if _address_problem(r))
    if bad:
        return f"{bad} of the alerts email recipients {'is' if bad == 1 else 'are'} not a valid address"
    if not settings.host:
        return "the alerts email needs an SMTP host (--alerts-smtp-host or COSMOS_SMTP_HOST)"
    if settings.port is not None and not 0 < settings.port < 65536:
        return "the SMTP port is not a valid port number"
    if not settings.sender or _address_problem(settings.sender):
        return (
            "the alerts email needs a valid sender address (--alerts-smtp-from or COSMOS_SMTP_FROM)"
        )
    if settings.security not in SMTP_SECURITY:
        return "the SMTP security must be `starttls` or `tls`"
    if settings.allow_local_plaintext and not _is_local(settings.host):
        return (
            "the alerts email must use STARTTLS or TLS; plaintext is accepted only to "
            "localhost, with --alerts-email-allow-local-plaintext"
        )
    if settings.user and not settings.password:
        return "an SMTP user needs its password in COSMOS_SMTP_PASSWORD"
    return None


def _email_text(payload: dict[str, Any], project: str | None) -> str:
    lines = [
        f"{len(payload.get('alerts', []))} threshold alert(s) fired"
        + (f" in {project}" if project else "")
        + ". Cosmos Semantic alerts notify; they never act.",
        "",
    ]
    for item in payload.get("alerts", []):
        lines.append(f"- {item['name']}: {item['summary']}")
        if item.get("description"):
            lines.append(f"  {item['description']}")
        if item.get("owner"):
            lines.append(f"  owner: {item['owner']}")
        for period in item.get("periods", []):
            value = format_alert_value(period.get("value"))
            lines.append(f"  {period['period']}: {value}")
        evidence = item.get("evidence") or {}
        if evidence.get("result_hash"):
            lines.append(f"  result_hash {evidence['result_hash']}")
        lines.append("")
    lines += [
        f"run {payload.get('run_id')} at {payload.get('at')}, data source "
        f"{payload.get('data_source')}, model_hash {payload.get('model_hash')}",
        "",
        "The payload, as the webhook receives it:",
        "",
        json.dumps(payload, ensure_ascii=False, default=str, indent=2),
        "",
    ]
    return "\n".join(lines)


def _one_line(text: str) -> str:
    return " ".join(text.split())


def alert_email(
    settings: EmailSettings, payload: dict[str, Any], project: str | None = None
) -> EmailMessage:
    """The plain-text email of a run: the subject names how many alerts fire and the
    project; the body lists them with their values and carries the webhook's payload."""
    from cosmos_semantic.evidence import engine_version

    count = len(payload.get("alerts", []))
    message = EmailMessage()
    message["Subject"] = _one_line(
        f"[cosmos] {count} alert{'' if count == 1 else 's'} firing"
        + (f" in {project}" if project else "")
    )
    message["From"] = settings.sender
    message["To"] = ", ".join(settings.recipients)
    message["Date"] = formatdate(localtime=False)
    message["Message-ID"] = make_msgid(domain=(settings.sender or "@cosmos").rpartition("@")[2])
    message["X-Mailer"] = f"cosmos-semantic/{engine_version()}"
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(_email_text(payload, project), charset="utf-8")
    return message


def send_email(
    settings: EmailSettings,
    payload: dict[str, Any],
    *,
    project: str | None = None,
    timeout: float = EMAIL_TIMEOUT,
    smtp: type[smtplib.SMTP] | None = None,
    smtp_ssl: type[smtplib.SMTP_SSL] | None = None,
) -> dict[str, Any]:
    """Sends one email of the firing alerts. Never raises: the result says ``sent`` or
    ``failed`` with a detail that names the SMTP status or the kind of error, never a server
    message, an address, the user or the password. STARTTLS is required unless the
    connection is implicit TLS, or plaintext to this machine with the opt-in; the server's
    certificate is verified. ``smtp`` and ``smtp_ssl`` replace the classes for tests."""
    result: dict[str, Any] = {
        "target": settings.target,
        "alerts": len(payload.get("alerts", [])),
    }
    problem = email_problem(settings)
    if problem:
        return result | {"status": "failed", "detail": problem}
    mode = settings.mode
    port = settings.port or _DEFAULT_PORTS[mode]
    context = ssl.create_default_context()
    try:
        message = alert_email(settings, payload, project)
        if mode == "tls":
            client = (smtp_ssl or smtplib.SMTP_SSL)(
                settings.host, port, timeout=timeout, context=context
            )
        else:
            client = (smtp or smtplib.SMTP)(settings.host, port, timeout=timeout)
        with client:
            if mode == "starttls":
                client.ehlo()
                # Raises SMTPNotSupportedError when the server does not offer it: the
                # message and the password never go out in the clear.
                client.starttls(context=context)
                client.ehlo()
            if settings.user:
                client.login(settings.user, settings.password or "")
            refused = client.send_message(message) or {}
    except smtplib.SMTPRecipientsRefused as exc:
        return result | {
            "status": "failed",
            "detail": f"every recipient was refused ({len(exc.recipients)})",
        }
    except smtplib.SMTPResponseException as exc:
        # The code and the type only: the server's text may quote the user or an address.
        return result | {
            "status": "failed",
            "detail": f"SMTP {exc.smtp_code} ({type(exc).__name__})",
        }
    except (smtplib.SMTPException, OSError, ValueError) as exc:
        return result | {"status": "failed", "detail": f"could not send ({type(exc).__name__})"}
    out = result | {"status": "sent"}
    if refused:
        out["refused"] = len(refused)
    return out
