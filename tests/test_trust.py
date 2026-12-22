"""Trust badges in the console catalog (DEC-105): verified, reconciled, fresh, owned, changed.

Missing data is always `unknown`, never `yes`."""

from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from cosmos_semantic.api import create_app
from cosmos_semantic.auth import Authenticator, AuthSettings, DevKey
from cosmos_semantic.checks import append_run, run_checks
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.connectors import ConnectionsFile, DataSourceConfig
from cosmos_semantic.engine import Engine
from cosmos_semantic.evidence import EvidenceBuilder
from cosmos_semantic.impact import DependencyGraph
from cosmos_semantic.loader import load_project
from cosmos_semantic.reconcile import ZooCase
from cosmos_semantic.service import SemanticService
from cosmos_semantic.spec import Freshness, HealthSettings, SimpleMetric
from cosmos_semantic.trust import BADGES, RECENT_DAYS, TrustBadges
from tests.conftest import EXAMPLE

ANALYST = {"X-API-Key": "analyst"}

FAILING = ZooCase(
    id="R1",
    title="Finance revenue report",
    request={"metrics": ["completed_revenue"], "dimensions": ["orders.status"]},
    sql="SELECT status, SUM(amount) FROM public.orders GROUP BY status",
)
MATCHING = ZooCase(
    id="R2",
    title="Order count dashboard",
    request={"metrics": ["order_count"], "dimensions": ["orders.status"]},
    sql="SELECT status, COUNT(*) FROM public.orders GROUP BY status",
)


def _project(*, freshness=False, max_age=None):
    project = load_project(EXAMPLE)
    # A metric that reads a versioned rule (active_customer: 2026-01-01, then 2026-07-01).
    project.metrics.append(
        SimpleMetric(
            name="active_customers",
            type="simple",
            measure="customer_count",
            filter="{rule.active_customer}",
        )
    )
    if freshness:
        for model in project.semantic_models:
            for dim in model.dimensions:
                if f"{model.name}.{dim.name}" == "orders.ordered_at":
                    dim.freshness = Freshness(max_age="1 day")
    if max_age:
        project.health = HealthSettings(max_age=max_age)
    return project


def _badges(graph, *, today=dt.date(2026, 12, 7), runs=(), declared=None, **kw):
    from cosmos_semantic.health import _latest_cases

    runs = list(runs)
    trust = TrustBadges(
        graph,
        DependencyGraph(graph),
        model_hash=EvidenceBuilder(graph).model_hash,
        declared_cases=declared,
        runs=runs,
        latest_cases=_latest_cases(runs),
        today=today,
        **kw,
    )
    return {m: {b["badge"]: b for b in badges} for m, badges in trust.all().items()}


@pytest.fixture(scope="module")
def graph():
    return compile_project(_project())


def test_every_metric_and_measure_gets_the_five_badges(graph):
    badges = _badges(graph)
    assert set(badges) == {f"metric:{m}" for m in graph.metrics} | {
        f"measure:{m}" for m in graph.measure_owner
    }
    assert all(list(b) == list(BADGES) for b in badges.values())


def test_without_cases_runs_or_freshness_nothing_passes(graph):
    """No data is unknown, never yes: only ownership is a model fact."""
    for member, badges in _badges(graph).items():
        assert badges["verified"]["status"] == "unknown", member
        assert badges["verified"]["reasons"] == [{"code": "no_cases_declared"}]
        assert badges["reconciled"]["status"] == "unknown"
        assert badges["reconciled"]["reasons"] == [{"code": "never_reconciled"}]
        assert badges["fresh"]["status"] == "unknown"
        assert badges["fresh"]["reasons"][0]["code"] == "freshness_not_declared"
        assert badges["changed"]["status"] in ("unknown", "yes")


def test_owned_comes_from_the_model_and_measures_inherit_it(graph):
    badges = _badges(graph)
    assert badges["metric:completed_revenue"]["owned"] == {
        "badge": "owned",
        "status": "yes",
        "reasons": [{"code": "owner", "owner": "sales-leadership"}],
    }
    owner = graph.measure_owner["revenue"]
    revenue = badges["measure:revenue"]["owned"]
    assert revenue["status"] == "yes"
    assert revenue["reasons"][0]["model"] == owner
    # The added metric declares no owner.
    assert badges["metric:active_customers"]["owned"] == {
        "badge": "owned",
        "status": "no",
        "reasons": [{"code": "no_owner"}],
    }


def test_an_owner_that_is_not_a_declared_team_needs_attention():
    project = _project()
    next(m for m in project.metrics if m.name == "completed_revenue").owner = "nobody"
    badges = _badges(compile_project(project))
    owned = badges["metric:completed_revenue"]["owned"]
    assert owned["status"] == "warn"
    assert owned["reasons"][1] == {"code": "owner_not_a_team", "owner": "nobody"}


def test_changed_recently_comes_from_rule_versions(graph):
    # The current version of active_customer took effect on 2026-07-01.
    recent = _badges(graph, today=dt.date(2026, 7, 15))["metric:active_customers"]["changed"]
    assert recent == {
        "badge": "changed",
        "status": "yes",
        "reasons": [
            {"code": "rule_version", "rule": "active_customer", "effective_from": "2026-07-01"}
        ],
    }
    upcoming = _badges(graph, today=dt.date(2026, 6, 20))["metric:active_customers"]["changed"]
    assert upcoming["status"] == "yes"
    assert upcoming["reasons"] == [
        {"code": "rule_version_upcoming", "rule": "active_customer", "effective_from": "2026-07-01"}
    ]
    later = dt.date(2026, 7, 1) + dt.timedelta(days=RECENT_DAYS)
    old = _badges(graph, today=later)["metric:active_customers"]["changed"]
    assert old == {
        "badge": "changed",
        "status": "unknown",
        "reasons": [{"code": "no_recent_rule_version", "rules": 1, "days": RECENT_DAYS}],
    }
    # A metric that reads no rule is never "unchanged": its own edits are not tracked.
    assert _badges(graph)["metric:completed_revenue"]["changed"]["status"] == "unknown"


# -- fresh: from the freshness `cosmos check` records (DEC-116) -------------------------


def _last_order_day(connector, as_of: dt.date | None = None) -> dt.date:
    """The latest day with orders up to ``as_of``, by hand-written SQL (orders has no row
    filter)."""
    sql = "SELECT MAX(CAST(ordered_at AS DATE)) AS d FROM public.orders"
    if as_of is not None:
        sql += f" WHERE CAST(ordered_at AS DATE) <= DATE '{as_of.isoformat()}'"
    return connector.execute(sql).to_pylist()[0]["d"]


def _freshness_run(graph, model_hash, *, as_of, entries):
    return {
        "event": "check",
        "at": f"{as_of.isoformat()}T12:00:00+00:00",
        "model_hash": model_hash,
        "rule_tests": {"total": 0, "passed": 0, "failed": 0, "failures": []},
        "reconciliations": [],
        "freshness": entries,
    }


def _entry(status, *, as_of, through=None, model="orders"):
    entry = {
        "model": model,
        "time_dimension": f"{model}.ordered_at",
        "max_age": "1 day",
        "max_age_days": 1,
        "status": status,
        "as_of": as_of.isoformat(),
    }
    if through is not None:
        entry["data_through"] = through.isoformat()
        entry["age_days"] = (as_of - through).days
    return entry


def test_without_a_freshness_record_fresh_is_unknown():
    badges = _badges(compile_project(_project(freshness=True)))
    fresh = badges["metric:completed_revenue"]["fresh"]
    assert fresh == {
        "badge": "fresh",
        "status": "unknown",
        "reasons": [{"code": "freshness_not_checked", "model": "orders", "max_age": "1 day"}],
    }
    customers = badges["measure:customer_count"]["fresh"]
    assert customers["reasons"] == [{"code": "freshness_not_declared", "models": ["customers"]}]


def test_check_records_freshness_as_the_evidence_measures_it(duckdb_connector):
    """The recorded day matches hand-written SQL; only dates and a status are kept."""
    graph = compile_project(_project(freshness=True))
    last = _last_order_day(duckdb_connector)
    run = run_checks(graph, model_hash="h", connector=duckdb_connector, freshness=True, as_of=last)
    assert run["freshness"] == [
        {
            "model": "orders",
            "time_dimension": "orders.ordered_at",
            "max_age": "1 day",
            "max_age_days": 1,
            "as_of": last.isoformat(),
            "data_through": last.isoformat(),
            "age_days": 0,
            "status": "ok",
        }
    ]
    later = last + dt.timedelta(days=3)
    [stale] = run_checks(
        graph, model_hash="h", connector=duckdb_connector, freshness=True, as_of=later
    )["freshness"]
    assert (stale["status"], stale["age_days"]) == ("stale", 3)
    # No day after as_of counts, as in an answer's evidence.
    earlier = last - dt.timedelta(days=10)
    [past] = run_checks(
        graph, model_hash="h", connector=duckdb_connector, freshness=True, as_of=earlier
    )["freshness"]
    assert past["data_through"] <= earlier.isoformat()
    # Without a data source nothing about freshness is recorded: the run is as before.
    assert "freshness" not in run_checks(graph, model_hash="h", freshness=True)
    # Without the option, or with no model declaring freshness, the run is as before.
    assert "freshness" not in run_checks(graph, model_hash="h", connector=duckdb_connector)
    plain = compile_project(_project())
    assert "freshness" not in run_checks(
        plain, model_hash="h", connector=duckdb_connector, freshness=True
    )


def test_a_model_whose_row_filters_need_a_user_is_skipped(duckdb_connector):
    """`customers` filters by `$user.region`: its freshness differs per user, so the check,
    which runs with no user context, records no day for it."""
    project = _project(freshness=True)
    for model in project.semantic_models:
        for dim in model.dimensions:
            if f"{model.name}.{dim.name}" == "customers.created_at":
                dim.freshness = Freshness(max_age="2 weeks")
    graph = compile_project(project)
    entries = {
        e["model"]: e
        for e in run_checks(graph, model_hash="h", connector=duckdb_connector, freshness=True)[
            "freshness"
        ]
    }
    assert entries["customers"]["status"] == "skipped"
    assert entries["customers"]["reason"] == "row_filters_need_user"
    assert entries["customers"]["detail"] == "a row filter needs a user attribute"
    assert "data_through" not in entries["customers"]
    assert entries["orders"]["status"] in ("ok", "stale")
    # The badge says why it stays unknown.
    run = _freshness_run(
        graph,
        EvidenceBuilder(graph).model_hash,
        as_of=dt.date(2026, 12, 7),
        entries=[entries["customers"]],
    )
    fresh = _badges(graph, runs=[run])["measure:customer_count"]["fresh"]
    assert fresh == {
        "badge": "fresh",
        "status": "unknown",
        "reasons": [{"code": "freshness_needs_user", "model": "customers", "max_age": "2 weeks"}],
    }


def test_a_model_is_measured_only_on_the_source_answers_read_it_from(duckdb_connector):
    """A model without `data_source` is read from the default connection: a check on another
    source (`--source`) must not record that source's day for it."""
    graph = compile_project(_project(freshness=True))

    def entry(**kw):
        [e] = run_checks(graph, model_hash="h", connector=duckdb_connector, freshness=True, **kw)[
            "freshness"
        ]
        return e

    assert entry(source="local", default_source="local")["status"] in ("ok", "stale")
    other = entry(source="staging", default_source="local")
    assert other["status"] == "skipped" and "data_through" not in other
    # A model that names its source is measured only on that source.
    project = _project(freshness=True)
    next(m for m in project.semantic_models if m.name == "orders").data_source = "staging"
    named = compile_project(project)
    [on_staging] = run_checks(
        named,
        model_hash="h",
        connector=duckdb_connector,
        freshness=True,
        source="staging",
        default_source="local",
    )["freshness"]
    assert on_staging["status"] in ("ok", "stale")
    [elsewhere] = run_checks(
        named,
        model_hash="h",
        connector=duckdb_connector,
        freshness=True,
        source="local",
        default_source="local",
    )["freshness"]
    assert elsewhere["status"] == "skipped"
    assert elsewhere["detail"] == "on data source `staging`, not `local`"


def test_an_error_keeps_the_error_type_only():
    class Failing:
        dialect = "duckdb"

        class config:  # noqa: N801
            schema_map = None

        def execute(self, sql, **kwargs):
            from cosmos_semantic.errors import ConnectorError

            raise ConnectorError("boom near 'secret literal'")

    graph = compile_project(_project(freshness=True))
    details: dict[str, str] = {}
    [entry] = run_checks(
        graph, model_hash="h", connector=Failing(), freshness=True, freshness_details=details
    )["freshness"]
    assert entry["status"] == "error" and entry["detail"] == "ConnectorError"
    assert "secret literal" in details["orders"]


def test_fresh_badge_reads_the_latest_record():
    graph = compile_project(_project(freshness=True))
    current = EvidenceBuilder(graph).model_hash
    today = dt.date(2026, 12, 7)

    def fresh(*runs, model_hash=current):
        runs = [_freshness_run(graph, model_hash, as_of=a, entries=e) for a, e in runs]
        return _badges(graph, today=today, runs=runs)["metric:completed_revenue"]["fresh"]

    # Fresh at the check and still within max_age today: yes.
    checked = today - dt.timedelta(days=1)
    yes = fresh((checked, [_entry("ok", as_of=checked, through=checked)]))
    assert yes == {
        "badge": "fresh",
        "status": "yes",
        "reasons": [
            {
                "code": "fresh_through",
                "model": "orders",
                "max_age": "1 day",
                "checked_on": checked.isoformat(),
                "data_through": checked.isoformat(),
                "age_days": 1,
            }
        ],
    }
    # Stale at the check: no.
    stale = fresh((today, [_entry("stale", as_of=today, through=today - dt.timedelta(days=4))]))
    assert stale["status"] == "no"
    assert stale["reasons"][0]["code"] == "stale_at_check"
    assert stale["reasons"][0]["age_days"] == 4
    # Fresh at the check, but aged past max_age since: unknown, not yes.
    aged = fresh((checked, [_entry("ok", as_of=checked, through=checked - dt.timedelta(days=1))]))
    assert aged["status"] == "unknown"
    assert aged["reasons"][0]["code"] == "freshness_aged_since_check"
    # A record older than max_age says nothing, whatever it said.
    old_day = today - dt.timedelta(days=2)
    old = fresh((old_day, [_entry("stale", as_of=old_day, through=old_day)]))
    assert old["status"] == "unknown"
    assert old["reasons"] == [
        {
            "code": "freshness_record_old",
            "model": "orders",
            "max_age": "1 day",
            "checked_on": old_day.isoformat(),
        }
    ]
    # The check could not measure it: needs attention.
    failed = fresh((today, [_entry("error", as_of=today) | {"detail": "ConnectorError"}]))
    assert failed["status"] == "warn"
    assert failed["reasons"][0]["code"] == "freshness_check_failed"
    # A later run that measured nothing (no data source) leaves the measured record in place.
    kept = fresh(
        (checked, [_entry("ok", as_of=checked, through=checked)]),
        (today, [{"model": "orders", "status": "skipped", "detail": "no data source"}]),
    )
    assert kept["status"] == "yes"
    # Measured under another version of the model: needs attention.
    changed = fresh((checked, [_entry("ok", as_of=checked, through=checked)]), model_hash="old")
    assert changed["status"] == "warn"
    assert changed["reasons"][0]["code"] == "fresh_through_model_changed"


def test_the_worst_declared_model_decides_and_undeclared_ones_are_listed():
    project = _project(freshness=True)
    for model in project.semantic_models:
        for dim in model.dimensions:
            if f"{model.name}.{dim.name}" == "customers.created_at":
                dim.freshness = Freshness(max_age="1 day")
    graph = compile_project(project)
    today = dt.date(2026, 12, 7)
    run = _freshness_run(
        graph,
        EvidenceBuilder(graph).model_hash,
        as_of=today,
        entries=[
            _entry("ok", as_of=today, through=today),
            _entry("stale", as_of=today, through=today - dt.timedelta(days=5), model="customers"),
        ],
    )
    badges = _badges(graph, today=today, runs=[run])
    # customers was stale at the check, orders fresh.
    assert badges["measure:customer_count"]["fresh"]["status"] == "no"
    assert badges["metric:completed_revenue"]["fresh"]["status"] == "yes"
    # Reading orders and payments, which declares no freshness: yes, naming payments.
    gap = badges["metric:collection_gap"]["fresh"]
    assert gap["status"] == "yes"
    assert gap["reasons"][0]["undeclared"] == ["payments"]
    # A record of one model that is missing for the other: the unknown one wins over yes.
    only_orders = _freshness_run(
        graph,
        EvidenceBuilder(graph).model_hash,
        as_of=today,
        entries=[_entry("ok", as_of=today, through=today)],
    )
    mixed = _badges(graph, today=today, runs=[only_orders])
    assert mixed["measure:customer_count"]["fresh"]["status"] == "unknown"


def test_verified_and_reconciled_from_check_runs(graph, duckdb_connector):
    run = run_checks(
        graph,
        model_hash=EvidenceBuilder(graph).model_hash,
        connector=duckdb_connector,
        source="local",
        cases=[FAILING, MATCHING],
    )
    badges = _badges(graph, runs=[run])
    revenue = badges["metric:completed_revenue"]
    assert revenue["verified"] == {
        "badge": "verified",
        "status": "yes",
        "reasons": [{"code": "covered_by_cases", "cases": ["R1"]}],
    }
    assert revenue["reconciled"]["status"] == "no"
    assert revenue["reconciled"]["reasons"] == [
        {
            "code": "reconciliation_failed",
            "case": "R1",
            "title": "Finance revenue report",
            "outcome": "fail",
            "at": run["at"],
        }
    ]
    count = badges["measure:order_count"]
    assert count["verified"]["status"] == "yes"
    assert count["reconciled"] == {
        "badge": "reconciled",
        "status": "yes",
        "reasons": [{"code": "reconciled", "count": 1, "at": run["at"]}],
    }
    # Cases exist but none covers it: a definite no, not unknown and not yes.
    assert badges["metric:discount_rate"]["verified"] == {
        "badge": "verified",
        "status": "no",
        "reasons": [{"code": "no_case_covers", "cases": 2}],
    }
    assert badges["metric:discount_rate"]["reconciled"]["status"] == "unknown"


def test_a_match_under_another_model_or_too_old_needs_attention(duckdb_connector):
    graph = compile_project(_project(max_age="7 days"))
    run = run_checks(
        graph,
        model_hash="an-older-model",
        connector=duckdb_connector,
        source="local",
        cases=[MATCHING],
    )
    reconciled = _badges(graph, runs=[run])["measure:order_count"]["reconciled"]
    assert reconciled["status"] == "warn"
    assert reconciled["reasons"][1:] == [{"code": "model_changed_since", "cases": ["R2"]}]

    run["model_hash"] = EvidenceBuilder(graph).model_hash
    run["at"] = "2026-01-01T00:00:00+00:00"
    stale = _badges(graph, runs=[run])["measure:order_count"]["reconciled"]
    assert stale["status"] == "warn"
    assert stale["reasons"][1:] == [{"code": "reconciliation_stale", "max_age": "7 days"}]


def test_skipped_cases_are_not_a_match(graph):
    run = run_checks(graph, model_hash="x", cases=[MATCHING])  # no connector: skipped
    reconciled = _badges(graph, runs=[run])["measure:order_count"]["reconciled"]
    assert reconciled == {
        "badge": "reconciled",
        "status": "unknown",
        "reasons": [
            {
                "code": "case_skipped",
                "case": "R2",
                "title": "Order count dashboard",
                "at": run["at"],
            }
        ],
    }


def test_a_skipped_covering_case_beside_a_match_needs_attention(graph, duckdb_connector):
    """Yes only when the latest result of every covering case matched."""
    other = MATCHING.model_copy(update={"id": "R3", "title": "Second order count"})
    passed = run_checks(
        graph,
        model_hash=EvidenceBuilder(graph).model_hash,
        connector=duckdb_connector,
        source="local",
        cases=[MATCHING],
    )
    skipped = run_checks(graph, model_hash=EvidenceBuilder(graph).model_hash, cases=[other])
    skipped["partial"] = True  # R3 ran later on its own, without a data source
    reconciled = _badges(graph, runs=[passed, skipped])["measure:order_count"]["reconciled"]
    assert reconciled["status"] == "warn"
    assert reconciled["reasons"] == [
        {"code": "reconciled", "count": 1, "at": passed["at"]},
        {"code": "case_skipped", "case": "R3", "title": "Second order count", "at": skipped["at"]},
    ]


def test_a_declared_covering_case_that_never_ran_needs_attention(graph, duckdb_connector):
    run = run_checks(
        graph,
        model_hash=EvidenceBuilder(graph).model_hash,
        connector=duckdb_connector,
        source="local",
        cases=[MATCHING],
    )
    declared = [("R2", ["order_count"]), ("R4", ["order_count"])]
    badges = _badges(graph, runs=[run], declared=declared)["measure:order_count"]
    assert badges["verified"]["reasons"] == [{"code": "covered_by_cases", "cases": ["R2", "R4"]}]
    assert badges["reconciled"]["status"] == "warn"
    assert badges["reconciled"]["reasons"][1:] == [{"code": "case_not_run", "case": "R4"}]
    # Declared but no case ever ran: unknown, naming the case, never yes.
    revenue = _badges(graph, runs=[run], declared=[("R5", ["revenue"])])["measure:revenue"]
    assert revenue["reconciled"] == {
        "badge": "reconciled",
        "status": "unknown",
        "reasons": [{"code": "case_not_run", "case": "R5"}],
    }


def test_a_readable_cases_file_is_the_only_source_of_coverage(graph, duckdb_connector):
    run = run_checks(
        graph,
        model_hash=EvidenceBuilder(graph).model_hash,
        connector=duckdb_connector,
        source="local",
        cases=[MATCHING],
    )
    # R2 appears only in an old run; the declared file no longer lists it.
    verified = _badges(graph, runs=[run], declared=[("R9", ["revenue"])])["measure:order_count"]
    assert verified["verified"] == {
        "badge": "verified",
        "status": "no",
        "reasons": [{"code": "no_case_covers", "cases": 1}],
    }
    # Without a cases file, the recorded runs count.
    assert _badges(graph, runs=[run])["measure:order_count"]["verified"]["status"] == "yes"


def test_declared_cases_count_as_coverage(graph):
    badges = _badges(graph, declared=[("R9", ["revenue"])])
    assert badges["measure:revenue"]["verified"]["reasons"] == [
        {"code": "covered_by_cases", "cases": ["R9"]}
    ]
    assert badges["measure:revenue"]["reconciled"]["status"] == "unknown"
    unreadable = _badges(graph, cases_unreadable=True)["measure:revenue"]["verified"]
    assert unreadable == {
        "badge": "verified",
        "status": "unknown",
        "reasons": [{"code": "cases_unreadable"}],
    }


# -- through the console API ------------------------------------------------------------


@pytest.fixture
def client(graph, duckdb_connector, tmp_path, monkeypatch):
    runs = tmp_path / "runs.jsonl"
    cases = tmp_path / "cases.yml"
    cases.write_text(
        "cases:\n"
        "  - id: D1\n"
        "    title: Declared revenue case\n"
        "    request: {metrics: [revenue], dimensions: [orders.status]}\n"
        "    sql: SELECT status, SUM(amount) FROM public.orders GROUP BY status\n"
        "  - id: R2\n"
        "    title: Order count dashboard\n"
        "    request: {metrics: [order_count], dimensions: [orders.status]}\n"
        "    sql: SELECT status, COUNT(*) FROM public.orders GROUP BY status\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("COSMOS_RUNS_LOG", str(runs))
    monkeypatch.setenv("COSMOS_CHECK_CASES", str(cases))
    engine = Engine(graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")}))
    engine._connectors["local"] = duckdb_connector
    service = SemanticService(engine, audit_path=tmp_path / "audit.jsonl")
    settings = AuthSettings(dev_keys={"analyst": DevKey(subject="analyst@example.com")})
    append_run(
        runs,
        run_checks(
            graph,
            model_hash=EvidenceBuilder(graph).model_hash,
            connector=duckdb_connector,
            source="local",
            cases=[MATCHING],
        ),
    )
    return TestClient(create_app(service, Authenticator(settings, graph.project.user_context)))


def test_catalog_and_member_carry_the_badges(client):
    response = client.get("/v1/console/catalog", headers=ANALYST)
    assert response.status_code == 200
    items = {i["id"]: i for i in response.json()["items"]}
    trust = {b["badge"]: b for b in items["measure:order_count"]["trust"]}
    assert trust["verified"]["status"] == "yes"
    assert trust["reconciled"]["status"] == "yes"
    # The declared case (COSMOS_CHECK_CASES) covers revenue though it never ran.
    revenue = {b["badge"]: b for b in items["measure:revenue"]["trust"]}
    assert revenue["verified"]["reasons"] == [{"code": "covered_by_cases", "cases": ["D1"]}]
    assert revenue["reconciled"] == {
        "badge": "reconciled",
        "status": "unknown",
        "reasons": [{"code": "case_not_run", "case": "D1"}],
    }
    # Rules and concepts carry no badges.
    assert all("trust" not in i for i in items.values() if i["kind"] in ("rule", "concept"))

    member = client.get("/v1/console/members/metric:completed_revenue", headers=ANALYST).json()
    assert [b["badge"] for b in member["trust"]] == list(BADGES)
    assert client.get("/v1/console/catalog").status_code == 401


def test_catalog_fresh_badge_reads_the_runs_log(duckdb_connector, tmp_path, monkeypatch):
    """The catalog runs no data query: the badge comes from the check run in the log."""
    graph = compile_project(_project(freshness=True))
    runs = tmp_path / "runs.jsonl"
    monkeypatch.setenv("COSMOS_RUNS_LOG", str(runs))
    monkeypatch.delenv("COSMOS_CHECK_CASES", raising=False)
    engine = Engine(graph, ConnectionsFile(data_sources={"local": DataSourceConfig(type="duckdb")}))
    engine._connectors["local"] = duckdb_connector
    service = SemanticService(engine, audit_path=tmp_path / "audit.jsonl")
    settings = AuthSettings(dev_keys={"analyst": DevKey(subject="analyst@example.com")})
    client = TestClient(create_app(service, Authenticator(settings, graph.project.user_context)))

    def fresh():
        items = client.get("/v1/console/catalog", headers=ANALYST).json()["items"]
        row = next(i for i in items if i["id"] == "metric:completed_revenue")
        return next(b for b in row["trust"] if b["badge"] == "fresh")

    assert fresh()["reasons"][0]["code"] == "freshness_not_checked"
    run = run_checks(
        graph,
        model_hash=EvidenceBuilder(graph).model_hash,
        connector=duckdb_connector,
        source="local",
        default_source="local",
        freshness=True,
    )
    append_run(runs, run)
    as_of = dt.date.fromisoformat(run["freshness"][0]["as_of"])
    badge = fresh()
    # The demo data ends about today, so the check finds it within its 1 day max_age.
    assert badge["status"] == "yes", badge
    assert (
        badge["reasons"][0]["data_through"] == _last_order_day(duckdb_connector, as_of).isoformat()
    )
