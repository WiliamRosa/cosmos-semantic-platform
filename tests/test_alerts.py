"""Threshold alerts on metrics in ``cosmos check`` (DEC-110): they notify and never act.

An alert asks for its metric at its grain over the last ``for`` complete periods before
``as_of``, through the planner, and fires when every period is strictly below (or above) the
threshold. The values are checked here against hand-written SQL on the DuckDB example data,
and on every other database against DuckDB's. Delivery is a webhook: https only (http to
localhost with an explicit opt-in), no redirect followed, the URL never printed in full; or an
email over STARTTLS or TLS (plaintext to localhost with an explicit opt-in), the password from
the environment only and never printed, the addresses never recorded."""

from __future__ import annotations

import datetime as dt
import decimal
import json
import shutil
import smtplib
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from cosmos_semantic import demo_data
from cosmos_semantic.alerts import (
    EmailSettings,
    alert_email,
    alert_issues,
    alert_payload,
    alert_periods,
    alert_request,
    check_alerts,
    condition_met,
    consecutive_met,
    email_problem,
    email_settings,
    redact_url,
    send_email,
    send_webhook,
    webhook_problem,
)
from cosmos_semantic.checks import run_checks, run_ok
from cosmos_semantic.cli import app
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.connectors import DataSourceConfig, connect
from cosmos_semantic.evidence import EvidenceBuilder, model_hash
from cosmos_semantic.loader import load_project
from cosmos_semantic.spec import Alert, Project, json_schema

from .conftest import EXAMPLE

runner = CliRunner()
SOURCES = [
    "postgres_connector",
    "sqlserver_connector",
    "databricks_connector",
    "snowflake_connector",
    "mysql_connector",
    "mariadb_connector",
    "oracle_connector",
    "bigquery_connector",
    "trino_connector",
]
COMPLETED = "{orders.status} = 'completed'"


def _alert(**fields) -> Alert:
    base = {
        "name": "low_revenue",
        "metric": "net_revenue",
        "time_dimension": "orders.ordered_at",
        "below": 1000,
        "for": 3,
    }
    if "above" in fields and "below" not in fields:
        del base["below"]
    return Alert.model_validate(base | fields)


def _graph(*alerts: Alert):
    project = load_project(EXAMPLE)
    return compile_project(project.model_copy(update={"alerts": list(alerts)}))


def _as_of(connector) -> dt.date:
    from cosmos_semantic.reference import server_today

    return server_today(connector)


# -- the spec ----------------------------------------------------------------------------------


def test_an_alert_takes_exactly_one_condition_and_a_number():
    with pytest.raises(ValidationError, match="exactly one of `below` or `above`"):
        Alert.model_validate({"name": "a", "metric": "m", "time_dimension": "o.t"})
    with pytest.raises(ValidationError, match="exactly one of `below` or `above`"):
        _alert(above=5, below=1)
    with pytest.raises(ValidationError, match="must be a number"):
        _alert(below=True)
    with pytest.raises(ValidationError):
        _alert(below=float("nan"))
    with pytest.raises(ValidationError):
        _alert(**{"for": 0})
    with pytest.raises(ValidationError):
        _alert(grain="hour")
    with pytest.raises(ValidationError, match="Extra inputs"):
        _alert(action="restart the pipeline")
    alert = _alert()
    assert alert.for_periods == 3 and alert.grain == "day" and alert.condition == ("below", 1000)
    # `for` is the name in YAML, in the dump and in the JSON Schema.
    assert alert.model_dump()["for"] == 3
    schema = json_schema()["$defs"]["Alert"]
    assert "for" in schema["properties"] and "for_periods" not in schema["properties"]
    assert "alerts" in json_schema()["properties"]


def test_a_model_without_alerts_keeps_its_hash():
    project = load_project(EXAMPLE)
    plain = project.model_copy(update={"alerts": []})
    assert "alerts" not in plain.model_dump(mode="json")
    assert "alerts" in project.model_dump(mode="json")  # the example declares some
    with_one = project.model_copy(update={"alerts": [_alert()]})
    assert model_hash(compile_project(plain)) != model_hash(compile_project(with_one))
    assert Project(version=1).model_dump().keys() >= {"verified_questions"}
    assert "alerts" not in Project(version=1).model_dump()


def test_validate_reports_alerts_that_cannot_be_checked():
    graph = _graph(
        _alert(),
        _alert(name="unknown", metric="nope"),
        _alert(name="not_time", time_dimension="orders.status"),
        _alert(name="grained", time_dimension="orders.ordered_at__day"),
        # fill_periods does not take cumulative metrics yet.
        _alert(name="rolling", metric="revenue_rolling_7_days"),
        _alert(),
        # A row filter that needs a user is not an error: `cosmos check` skips it.
        _alert(name="by_region", filters=["{customers.region} = 'Midwest'"]),
    )
    issues = {i.location: i.message for i in alert_issues(graph)}
    assert "alerts.unknown" in issues and "unknown metric" in issues["alerts.unknown"]
    assert "not a time dimension" in issues["alerts.not_time"]
    assert "not a time dimension" in issues["alerts.grained"]
    assert "cumulative" in issues["alerts.rolling"]
    assert issues["alerts.low_revenue"] == "duplicate alert name"
    assert "alerts.by_region" not in issues
    assert alert_issues(_graph()) == []


def _sensitive_graph():
    """The example model with `orders.ordered_at` marked personal, to test a sensitive time
    dimension (the example has no sensitive time dimension)."""
    project = load_project(EXAMPLE)
    for model in project.semantic_models:
        for dim in model.dimensions:
            if (model.name, dim.name) == ("customers", "created_at"):
                dim.sensitivity = "personal"
    return project


SENSITIVE_ALERTS = [
    _alert(name="by_email", filters=["{customers.email} = 'ana@example.com'"]),
    _alert(name="by_tax_id", filters=["{customers.tax_id} IN ('1', '2')", COMPLETED]),
    _alert(name="by_plan", metric="order_count", filters=["{customers.health_plan} = 'gold'"]),
    _alert(name="by_signup", time_dimension="customers.created_at", metric="customer_count"),
]


def test_alerts_on_personal_or_sensitive_data_are_refused(duckdb_connector):
    project = _sensitive_graph()
    graph = compile_project(project.model_copy(update={"alerts": SENSITIVE_ALERTS}))
    issues = {i.location: i.message for i in alert_issues(graph)}
    assert set(issues) == {f"alerts.{a.name}" for a in SENSITIVE_ALERTS}
    assert "`customers.email`" in issues["alerts.by_email"]
    assert "`customers.tax_id`" in issues["alerts.by_tax_id"]
    assert "`customers.health_plan`" in issues["alerts.by_plan"]
    assert "`customers.created_at`" in issues["alerts.by_signup"]
    assert all("personal or sensitive data" in m for m in issues.values())
    # `cosmos check` refuses them too: nothing runs, no value is computed.
    values: dict = {}
    entries = check_alerts(graph, duckdb_connector, values=values)
    assert {e["status"] for e in entries} == {"error"}
    assert {e["reason"] for e in entries} == {"model_error"}
    assert all("evidence" not in e for e in entries) and values == {}
    # A non-sensitive dimension of the same model is fine.
    ok = _alert(name="by_segment", filters=["{customers.segment} = 'SMB'"])
    assert alert_issues(_graph(ok)) == []


def _with_rules_and_personal_state():
    """The example model with `customers.state` personal (`sellers.state` is not) and two
    rules: `in_southeast` on the state of customers and of sellers, and `has_email` on the
    personal `customers.email` alone."""
    from cosmos_semantic.spec import BusinessRule

    project = load_project(EXAMPLE)
    for model in project.semantic_models:
        for dim in model.dimensions:
            if (model.name, dim.name) == ("customers", "state"):
                dim.sensitivity = "personal"
    rules = [
        BusinessRule.model_validate(
            {
                "name": "in_southeast",
                "kind": "predicate",
                "owner": "sales",
                "effective_from": "2026-01-01",
                "inputs": {"state": "categorical"},
                "logic": "{state} IN ('SP', 'RJ', 'MG', 'ES')",
                "applies_to": [
                    {"model": "customers", "bind": {"state": "state"}},
                    {"model": "sellers", "bind": {"state": "state"}},
                ],
            }
        ),
        BusinessRule.model_validate(
            {
                "name": "has_email",
                "kind": "predicate",
                "owner": "sales",
                "effective_from": "2026-01-01",
                "inputs": {"email": "categorical"},
                "logic": "{email} IS NOT NULL",
                "applies_to": [{"model": "customers", "bind": {"email": "email"}}],
            }
        ),
    ]
    return project.model_copy(update={"business_rules": [*project.business_rules, *rules]})


def test_an_ambiguous_or_rule_filter_cannot_bypass_the_personal_data_check(duckdb_connector):
    """A filter member that does not resolve on its own (a bare name on several models, a
    rule on several models) counts every dimension it may mean: one personal is enough."""
    project = _with_rules_and_personal_state()
    alerts = [
        # A bare name on customers and sellers: ambiguous, and `customers.state` is personal.
        _alert(name="by_state", filters=["{state} = 'SP'"]),
        # The same, with a grain suffix.
        _alert(name="by_state_month", filters=["{state__month} = 'SP'"]),
        # A rule on both models, one binding is personal.
        _alert(name="by_southeast", filters=["{rule.in_southeast}"]),
        # A rule on one model, bound to a personal dimension.
        _alert(name="by_has_email", filters=["{rule.has_email}"]),
    ]
    graph = compile_project(project.model_copy(update={"alerts": alerts}))
    issues = {i.location: i.message for i in alert_issues(graph)}
    assert set(issues) == {f"alerts.{a.name}" for a in alerts}
    assert all("personal or sensitive data" in m for m in issues.values())
    assert "`customers.state`" in issues["alerts.by_state"]
    assert "`sellers.state`" not in issues["alerts.by_state"]
    assert "`customers.state`" in issues["alerts.by_state_month"]
    assert "`customers.in_southeast`" in issues["alerts.by_southeast"]
    assert "`customers.has_email`" in issues["alerts.by_has_email"]
    # `cosmos check` refuses them before planning: nothing runs.
    values: dict = {}
    entries = check_alerts(graph, duckdb_connector, values=values)
    assert {(e["status"], e.get("reason")) for e in entries} == {("error", "model_error")}
    assert all("personal or sensitive" in e["detail"] for e in entries) and values == {}
    # Named on the model that is not personal, the same filters are fine.
    fine = [
        _alert(name="by_seller_state", filters=["{sellers.state} = 'SP'"]),
        _alert(name="by_region", filters=["{customers.region} = 'Midwest'"]),
    ]
    graph = compile_project(project.model_copy(update={"alerts": fine}))
    assert alert_issues(graph) == []


def test_a_rule_input_bound_to_a_personal_column_is_refused(duckdb_connector):
    """A rule input bound to a column or SQL expression, not a dimension, gets no
    `sensitivity`: the alert is refused when that binding reads the column of a dimension
    that has one, and accepted otherwise."""
    from cosmos_semantic.spec import BusinessRule, Dimension

    project = load_project(EXAMPLE)
    for model in project.semantic_models:
        if model.name == "customers":
            model.dimensions.append(
                Dimension.model_validate(
                    {
                        "name": "phone",
                        "type": "categorical",
                        "expr": "phone_number",
                        "sensitivity": "personal",
                    }
                )
            )

    def rule(name: str, target: str) -> BusinessRule:
        return BusinessRule.model_validate(
            {
                "name": name,
                "kind": "predicate",
                "owner": "sales",
                "effective_from": "2026-01-01",
                "inputs": {"value": "categorical"},
                "logic": "{value} IS NOT NULL",
                "applies_to": [{"model": "customers", "bind": {"value": target}}],
            }
        )

    rules = [
        # An expression over the personal `customers.email`.
        rule("corporate_email", "lower(email)"),
        # The bare column behind the personal `customers.phone`, not its dimension name.
        rule("has_phone", "phone_number"),
        # An expression over a column that is not personal.
        rule("upper_state", "upper(state)"),
    ]
    alerts = [
        _alert(name="by_rule", filters=["{rule.corporate_email}"]),
        _alert(name="by_model_rule", filters=["{customers.corporate_email}"]),
        _alert(name="by_bare_column", filters=["{rule.has_phone}"]),
        # The documented example: `order_net_value` binds `amount` and `discount` to columns.
        _alert(name="net_value", filters=["{orders.order_net_value} > 3000"]),
        _alert(name="state", filters=["{rule.upper_state}"]),
    ]
    project = project.model_copy(
        update={"business_rules": [*project.business_rules, *rules], "alerts": alerts}
    )
    graph = compile_project(project)
    issues = {i.location: i.message for i in alert_issues(graph)}
    assert set(issues) == {"alerts.by_rule", "alerts.by_model_rule", "alerts.by_bare_column"}
    assert all("personal or sensitive data" in m for m in issues.values())
    assert "`customers.corporate_email`" in issues["alerts.by_rule"]
    assert "`lower(email)`" in issues["alerts.by_rule"]
    assert "`customers.email`" in issues["alerts.by_model_rule"]
    assert "`customers.phone`" in issues["alerts.by_bare_column"]
    values: dict = {}
    refused = graph.project.model_copy(update={"alerts": alerts[:3]})
    entries = check_alerts(compile_project(refused), duckdb_connector, values=values)
    assert {(e["status"], e.get("reason")) for e in entries} == {("error", "model_error")}
    assert values == {}


def test_a_metric_that_reads_personal_data_is_refused(duckdb_connector):
    """The watched metric is checked too: a measure that aggregates a personal column, through
    any metric that uses it, or a metric whose own filter reads personal data, is refused."""
    from cosmos_semantic.spec import Measure, SimpleMetric

    project = load_project(EXAMPLE)
    for model in project.semantic_models:
        if model.name == "customers":
            model.measures.append(
                Measure.model_validate({"name": "emails", "agg": "count_distinct", "expr": "email"})
            )
    metrics = [
        SimpleMetric.model_validate({"name": "email_count", "type": "simple", "measure": "emails"}),
        SimpleMetric.model_validate(
            {
                "name": "revenue_of_one",
                "type": "simple",
                "measure": "revenue",
                "filter": "{customers.email} = 'ana@example.com'",
            }
        ),
    ]
    alerts = [
        _alert(name="on_measure", metric="emails", time_dimension="customers.created_at"),
        _alert(name="on_metric", metric="email_count", time_dimension="customers.created_at"),
        _alert(name="on_metric_filter", metric="revenue_of_one"),
    ]
    project = project.model_copy(update={"metrics": [*project.metrics, *metrics], "alerts": alerts})
    graph = compile_project(project)
    issues = {i.location: i.message for i in alert_issues(graph)}
    assert set(issues) == {f"alerts.{a.name}" for a in alerts}
    assert all("personal or sensitive data" in m for m in issues.values())
    assert all("`customers.email`" in m for m in issues.values())
    values: dict = {}
    entries = check_alerts(graph, duckdb_connector, values=values)
    assert {(e["status"], e.get("reason")) for e in entries} == {("error", "model_error")}
    assert values == {}
    # Measures on other columns of the same model, and the example's alerts, are fine.
    fine = [
        _alert(name="customers", metric="customer_count", time_dimension="customers.created_at"),
        _alert(name="records", metric="customer_records", time_dimension="customers.created_at"),
        _alert(name="net", metric="net_revenue", filters=[COMPLETED]),
        _alert(name="buyers", metric="buyers"),
    ]
    graph = compile_project(project.model_copy(update={"alerts": fine}))
    assert alert_issues(graph) == []
    assert alert_issues(compile_project(load_project(EXAMPLE))) == []


def _with_raw_filter_metrics(filters: dict[str, str]):
    """The example model with one simple metric per entry of ``filters`` on the customers'
    `customer_records` measure, filtered by the raw SQL given, and a derived metric over each
    (`<name>_derived`)."""
    from cosmos_semantic.spec import DerivedMetric, SimpleMetric

    project = load_project(EXAMPLE)
    metrics = []
    for name, sql in filters.items():
        metrics.append(
            SimpleMetric.model_validate(
                {"name": name, "type": "simple", "measure": "customer_records", "filter": sql}
            )
        )
        metrics.append(
            DerivedMetric.model_validate(
                {"name": f"{name}_derived", "type": "derived", "expr": "{" + name + "} * 2"}
            )
        )
    return project.model_copy(update={"metrics": [*project.metrics, *metrics]})


def _on_customers(name: str, metric: str) -> Alert:
    return _alert(name=name, metric=metric, time_dimension="customers.created_at")


def test_a_metric_filter_on_a_personal_column_by_name_is_refused(duckdb_connector):
    """A metric filter written with column names, not `{member}` references, is read as SQL:
    it is refused when it reads the column of a dimension with a `sensitivity` on the model of
    a measure the metric aggregates, directly or through a derived metric that uses it."""
    project = _with_raw_filter_metrics(
        {
            "of_one": "email = 'ana@example.com'",
            "with_tax_id": "tax_id IS NOT NULL AND {segment} = 'SMB'",
            "mixed_case": "UPPER(Health_Plan) LIKE 'GOLD%'",
        }
    )
    alerts = [
        _on_customers("raw_email", "of_one"),
        _on_customers("raw_tax_id", "with_tax_id"),
        _on_customers("raw_health_plan", "mixed_case"),
        _on_customers("nested_email", "of_one_derived"),
        _on_customers("nested_tax_id", "with_tax_id_derived"),
    ]
    graph = compile_project(project.model_copy(update={"alerts": alerts}))
    issues = {i.location: i.message for i in alert_issues(graph)}
    assert set(issues) == {f"alerts.{a.name}" for a in alerts}
    assert all("personal or sensitive data" in m for m in issues.values())
    assert "`customers.email`" in issues["alerts.raw_email"]
    assert "`customers.email`" in issues["alerts.nested_email"]
    assert "`customers.tax_id`" in issues["alerts.raw_tax_id"]
    assert "`customers.tax_id`" in issues["alerts.nested_tax_id"]
    assert "`customers.health_plan`" in issues["alerts.raw_health_plan"]
    values: dict = {}
    entries = check_alerts(graph, duckdb_connector, values=values)
    assert {(e["status"], e.get("reason")) for e in entries} == {("error", "model_error")}
    assert values == {}


def test_a_metric_filter_on_other_columns_by_name_is_accepted(duckdb_connector):
    """A raw filter on a column with no `sensitivity`, a string that only mentions a personal
    column, or a `{member}` reference named like one on another model, is fine."""
    project = _with_raw_filter_metrics(
        {"smb": "segment = 'SMB'", "says_email": "{region} <> 'email' AND state IS NOT NULL"}
    )
    alerts = [
        _on_customers("smb", "smb"),
        _on_customers("smb_derived", "smb_derived"),
        _on_customers("says_email", "says_email"),
    ]
    graph = compile_project(project.model_copy(update={"alerts": alerts}))
    assert alert_issues(graph) == []
    # The customers model's row filter needs a user, so `cosmos check` skips them; it does
    # not refuse them.
    entries = check_alerts(graph, duckdb_connector, as_of=_as_of(duckdb_connector))
    assert {(e["status"], e.get("reason")) for e in entries} == {
        ("skipped", "row_filters_need_user")
    }


def test_a_quoted_personal_column_in_a_metric_filter_is_refused_in_any_dialect():
    """A quoted identifier is read as the planner reads it: standard SQL double quotes always,
    and a MySQL backtick or a T-SQL bracket in the data source's dialect. Without a dialect
    (`cosmos validate`), such quoting fails closed; a non-personal quoted column is fine."""
    from cosmos_semantic.alerts import _shape_problem

    project = _with_raw_filter_metrics(
        {
            "double_quoted": "\"email\" = 'ana@example.com'",
            "backticks": "`tax_id` IS NOT NULL",
            "brackets": "[health_plan] = 'gold'",
            "quoted_fine": "\"segment\" = 'SMB'",
            "backticks_fine": "`segment` = 'SMB'",
            "brackets_fine": "[segment] = 'SMB'",
        }
    )
    graph = compile_project(project)
    expected = {
        "double_quoted": "`customers.email`",
        "backticks": "`customers.tax_id`",
        "brackets": "`customers.health_plan`",
    }
    for dialect in (None, "duckdb", "postgres", "mysql", "tsql"):
        for metric, label in expected.items():
            for name in (metric, f"{metric}_derived"):
                if dialect in ("duckdb", "postgres") and metric != "double_quoted":
                    continue  # those dialects do not quote that way; the planner refuses it
                problem = _shape_problem(graph, _on_customers(name, name), dialect)
                assert problem and label in problem, (dialect, name, problem)
    for dialect, metric in [
        (None, "quoted_fine"),
        ("postgres", "quoted_fine"),
        ("mysql", "backticks_fine"),
        ("tsql", "brackets_fine"),
    ]:
        assert _shape_problem(graph, _on_customers(metric, metric), dialect) is None


def test_validate_reads_an_alert_in_the_dialect_of_its_data_source():
    """With the data sources' dialects (`cosmos validate --connections`), an alert is read and
    planned in the dialect of the source its metric lives on, so a MySQL backtick or a T-SQL
    bracket on a column with no `sensitivity` is accepted, and one on a personal column is
    still refused. A source the mapping does not name keeps the fail-closed reading."""
    project = _with_raw_filter_metrics(
        {
            "backticks": "`tax_id` IS NOT NULL",
            "brackets": "[health_plan] = 'gold'",
            "backticks_fine": "`segment` = 'SMB'",
            "brackets_fine": "[segment] = 'SMB'",
        }
    )

    def issues(metric: str, dialects) -> list[str]:
        alert = _on_customers(metric, metric)
        graph = compile_project(project.model_copy(update={"alerts": [alert]}))
        return [i.message for i in alert_issues(graph, dialects)]

    # Without the dialect, a backtick does not parse, so the alert cannot be checked.
    assert issues("backticks_fine", None)
    assert issues("backticks_fine", {"elsewhere": "mysql"})  # not the metric's source
    for metric, dialect in [("backticks_fine", "mysql"), ("brackets_fine", "tsql")]:
        assert issues(metric, {None: dialect}) == [], metric
        assert issues(f"{metric}_derived", {None: dialect}) == [], metric
    for metric, dialect, label in [
        ("backticks", "mysql", "`customers.tax_id`"),
        ("brackets", "tsql", "`customers.health_plan`"),
    ]:
        for name in (metric, f"{metric}_derived"):
            [message] = issues(name, {None: dialect})
            assert label in message, (name, message)
    # A model that names its data source is read in that source's dialect.
    named = project.model_copy(
        update={
            "semantic_models": [
                m.model_copy(update={"data_source": "crm"}) if m.name == "customers" else m
                for m in project.semantic_models
            ]
        }
    )
    alert = _on_customers("fine", "backticks_fine")
    graph = compile_project(named.model_copy(update={"alerts": [alert]}))
    assert alert_issues(graph, {"crm": "mysql", None: "duckdb"}) == []
    assert alert_issues(graph, {None: "mysql"})


def test_validate_reads_an_alert_on_two_data_sources_as_standard_sql():
    """An alert whose metric aggregates measures on two data sources has no one dialect, so
    `cosmos validate --connections` reads it as standard SQL (fail closed), even when both
    sources are of the dialect its filter is written in."""
    from cosmos_semantic.alerts import _alert_dialect
    from cosmos_semantic.spec import DerivedMetric

    project = _with_raw_filter_metrics({"backticks_fine": "`segment` = 'SMB'"})
    mixed = DerivedMetric.model_validate(
        {"name": "mixed", "type": "derived", "expr": "{backticks_fine} + {order_count}"}
    )
    project = project.model_copy(
        update={
            "metrics": [*project.metrics, mixed],
            "semantic_models": [
                m.model_copy(update={"data_source": "crm"}) if m.name == "customers" else m
                for m in project.semantic_models
            ],
        }
    )
    alert = _on_customers("mixed", "mixed")
    graph = compile_project(project.model_copy(update={"alerts": [alert]}))
    dialects = {"crm": "mysql", None: "mysql"}
    assert _alert_dialect(graph, alert, dialects) is None
    assert alert_issues(graph, dialects)
    # One source only: the same filter is read in that source's dialect.
    alone = _on_customers("alone", "backticks_fine")
    graph = compile_project(project.model_copy(update={"alerts": [alone]}))
    assert _alert_dialect(graph, alone, dialects) == "mysql"
    assert alert_issues(graph, dialects) == []


def test_drafts_refuse_an_alert_on_personal_data():
    import yaml

    from cosmos_semantic.drafts import validate_text

    project = load_project(EXAMPLE).model_copy(update={"alerts": SENSITIVE_ALERTS[:1]})
    text = yaml.safe_dump(project.model_dump(mode="json", exclude_none=True), sort_keys=False)
    report = validate_text(text)
    assert not report["ok"]
    assert any(
        i["member"] == "alerts.by_email" and "personal or sensitive" in i["message"]
        for i in report["issues"]
    )


def test_the_example_alerts_are_valid():
    graph = compile_project(load_project(EXAMPLE))
    assert {a.name for a in graph.project.alerts} == {
        "daily_net_revenue_low",
        "weekly_orders_spike",
    }
    assert alert_issues(graph) == []


# -- periods and the condition -----------------------------------------------------------------


def test_periods_are_the_complete_ones_before_as_of():
    day = dt.date(2026, 3, 4)  # a Wednesday
    assert alert_periods(day, "day", 3) == [
        dt.date(2026, 3, 1),
        dt.date(2026, 3, 2),
        dt.date(2026, 3, 3),
    ]
    assert alert_periods(day, "week", 2) == [dt.date(2026, 2, 16), dt.date(2026, 2, 23)]
    assert alert_periods(dt.date(2026, 2, 10), "month", 3) == [
        dt.date(2025, 11, 1),
        dt.date(2025, 12, 1),
        dt.date(2026, 1, 1),
    ]
    request = alert_request(_alert(filters=[COMPLETED]), day)
    assert request.dimensions == ["orders.ordered_at__day"] and request.fill_periods
    assert request.as_of == day
    assert request.filters[0] == COMPLETED
    assert request.filters[1:] == [
        "{orders.ordered_at} >= DATE '2026-03-01'",
        "{orders.ordered_at} < DATE '2026-03-04'",
    ]


def test_the_condition_is_strict_and_needs_a_value():
    assert condition_met(999.99, "below", 1000)
    assert not condition_met(1000, "below", 1000)  # a tie does not meet it
    assert not condition_met(1000.0, "above", 1000)
    assert condition_met(decimal.Decimal("1000.01"), "above", 1000)
    assert condition_met(0, "below", 1)  # a count of zero is a value
    for empty in (None, float("nan"), "12", True):
        assert not condition_met(empty, "below", 1000)
        assert not condition_met(empty, "above", -1000)


def test_consecutive_periods_count_from_the_latest():
    assert consecutive_met([1, 2, 3], "below", 10) == 3
    assert consecutive_met([50, 2, 3], "below", 10) == 2
    assert consecutive_met([1, 2, 50], "below", 10) == 0
    # A missing or NULL period breaks the run; one equal to the threshold too.
    assert consecutive_met([1, None, 3], "below", 10) == 1
    assert consecutive_met([1, 2, 10], "below", 10) == 0
    assert consecutive_met([], "below", 10) == 0


# -- evaluation: the reference check -----------------------------------------------------------


def _daily_net_revenue(connector, start: dt.date, end: dt.date) -> dict[str, float]:
    """Hand-written SQL: net revenue of completed orders per day, in [start, end)."""
    sql = f"""
        SELECT CAST(ordered_at AS DATE) AS d, SUM(amount) - SUM(discount) AS v
        FROM public.orders
        WHERE status = 'completed'
          AND ordered_at >= TIMESTAMP '{start} 00:00:00'
          AND ordered_at < TIMESTAMP '{end} 00:00:00'
        GROUP BY CAST(ordered_at AS DATE)
    """
    return {str(r["d"]): float(r["v"]) for r in connector.execute(sql).to_pylist()}


def _weekly_orders(connector, start: dt.date, end: dt.date) -> dict[str, int]:
    """Hand-written SQL: orders per week (from Monday), in [start, end)."""
    sql = f"""
        SELECT CAST(DATE_TRUNC('week', ordered_at) AS DATE) AS w, COUNT(*) AS n
        FROM public.orders
        WHERE ordered_at >= TIMESTAMP '{start} 00:00:00'
          AND ordered_at < TIMESTAMP '{end} 00:00:00'
        GROUP BY 1
    """
    return {str(r["w"]): int(r["n"]) for r in connector.execute(sql).to_pylist()}


def _evaluate(graph, connector, as_of):
    values: dict = {}
    entries = check_alerts(graph, connector, as_of=as_of, values=values)
    return {e["name"]: e for e in entries}, values


def test_values_match_hand_written_sql_and_the_alert_fires_on_them(duckdb_connector):
    as_of = _as_of(duckdb_connector)
    periods = alert_periods(as_of, "day", 3)
    expected = _daily_net_revenue(duckdb_connector, periods[0], as_of)
    assert expected, "the demo data has completed orders in the last days"
    days = [p.isoformat() for p in periods]
    want = [expected.get(d) for d in days]
    present = [v for v in want if v is not None]
    top, bottom = max(present), min(present)
    graph = _graph(
        _alert(name="fires", filters=[COMPLETED], below=top + 0.01),
        # A tie at the threshold does not meet the condition: the lowest day equals it.
        _alert(name="tie", filters=[COMPLETED], below=bottom),
        _alert(name="above", filters=[COMPLETED], above=bottom - 0.01),
    )
    entries, values = _evaluate(graph, duckdb_connector, as_of)
    for name in ("fires", "tie", "above"):
        got = [v["value"] for v in values[name]]
        assert [v["period"] for v in values[name]] == days
        assert got == pytest.approx(want, rel=1e-9, abs=1e-6)
        assert entries[name]["periods"] == days
        assert entries[name]["as_of"] == as_of.isoformat()
    missing = sum(1 for v in want if v is None)
    assert entries["fires"]["status"] == ("ok" if missing else "firing")
    assert entries["tie"]["status"] == "ok"
    assert entries["tie"]["periods_met"] < 3
    assert entries["above"]["status"] == ("ok" if missing else "firing")
    # The evidence is the answer's: the same hashes an answer to this request carries.
    evidence = entries["fires"]["evidence"]
    assert set(evidence) == {"query_id", "model_hash", "sql_hash", "result_hash"}
    assert evidence["model_hash"] == EvidenceBuilder(graph).model_hash
    # The entry never holds a value of the metric.
    assert "values" not in entries["fires"]
    assert not {repr(v) for v in present} & {repr(v) for v in entries["fires"].values()}


def test_weekly_counts_match_hand_written_sql(duckdb_connector):
    as_of = _as_of(duckdb_connector)
    periods = alert_periods(as_of, "week", 2)
    end = periods[-1] + dt.timedelta(days=7)
    expected = _weekly_orders(duckdb_connector, periods[0], end)
    graph = _graph(_alert(name="weekly", metric="order_count", grain="week", above=0, **{"for": 2}))
    entries, values = _evaluate(graph, duckdb_connector, as_of)
    assert [v["period"] for v in values["weekly"]] == [p.isoformat() for p in periods]
    assert [v["value"] for v in values["weekly"]] == [
        float(expected.get(p.isoformat(), 0)) for p in periods
    ]
    assert entries["weekly"]["status"] == ("firing" if all(expected.values()) else "ok")


def test_periods_without_facts_count_zero_or_have_no_value(duckdb_connector):
    as_of = _as_of(duckdb_connector)
    nothing = "{orders.status} = 'no such status'"
    graph = _graph(
        # A count over no facts is 0: below 1 on every day, so it fires.
        _alert(name="no_orders", metric="order_count", filters=[nothing], below=1),
        # A sum over no facts is NULL: no value, so it never fires.
        _alert(name="no_revenue", filters=[nothing], below=1),
    )
    entries, values = _evaluate(graph, duckdb_connector, as_of)
    assert [v["value"] for v in values["no_orders"]] == [0.0, 0.0, 0.0]
    assert entries["no_orders"]["status"] == "firing"
    assert entries["no_orders"]["periods_without_value"] == 0
    assert [v["value"] for v in values["no_revenue"]] == [None, None, None]
    assert entries["no_revenue"]["status"] == "ok"
    assert entries["no_revenue"]["periods_without_value"] == 3


def test_an_alert_whose_row_filters_need_a_user_is_skipped(duckdb_connector):
    graph = _graph(_alert(name="by_region", filters=["{customers.region} = 'Midwest'"]))
    [entry] = check_alerts(graph, duckdb_connector)
    assert entry["status"] == "skipped" and entry["reason"] == "row_filters_need_user"
    assert "evidence" not in entry


def test_an_alert_on_another_source_is_skipped_and_none_without_a_connector(duckdb_connector):
    graph = _graph(_alert())
    [entry] = check_alerts(graph, duckdb_connector, source="local", default_source="other")
    assert entry["status"] == "skipped"
    assert check_alerts(graph, None) == []


def test_a_broken_alert_is_an_error_without_a_database_message(duckdb_connector):
    graph = _graph(_alert(metric="nope"), _alert(name="rolling", metric="revenue_rolling_7_days"))
    details: dict = {}
    entries = {e["name"]: e for e in check_alerts(graph, duckdb_connector, details=details)}
    assert entries["low_revenue"]["status"] == "error"
    assert entries["rolling"]["status"] == "error"
    assert entries["rolling"]["detail"] == "QueryError"
    assert "cumulative" in details["rolling"]


def test_a_firing_alert_fails_the_run_only_under_fail(duckdb_connector):
    graph = _graph(_alert(metric="order_count", filters=["{orders.status} = 'x'"], below=1))
    for mode, ok in (("warn", True), ("fail", False)):
        run = run_checks(
            graph, model_hash="h", alerts=True, alerts_mode=mode, alerts_connector=duckdb_connector
        )
        assert run["alerts_mode"] == mode and run["alerts"][0]["status"] == "firing"
        assert run_ok(run) is ok
    with pytest.raises(ValueError):
        run_checks(graph, model_hash="h", alerts=True, alerts_mode="maybe")
    # No data source, no alerts recorded.
    run = run_checks(graph, model_hash="h", alerts=True)
    assert "alerts" not in run and "alerts_mode" not in run


@pytest.mark.parametrize("source", SOURCES)
def test_same_values_on_every_database(source, request, duckdb_connector):
    connector = request.getfixturevalue(source)
    graph = _graph(
        _alert(name="daily", filters=[COMPLETED]),
        _alert(name="weekly", metric="order_count", grain="week", above=0, **{"for": 2}),
        _alert(name="monthly", metric="revenue", grain="month", above=0, **{"for": 2}),
    )
    as_of = _as_of(duckdb_connector)
    _, want = _evaluate(graph, duckdb_connector, as_of)
    _, got = _evaluate(graph, connector, as_of)
    for name in want:
        assert [v["period"] for v in got[name]] == [v["period"] for v in want[name]]
        assert [v["value"] for v in got[name]] == pytest.approx(
            [v["value"] for v in want[name]], rel=1e-9, abs=1e-6
        )


# -- the webhook -------------------------------------------------------------------------------


class _Hook:
    """A local HTTP server that records the requests it receives."""

    def __init__(self, status: int = 200, location: str | None = None) -> None:
        received: list[dict] = []
        self.received = received

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = self.rfile.read(int(self.headers["Content-Length"]))
                received.append(
                    {"path": self.path, "headers": dict(self.headers), "body": json.loads(body)}
                )
                self.send_response(status)
                if location:
                    self.send_header("Location", location)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/hooks/secret-token?key=abc"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


def test_webhook_urls_must_be_https_unless_local_http_is_allowed():
    assert webhook_problem("https://hooks.example.com/x") is None
    assert "https" in webhook_problem("http://hooks.example.com/x")
    assert "https" in webhook_problem("http://127.0.0.1:9/x")
    assert webhook_problem("http://127.0.0.1:9/x", allow_local_http=True) is None
    assert webhook_problem("http://localhost/x", allow_local_http=True) is None
    assert webhook_problem("http://[::1]/x", allow_local_http=True) is None
    assert webhook_problem("http://hooks.example.com/x", allow_local_http=True) is not None
    assert webhook_problem("file:///etc/passwd") is not None
    assert webhook_problem("https:///nohost") is not None


def test_redact_url_keeps_only_scheme_and_host():
    shown = redact_url("https://user:pw@hooks.example.com:8443/services/T0/B1/secret?token=s3")
    assert shown == "https://hooks.example.com:8443/…"
    for secret in ("user", "pw", "services", "secret", "token", "s3"):
        assert secret not in shown


def test_send_webhook_posts_json_and_never_follows_a_redirect():
    payload = {"event": "cosmos.alerts.firing", "alerts": [{"name": "a"}]}
    with _Hook() as hook:
        result = send_webhook(hook.url, payload, allow_local_http=True)
    assert result["status"] == "sent" and result["http_status"] == 200
    [got] = hook.received
    assert got["body"] == payload
    assert got["headers"]["Content-Type"].startswith("application/json")
    assert "secret-token" not in json.dumps(result)
    with _Hook(status=302, location="/elsewhere") as hook:
        result = send_webhook(hook.url, payload, allow_local_http=True)
    assert result["status"] == "failed" and "redirect" in result["detail"]
    assert [r["path"] for r in hook.received] == ["/hooks/secret-token?key=abc"]
    with _Hook(status=500) as hook:
        result = send_webhook(hook.url, payload, allow_local_http=True)
    assert result == result | {"status": "failed", "detail": "HTTP 500 (an error)"}
    # Without the opt-in, nothing is sent over http.
    with _Hook() as hook:
        result = send_webhook(hook.url, payload)
    assert result["status"] == "failed" and hook.received == []
    # A host that does not answer: a failure, with no URL in the detail.
    url = hook.url  # the server is closed now
    result = send_webhook(url, payload, allow_local_http=True, timeout=2)
    assert result["status"] == "failed" and "secret-token" not in json.dumps(result)


def test_the_payload_carries_values_and_evidence_of_firing_alerts_only(duckdb_connector):
    graph = _graph(
        _alert(
            name="fires",
            metric="order_count",
            filters=["{orders.status} = 'x'"],
            below=1,
            owner="ops",
            description="no orders",
        ),
        _alert(name="quiet", metric="order_count", filters=["{orders.status} = 'x'"], above=1),
    )
    values: dict = {}
    run = run_checks(
        graph, model_hash="h", alerts=True, alerts_connector=duckdb_connector, alert_values=values
    )
    payload = alert_payload(run, values, graph)
    assert payload["event"] == "cosmos.alerts.firing" and payload["run_id"] == run["run_id"]
    [fired] = payload["alerts"]
    assert fired["name"] == "fires" and fired["owner"] == "ops"
    assert fired["summary"] == "order_count below 1 for 3 days"
    assert fired["filters"] == ["{orders.status} = 'x'"]
    assert [p["value"] for p in fired["periods"]] == [0.0, 0.0, 0.0]
    assert fired["evidence"]["result_hash"] == run["alerts"][0]["evidence"]["result_hash"]


# -- cosmos check ------------------------------------------------------------------------------


@pytest.fixture
def project(tmp_path, monkeypatch):
    """The example model with an alert that fires (no orders with an unknown status), and a
    DuckDB file of demo data anchored today."""
    shutil.copytree(EXAMPLE, tmp_path / "semantic")
    (tmp_path / "semantic" / "alerts.yml").write_text(
        "version: 1\nalerts:\n"
        "  - name: no_orders\n    metric: order_count\n    time_dimension: orders.ordered_at\n"
        "    filters: [\"{orders.status} = 'no such status'\"]\n    below: 1\n    for: 2\n",
        encoding="utf-8",
    )
    tables = demo_data.generate(60, seed=7, anchor=dt.date.today())
    connector = connect(DataSourceConfig(type="duckdb", path=str(tmp_path / "data.duckdb")))
    demo_data.load(connector, tables)
    connector.close()
    (tmp_path / "connections.yml").write_text(
        "default: local\ndata_sources:\n  local:\n    type: duckdb\n    path: data.duckdb\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COSMOS_RUNS_LOG", raising=False)
    monkeypatch.delenv("COSMOS_ALERTS_WEBHOOK", raising=False)
    for name in _SMTP_ENV:
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def _check(*args: str):
    return runner.invoke(app, ["check", "-m", "semantic", "--log", "runs.jsonl", *args])


def _last_run(project: Path) -> dict:
    return json.loads((project / "runs.jsonl").read_text(encoding="utf-8").splitlines()[-1])


def test_cli_check_reports_a_firing_alert_and_only_warns_by_default(project):
    result = _check("--alerts", "warn")
    assert result.exit_code == 0, result.output
    assert "alerts           1/1 firing (alerts only warn)" in result.output
    assert "no_orders" in result.output and "order_count below 1 for 2 days" in result.output
    run = _last_run(project)
    assert run["alerts_mode"] == "warn"
    [entry] = run["alerts"]
    assert entry["status"] == "firing" and entry["evidence"]["result_hash"]
    # The runs log keeps no value; --alerts alone checks no freshness and runs no question.
    assert "values" not in entry
    assert "freshness" not in run
    assert {q["outcome"] for q in run["verified_questions"]} == {"skipped"}


def test_cli_check_fails_on_a_firing_alert_under_fail(project):
    result = _check("--alerts", "fail")
    assert result.exit_code == 1, result.output
    assert "(alerts only warn)" not in result.output
    result = _check("--alerts", "off", "--run-questions")
    assert "alerts" not in _last_run(project)


def test_cli_check_without_a_data_source_evaluates_no_alert(project):
    result = _check()
    assert result.exit_code == 0, result.output
    assert "alerts" not in _last_run(project)


def test_cli_check_json_has_the_values(project):
    result = _check("--alerts", "warn", "--json")
    assert result.exit_code == 0, result.output
    [entry] = json.loads(result.output)["alerts"]
    assert [v["value"] for v in entry["values"]] == [0.0, 0.0]


def test_cli_check_sends_the_webhook_and_never_prints_its_url(project, monkeypatch):
    with _Hook() as hook:
        monkeypatch.setenv("COSMOS_ALERTS_WEBHOOK", hook.url)
        result = _check("--alerts", "warn", "--alerts-webhook-allow-local-http")
    assert result.exit_code == 0, result.output
    [got] = hook.received
    assert got["body"]["alerts"][0]["name"] == "no_orders"
    assert [p["value"] for p in got["body"]["alerts"][0]["periods"]] == [0.0, 0.0]
    assert "alerts webhook   sent 1 to http://127.0.0.1:" in result.output
    log = (project / "runs.jsonl").read_text(encoding="utf-8")
    for text in (result.output, log):
        assert "secret-token" not in text and "key=abc" not in text
    assert _last_run(project)["alerts_webhook"]["status"] == "sent"


def test_cli_check_a_failed_webhook_is_a_warning_only(project):
    # http without the opt-in: refused before sending, a warning, the same exit code.
    result = _check("--alerts", "warn", "--alerts-webhook", "http://127.0.0.1:9/t/secret-token")
    assert result.exit_code == 0, result.output
    assert "must use https" in result.output and "secret-token" not in result.output
    delivery = _last_run(project)["alerts_webhook"]
    assert delivery["status"] == "failed" and "secret-token" not in json.dumps(delivery)


def test_cli_check_github_annotates_a_firing_alert(project):
    result = _check("--alerts", "warn", "--github")
    assert result.exit_code == 0
    [annotation] = [a for a in result.output.splitlines() if "title=alerts.no_orders" in a]
    assert annotation.startswith("::warning file=semantic/alerts.yml,line=3,")
    assert "order_count below 1 for 2 days" in annotation
    result = _check("--alerts", "fail", "--github")
    assert result.exit_code == 1
    assert any(
        a.startswith("::error ") and "title=alerts.no_orders" in a
        for a in result.output.splitlines()
    )


def test_cli_validate_reports_a_broken_alert(project):
    path = project / "semantic" / "alerts.yml"
    path.write_text(path.read_text().replace("order_count", "no_such_metric"), encoding="utf-8")
    result = runner.invoke(app, ["validate", "-m", "semantic"])
    assert result.exit_code == 1
    assert "alerts.no_orders" in result.output and "unknown metric" in result.output


def test_cli_validate_reads_alerts_in_the_dialect_of_connections(project, monkeypatch):
    """`cosmos validate --connections` reads only each source's `type`: an unset environment
    variable in the file is not an error, and a backtick filter on a MySQL source passes."""
    (project / "semantic" / "alerts.yml").write_text(
        "version: 1\nmetrics:\n"
        "  - name: smb_customers\n    type: simple\n    measure: customer_records\n"
        "    filter: \"`segment` = 'SMB'\"\n"
        "alerts:\n"
        "  - name: no_smb\n    metric: smb_customers\n    time_dimension: customers.created_at\n"
        "    below: 1\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("COSMOS_TEST_UNSET_URI", raising=False)
    (project / "mysql.yml").write_text(
        "data_sources:\n  shop:\n    type: mysql\n    uri: ${COSMOS_TEST_UNSET_URI}\n",
        encoding="utf-8",
    )
    result = runner.invoke(app, ["validate", "-m", "semantic"])
    assert result.exit_code == 1
    assert "alerts.no_smb" in result.output
    result = runner.invoke(app, ["validate", "-m", "semantic", "--connections", "mysql.yml"])
    assert result.exit_code == 0, result.output
    result = runner.invoke(app, ["validate", "-m", "semantic", "-c", "missing.yml"])
    assert result.exit_code != 0
    assert "missing.yml" in result.output
    # A malformed file: the error names the line, never its text (it can hold a password).
    (project / "broken.yml").write_text(
        'data_sources:\n  shop:\n    type: mysql\n    password: "SuperSecret123\n',
        encoding="utf-8",
    )
    result = runner.invoke(app, ["validate", "-m", "semantic", "-c", "broken.yml"])
    assert result.exit_code != 0
    assert "not valid YAML" in result.output
    assert "SuperSecret123" not in result.output


def test_cli_validate_connections_default_and_unknown_type(project):
    """`cosmos validate --connections` follows an explicit `default:` for a model without
    `data_source`, and refuses, as `cosmos check` does, a source with no known `type` or a
    `default:` that names no source, instead of reading the alerts as standard SQL."""
    (project / "semantic" / "alerts.yml").write_text(
        "version: 1\nmetrics:\n"
        "  - name: smb_customers\n    type: simple\n    measure: customer_records\n"
        "    filter: \"`segment` = 'SMB'\"\n"
        "alerts:\n"
        "  - name: no_smb\n    metric: smb_customers\n    time_dimension: customers.created_at\n"
        "    below: 1\n",
        encoding="utf-8",
    )

    def validate(text: str):
        (project / "conns.yml").write_text(text, encoding="utf-8")
        return runner.invoke(app, ["validate", "-m", "semantic", "-c", "conns.yml"])

    two = "data_sources:\n  local:\n    type: duckdb\n  shop:\n    type: mysql\n"
    assert validate(f"default: shop\n{two}").exit_code == 0
    result = validate(f"default: local\n{two}")
    assert result.exit_code == 1 and "alerts.no_smb" in result.output
    # Two sources and no `default:`: the default source is not known, so standard SQL.
    result = validate(two)
    assert result.exit_code == 1 and "alerts.no_smb" in result.output
    result = validate(f"default: shpo\n{two}")
    assert result.exit_code == 2
    assert "`default` names no data source" in result.output
    result = validate("data_sources:\n  shop:\n    type: mysqll\n    password: hunter2\n")
    assert result.exit_code == 2
    assert "`shop` has no known `type`" in result.output
    assert "mysqll" not in result.output and "hunter2" not in result.output
    result = validate("data_sources:\n  shop:\n    uri: mysql://x\n")
    assert result.exit_code == 2 and "`shop` has no known `type`" in result.output


# -- the email ---------------------------------------------------------------------------------

_SMTP_ENV = (
    "COSMOS_ALERTS_EMAIL",
    "COSMOS_SMTP_HOST",
    "COSMOS_SMTP_PORT",
    "COSMOS_SMTP_FROM",
    "COSMOS_SMTP_USER",
    "COSMOS_SMTP_PASSWORD",
    "COSMOS_SMTP_SECURITY",
)
PASSWORD = "s3cret-smtp-password"


class _FakeSMTP:
    """Stands for ``smtplib.SMTP`` (and ``SMTP_SSL``): records what it is asked, sends
    nothing."""

    sessions: list[_FakeSMTP] = []
    offers_starttls = True
    fail_with: BaseException | None = None
    refuse: dict = {}

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.timeout, self.context = host, port, timeout, context
        self.calls: list[str] = []
        self.messages: list = []
        self.login_args = None
        type(self).sessions.append(self)
        if type(self).fail_with is not None and "connect" in str(type(self).fail_with):
            raise type(self).fail_with

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.calls.append("quit")

    def ehlo(self):
        self.calls.append("ehlo")

    def starttls(self, context=None):
        if not type(self).offers_starttls:
            raise smtplib.SMTPNotSupportedError("STARTTLS extension not supported by server.")
        assert context is not None and context.check_hostname
        self.calls.append("starttls")

    def login(self, user, password):
        self.calls.append("login")
        self.login_args = (user, password)
        if isinstance(type(self).fail_with, smtplib.SMTPAuthenticationError):
            raise type(self).fail_with

    def send_message(self, message):
        if isinstance(type(self).fail_with, smtplib.SMTPRecipientsRefused):
            raise type(self).fail_with
        self.calls.append("send")
        self.messages.append(message)
        return dict(type(self).refuse)


@pytest.fixture
def fake_smtp(monkeypatch):
    class Plain(_FakeSMTP):
        sessions = []

    class Secure(_FakeSMTP):
        sessions = []

    monkeypatch.setattr(smtplib, "SMTP", Plain)
    monkeypatch.setattr(smtplib, "SMTP_SSL", Secure)
    return Plain, Secure


def _settings(**kw) -> EmailSettings:
    base = {
        "recipients": ("ops@example.com", "finance@example.com"),
        "host": "smtp.example.com",
        "port": None,
        "sender": "cosmos@example.com",
    }
    return EmailSettings(**(base | kw))


_PAYLOAD = {
    "event": "cosmos.alerts.firing",
    "run_id": "run_x",
    "at": "2026-12-12T21:00:03+00:00",
    "model_hash": "m",
    "data_source": "local",
    "alerts": [
        {
            "name": "low",
            "summary": "net_revenue below 5000 for 2 days",
            "description": "Too low",
            "owner": "controllership",
            "periods": [
                {"period": "2026-12-10", "value": 4210.5, "met": True},
                {"period": "2026-12-11", "value": None, "met": False},
            ],
            "evidence": {"result_hash": "abc123"},
        }
    ],
}


def test_email_settings_come_from_options_or_the_environment():
    env = {
        "COSMOS_ALERTS_EMAIL": "a@example.com, b@example.com",
        "COSMOS_SMTP_HOST": "smtp.example.com",
        "COSMOS_SMTP_PORT": "465",
        "COSMOS_SMTP_FROM": "cosmos@example.com",
        "COSMOS_SMTP_USER": "bot",
        "COSMOS_SMTP_PASSWORD": PASSWORD,
    }
    settings = email_settings(None, env=env)
    assert settings.recipients == ("a@example.com", "b@example.com")
    assert (settings.host, settings.port, settings.user) == ("smtp.example.com", 465, "bot")
    # Implicit TLS on 465, STARTTLS otherwise; the password from the environment only.
    assert settings.security == "tls" and settings.password == PASSWORD
    assert PASSWORD not in repr(settings) and "bot" not in settings.target
    assert settings.target == "smtp+tls://smtp.example.com:465 (2 recipients)"
    settings = email_settings("x@example.com", host="mail.local", port=2525, env=env)
    assert settings.recipients == ("x@example.com",) and settings.security == "starttls"
    assert email_settings(None, env={}) is None
    assert email_settings(" ", env={}) is None
    assert email_problem(email_settings(None, env=env | {"COSMOS_SMTP_PORT": "x"})) is not None


def test_email_recipients_and_sender_must_be_plain_addresses():
    assert email_problem(_settings()) is None
    for bad in (
        "not-an-address",
        "a@b",
        "Ops <ops@example.com>",
        "a@example.com\r\nBcc: x@y.z",
        "",
    ):
        problem = email_problem(_settings(recipients=("ops@example.com", bad)))
        assert problem == "1 of the alerts email recipients is not a valid address"
    assert "sender" in email_problem(_settings(sender=None))
    assert "sender" in email_problem(_settings(sender="nobody"))
    assert "SMTP host" in email_problem(_settings(host=None))
    assert "port" in email_problem(_settings(port=70000))
    assert "starttls" in email_problem(_settings(security="none"))
    assert "COSMOS_SMTP_PASSWORD" in email_problem(_settings(user="bot"))
    assert email_problem(_settings(user="bot", password=PASSWORD)) is None


def test_email_requires_tls_and_plaintext_only_to_localhost_with_the_opt_in():
    assert _settings().mode == "starttls"
    assert _settings(security="tls").mode == "tls"
    # Without the opt-in, even localhost gets STARTTLS.
    assert _settings(host="localhost").mode == "starttls"
    assert _settings(host="127.0.0.1", allow_local_plaintext=True).mode == "plain"
    assert _settings(host="::1", allow_local_plaintext=True).mode == "plain"
    problem = email_problem(_settings(allow_local_plaintext=True))
    assert "plaintext is accepted only to localhost" in problem


def test_send_email_uses_starttls_and_logs_in_with_the_password(fake_smtp):
    plain, secure = fake_smtp
    settings = _settings(user="bot", password=PASSWORD)
    result = send_email(settings, _PAYLOAD, project="shop")
    assert result == {
        "target": "smtp+starttls://smtp.example.com:587 (2 recipients)",
        "alerts": 1,
        "status": "sent",
    }
    [session] = plain.sessions
    assert not secure.sessions
    assert (session.host, session.port, session.timeout) == ("smtp.example.com", 587, 10.0)
    # The login and the message only after STARTTLS.
    assert session.calls == ["ehlo", "starttls", "ehlo", "login", "send", "quit"]
    assert session.login_args == ("bot", PASSWORD)
    [message] = session.messages
    assert message["Subject"] == "[cosmos] 1 alert firing in shop"
    assert message["To"] == "ops@example.com, finance@example.com"
    assert message["From"] == "cosmos@example.com"
    assert message.get_content_type() == "text/plain"
    body = message.get_content()
    assert "- low: net_revenue below 5000 for 2 days" in body
    assert "2026-12-10: 4,210.5" in body and "2026-12-11: -" in body
    assert '"event": "cosmos.alerts.firing"' in body
    assert PASSWORD not in body and PASSWORD not in json.dumps(result)


def test_email_values_read_as_on_the_terminal():
    """The email's per-period lines show the same number as the terminal, never rounded to six
    significant digits (the JSON below them keeps the exact value)."""
    from cosmos_semantic.alerts import alert_email, format_alert_value

    values = [1234567.0, 12345678901, 98765.4321, 1e16, 4210.5]
    payload = json.loads(json.dumps(_PAYLOAD))
    payload["alerts"][0]["periods"] = [
        {"period": f"2026-12-{10 + i:02d}", "value": v, "met": True} for i, v in enumerate(values)
    ]
    settings = email_settings(
        "ops@example.com", host="smtp.example.com", sender="cosmos@example.com", env={}
    )
    body = alert_email(settings, payload, project="shop").get_content()
    for i, v in enumerate(values):
        assert f"2026-12-{10 + i:02d}: {format_alert_value(v)}" in body
    assert "2026-12-10: 1,234,567" in body and "2026-12-12: 98,765.4321" in body
    assert "e+" not in body.split('"event"')[0]


def test_send_email_over_implicit_tls(fake_smtp):
    plain, secure = fake_smtp
    result = send_email(_settings(security="tls"), _PAYLOAD)
    assert result["status"] == "sent"
    [session] = secure.sessions
    assert not plain.sessions
    assert session.port == 465 and session.context.check_hostname
    assert session.calls == ["send", "quit"]
    assert session.messages[0]["Subject"] == "[cosmos] 1 alert firing"


def test_send_email_never_falls_back_to_plaintext(fake_smtp):
    plain, _ = fake_smtp
    plain.offers_starttls = False
    result = send_email(_settings(user="bot", password=PASSWORD), _PAYLOAD)
    assert result["status"] == "failed"
    assert result["detail"] == "could not send (SMTPNotSupportedError)"
    [session] = plain.sessions
    assert "login" not in session.calls and "send" not in session.calls


def test_send_email_plaintext_to_localhost_only_with_the_opt_in(fake_smtp):
    plain, _ = fake_smtp
    plain.offers_starttls = False
    result = send_email(
        _settings(host="127.0.0.1", port=1025, allow_local_plaintext=True), _PAYLOAD
    )
    assert result["status"] == "sent" and result["target"].startswith("smtp+plain://127.0.0.1:1025")
    assert plain.sessions[-1].calls == ["send", "quit"]
    # Refused before connecting: the opt-in does not reach another host.
    count = len(plain.sessions)
    result = send_email(_settings(allow_local_plaintext=True), _PAYLOAD)
    assert result["status"] == "failed" and "plaintext" in result["detail"]
    assert len(plain.sessions) == count


def test_send_email_failures_never_quote_the_server_or_a_secret(fake_smtp):
    plain, _ = fake_smtp
    settings = _settings(user="bot", password=PASSWORD)
    plain.fail_with = smtplib.SMTPAuthenticationError(
        535, f"bad password {PASSWORD} for bot".encode()
    )
    result = send_email(settings, _PAYLOAD)
    assert result["detail"] == "SMTP 535 (SMTPAuthenticationError)"
    plain.fail_with = smtplib.SMTPRecipientsRefused(
        {"ops@example.com": (550, b"no"), "finance@example.com": (550, b"no")}
    )
    result = send_email(settings, _PAYLOAD)
    assert result["detail"] == "every recipient was refused (2)"
    plain.fail_with = ConnectionRefusedError("connect to smtp.example.com refused")
    result = send_email(settings, _PAYLOAD)
    assert result["detail"] == "could not send (ConnectionRefusedError)"
    plain.fail_with = None
    plain.refuse = {"finance@example.com": (550, b"no")}
    result = send_email(settings, _PAYLOAD)
    assert result["status"] == "sent" and result["refused"] == 1
    text = json.dumps(result)
    assert PASSWORD not in text and 'example.com"' not in text and "@" not in text


def test_the_email_subject_cannot_inject_a_header():
    message = alert_email(_settings(), _PAYLOAD, project="shop\r\nBcc: x@evil.test")
    assert message["Subject"] == "[cosmos] 1 alert firing in shop Bcc: x@evil.test"
    assert message["Bcc"] is None


def _smtp_env(monkeypatch, **extra):
    monkeypatch.setenv("COSMOS_ALERTS_EMAIL", "ops@example.com")
    monkeypatch.setenv("COSMOS_SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("COSMOS_SMTP_FROM", "cosmos@example.com")
    monkeypatch.setenv("COSMOS_SMTP_USER", "bot-user")
    monkeypatch.setenv("COSMOS_SMTP_PASSWORD", PASSWORD)
    for name, value in extra.items():
        monkeypatch.setenv(name, value)


def test_cli_check_emails_a_firing_alert_and_never_prints_a_secret(project, monkeypatch, fake_smtp):
    plain, _ = fake_smtp
    _smtp_env(monkeypatch)
    result = _check("--alerts", "warn")
    assert result.exit_code == 0, result.output
    [session] = plain.sessions
    assert session.calls[:3] == ["ehlo", "starttls", "ehlo"]
    assert session.login_args == ("bot-user", PASSWORD)
    [message] = session.messages
    assert message["Subject"] == f"[cosmos] 1 alert firing in {project.name}"
    assert "no_orders: order_count below 1 for 2 days" in message.get_content()
    assert "alerts email     sent 1 to smtp+starttls://smtp.example.com:587 (1 recipient)" in (
        result.output
    )
    delivery = _last_run(project)["alerts_email"]
    assert delivery["status"] == "sent"
    log = (project / "runs.jsonl").read_text(encoding="utf-8")
    for text in (result.output, log):
        assert PASSWORD not in text and "bot-user" not in text and "ops@example.com" not in text


def test_cli_check_sends_no_email_when_nothing_fires(project, monkeypatch, fake_smtp):
    plain, _ = fake_smtp
    _smtp_env(monkeypatch)
    path = project / "semantic" / "alerts.yml"
    path.write_text(path.read_text().replace("below: 1", "above: 1"), encoding="utf-8")
    result = _check("--alerts", "warn")
    assert result.exit_code == 0, result.output
    assert not plain.sessions
    assert "alerts_email" not in _last_run(project)
    # --alerts off: nothing is evaluated, nothing is sent.
    path.write_text(path.read_text().replace("above: 1", "below: 1"), encoding="utf-8")
    result = _check("--alerts", "off", "--run-questions")
    assert not plain.sessions


def test_cli_check_a_failed_email_is_a_warning_only(project, monkeypatch, fake_smtp):
    plain, _ = fake_smtp
    # Plaintext to a remote host is refused before connecting.
    _smtp_env(monkeypatch)
    result = _check("--alerts", "warn", "--alerts-email-allow-local-plaintext")
    assert result.exit_code == 0, result.output
    assert "plaintext is accepted only to localhost" in result.output
    assert not plain.sessions
    delivery = _last_run(project)["alerts_email"]
    assert delivery["status"] == "failed"
    # A server that refuses the login: a warning; --alerts fail fails on the alert, not on it.
    plain.fail_with = smtplib.SMTPAuthenticationError(535, PASSWORD.encode())
    result = _check("--alerts", "warn", "--github")
    assert result.exit_code == 0, result.output
    assert "alerts email smtp+starttls://smtp.example.com:587 (1 recipient) failed: SMTP 535" in (
        result.output
    )
    assert PASSWORD not in result.output
    result = _check("--alerts", "fail")
    assert result.exit_code == 1


def test_cli_check_email_options_and_local_plaintext(project, monkeypatch, fake_smtp):
    plain, secure = fake_smtp
    plain.offers_starttls = False
    result = _check(
        "--alerts",
        "warn",
        "--alerts-email",
        "a@example.com,b@example.com",
        "--alerts-smtp-host",
        "localhost",
        "--alerts-smtp-port",
        "1025",
        "--alerts-smtp-from",
        "cosmos@example.com",
        "--alerts-email-allow-local-plaintext",
    )
    assert result.exit_code == 0, result.output
    [session] = plain.sessions
    assert (session.host, session.port) == ("localhost", 1025)
    assert session.calls == ["send", "quit"] and session.login_args is None
    assert "smtp+plain://localhost:1025 (2 recipients)" in result.output
    # There is no option for the password.
    result = _check("--alerts", "warn", "--alerts-smtp-password", PASSWORD)
    assert result.exit_code == 2
