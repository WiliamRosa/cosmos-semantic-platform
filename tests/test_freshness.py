"""Data freshness in every answer (DEC-64): a model's time dimension may declare
`freshness: {max_age: ...}`; the evidence of every answer that reads the model then carries
`data_through`, the latest local day with rows under the model's own row filters, and a
`stale_data` warning
when it is older than `max_age` at the answer's `as_of`. Without `freshness` nothing changes.
`data_through` is checked against hand-written SQL on every configured database."""

from __future__ import annotations

import datetime as dt

import pyarrow as pa
import pytest
from pydantic import ValidationError

from cosmos_semantic.compiler import compile_project
from cosmos_semantic.connectors import ConnectionsFile
from cosmos_semantic.engine import Engine
from cosmos_semantic.evidence import model_hash
from cosmos_semantic.expressions import remap_sql
from cosmos_semantic.loader import load_project
from cosmos_semantic.planner import Principal, QueryRequest
from cosmos_semantic.service import SemanticService, _iso_day
from cosmos_semantic.spec import Dimension, Freshness, SemanticModel
from tests.conftest import EXAMPLE

SOURCES = [
    "duckdb_connector",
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
NORTHEAST = Principal(user={"region": "Northeast"}, channel="api", subject="ana@example.com")
NOBODY = Principal(user={"region": "Atlantis"}, channel="api", subject="bob@example.com")
REVENUE = QueryRequest(metrics=["revenue"], dimensions=["orders.status"])
CUSTOMERS = QueryRequest(metrics=["customer_count"], dimensions=["customers.segment"])


def _graph(**declared: str):
    """The example model with `freshness: {max_age: ...}` on the given `model.dimension`s."""
    project = load_project(EXAMPLE)
    for model in project.semantic_models:
        for dim in model.dimensions:
            age = declared.get(f"{model.name}.{dim.name}")
            if age is not None:
                dim.freshness = Freshness(max_age=age)
    return compile_project(project)


@pytest.fixture(scope="module")
def fresh_graph():
    return _graph(**{"orders.ordered_at": "1 day", "customers.created_at": "2 weeks"})


class _Counting:
    """A connector that counts the statements it runs."""

    def __init__(self, connector) -> None:
        self.inner = connector
        self.statements: list[str] = []

    def execute(self, sql, **kwargs):
        self.statements.append(sql)
        return self.inner.execute(sql, **kwargs)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def _service(graph, connector, tmp_path=None) -> SemanticService:
    engine = Engine(graph, ConnectionsFile(data_sources={"src": connector.config}))
    engine._connectors["src"] = connector
    return SemanticService(engine, audit_path=tmp_path / "audit.jsonl" if tmp_path else None)


def _last_day(connector, column: str, table: str, where: str = "") -> str | None:
    day = f"TRUNC({column})" if connector.dialect == "oracle" else f"CAST({column} AS DATE)"
    sql = remap_sql(
        f"SELECT MAX({day}) FROM {table} {where}", connector.dialect, connector.config.schema_map
    )
    return _iso_day(next(iter(connector.execute(sql).to_pylist()[0].values())))


# -- opt-out: nothing changes ---------------------------------------------------------


def test_without_freshness_nothing_changes(graph, duckdb_connector):
    counting = _Counting(duckdb_connector)
    ev = _service(graph, counting).query(REVENUE, NORTHEAST)["evidence"]
    assert len(counting.statements) == 1  # no extra query
    assert "freshness" not in ev and "warnings" not in ev
    assert not any("stale_data" in c for c in ev["caveats"])
    # The optional field is left out of the dump, so the model hash of existing models holds.
    dump = graph.project.model_dump(mode="json")
    assert all("freshness" not in d for m in dump["semantic_models"] for d in m["dimensions"])


def test_freshness_changes_neither_the_sql_nor_the_numbers(graph, fresh_graph, duckdb_connector):
    plain = _service(graph, duckdb_connector).query(REVENUE, NORTHEAST)
    fresh = _service(fresh_graph, duckdb_connector).query(REVENUE, NORTHEAST)
    assert fresh["evidence"]["sql"] == plain["evidence"]["sql"]
    # Rows come in no set order; the result hash is order-independent.
    assert fresh["evidence"]["result"]["hash"] == plain["evidence"]["result"]["hash"]
    # Declaring freshness is a model change, so it changes the model hash.
    assert model_hash(fresh_graph) != model_hash(graph)


def test_one_freshness_query_per_model_read(fresh_graph, duckdb_connector):
    counting = _Counting(duckdb_connector)
    service = _service(fresh_graph, counting)
    service.query(REVENUE, NORTHEAST)
    assert len(counting.statements) == 2
    counting.statements.clear()
    joined = QueryRequest(metrics=["revenue"], dimensions=["customers.segment"])
    ev = service.query(joined, NORTHEAST)["evidence"]
    assert len(counting.statements) == 3
    assert [f["model"] for f in ev["freshness"]] == ["customers", "orders"]


# -- data_through and stale_data ------------------------------------------------------


@pytest.mark.parametrize("source", SOURCES)
def test_data_through_matches_hand_written_sql(source, fresh_graph, request, tmp_path):
    connector = request.getfixturevalue(source)
    ev = _service(fresh_graph, connector, tmp_path).query(REVENUE, NORTHEAST)["evidence"]
    [entry] = ev["freshness"]
    assert entry["model"] == "orders" and entry["time_dimension"] == "orders.ordered_at"
    assert entry["max_age"] == "1 day"
    assert entry["data_through"] == _last_day(connector, "ordered_at", "public.orders")
    assert (
        entry["age_days"]
        == (dt.date.fromisoformat(ev["as_of"]) - dt.date.fromisoformat(entry["data_through"])).days
    )
    assert entry["sql"]["hash"] and "MAX" in entry["sql"]["text"].upper()


@pytest.mark.parametrize("source", SOURCES)
def test_data_through_respects_row_filters(source, fresh_graph, request, tmp_path):
    """A restricted caller sees the latest day of their own rows, never of other regions'."""
    connector = request.getfixturevalue(source)
    service = _service(fresh_graph, connector, tmp_path)
    ev = service.query(CUSTOMERS, NORTHEAST)["evidence"]
    [entry] = ev["freshness"]
    assert entry["model"] == "customers"
    own = _last_day(connector, "created_at", "public.customers", "WHERE region = 'Northeast'")
    assert entry["data_through"] == own
    every = _last_day(connector, "created_at", "public.customers")
    assert every >= own
    # A caller who sees no row gets no date, and no stale warning.
    ev = service.query(CUSTOMERS, NOBODY)["evidence"]
    [entry] = ev["freshness"]
    assert entry["data_through"] is None and entry["age_days"] is None and entry["stale"] is None
    assert "warnings" not in ev


def test_stale_data_warning_past_max_age(fresh_graph, duckdb_connector):
    service = _service(fresh_graph, duckdb_connector)
    through = dt.date.fromisoformat(
        service.query(REVENUE, NORTHEAST)["evidence"]["freshness"][0]["data_through"]
    )

    on_time = REVENUE.model_copy(update={"as_of": through + dt.timedelta(days=1)})
    ev = service.query(on_time, NORTHEAST)["evidence"]
    assert ev["freshness"][0]["stale"] is False and ev["freshness"][0]["age_days"] == 1
    assert "warnings" not in ev
    assert not any(c.startswith("stale_data") for c in ev["caveats"])

    late = REVENUE.model_copy(update={"as_of": through + dt.timedelta(days=2)})
    result = service.query(late, NORTHEAST)
    ev = result["evidence"]
    assert ev["freshness"][0]["stale"] is True and ev["freshness"][0]["age_days"] == 2
    assert ev["warnings"] == [
        {
            "code": "stale_data",
            "model": "orders",
            "data_through": through.isoformat(),
            "age_days": 2,
            "max_age": "1 day",
        }
    ]
    assert any(c.startswith("stale_data: `orders`") for c in ev["caveats"])
    assert result["rows"]  # the numbers are still returned


def test_request_filters_do_not_narrow_data_through(fresh_graph, duckdb_connector):
    """A question about a past period is not stale because it filters out recent days."""
    service = _service(fresh_graph, duckdb_connector)
    latest = service.query(REVENUE, NORTHEAST)["evidence"]["freshness"][0]["data_through"]
    cut = dt.date.fromisoformat(latest) - dt.timedelta(days=60)
    past = REVENUE.model_copy(update={"filters": [f"{{orders.ordered_at}} < DATE '{cut}'"]})
    result = service.query(past, NORTHEAST)
    assert result["rows"]
    assert result["evidence"]["freshness"][0]["data_through"] == latest


# -- the spec -------------------------------------------------------------------------


@pytest.mark.parametrize(("text", "days"), [("1 day", 1), ("3 Days", 3), ("2 weeks", 14)])
def test_max_age_in_days_or_weeks(text, days):
    assert Freshness(max_age=text).max_age_days() == days


@pytest.mark.parametrize("text", ["12 hours", "1 month", "0 days", "soon"])
def test_other_max_ages_are_refused(text):
    with pytest.raises(ValidationError, match="days or weeks"):
        Freshness(max_age=text)


def test_freshness_belongs_on_one_non_sensitive_time_dimension():
    with pytest.raises(ValidationError, match="time dimensions only"):
        Dimension(name="status", type="categorical", freshness={"max_age": "1 day"})
    with pytest.raises(ValidationError, match="personal"):
        Dimension(
            name="born_at", type="time", sensitivity="personal", freshness={"max_age": "1 day"}
        )
    with pytest.raises(ValidationError, match="one time dimension"):
        SemanticModel(
            name="orders",
            table="orders",
            dimensions=[
                {"name": "a", "type": "time", "freshness": {"max_age": "1 day"}},
                {"name": "b", "type": "time", "freshness": {"max_age": "1 day"}},
            ],
        )
    dim = Dimension(name="ordered_at", type="time", freshness={"max_age": "1 day"})
    assert dim.model_dump(mode="json")["freshness"] == {"max_age": "1 day"}


class _BadDay(_Counting):
    """Returns a latest day that is not a date for the freshness query."""

    def execute(self, sql, **kwargs):
        if "max_day" in sql:
            return pa.table({"min_day": ["?"], "max_day": ["not a date"], "distinct_days": [1]})
        return super().execute(sql, **kwargs)


def test_an_unreadable_latest_day_does_not_fail_the_answer(fresh_graph, duckdb_connector):
    result = _service(fresh_graph, _BadDay(duckdb_connector)).query(REVENUE, NORTHEAST)
    assert result["rows"]
    [entry] = result["evidence"]["freshness"]
    assert entry["data_through"] is None and entry["stale"] is None and entry["error"]
    assert "warnings" not in result["evidence"]
    assert any("could not be checked" in c for c in result["evidence"]["caveats"])


def test_row_filters_reached_only_through_joins_do_not_apply(fresh_graph, duckdb_connector):
    """As documented: the `customers` row filter restricts the joined orders of the answer,
    not the latest order day, which `dimension_values` already shows the same caller."""
    service = _service(fresh_graph, duckdb_connector)
    joined = QueryRequest(metrics=["revenue"], dimensions=["customers.segment"])
    ev = service.query(joined, NORTHEAST)["evidence"]
    orders = next(f for f in ev["freshness"] if f["model"] == "orders")
    shown = service.dimension_values("orders.ordered_at", NORTHEAST)["max"]
    every = _last_day(duckdb_connector, "ordered_at", "public.orders")
    assert orders["data_through"] == shown == every


# -- as_of: a past answer is judged on the data it could read -------------------------


@pytest.mark.parametrize("source", SOURCES)
def test_a_past_as_of_reads_no_later_day(source, fresh_graph, request, tmp_path):
    connector = request.getfixturevalue(source)
    service = _service(fresh_graph, connector, tmp_path)
    latest = dt.date.fromisoformat(
        service.query(REVENUE, NORTHEAST)["evidence"]["freshness"][0]["data_through"]
    )
    as_of = latest - dt.timedelta(days=45)
    end = as_of + dt.timedelta(days=1)
    want = _last_day(connector, "ordered_at", "public.orders", f"WHERE ordered_at < DATE '{end}'")
    ev = service.query(REVENUE.model_copy(update={"as_of": as_of}), NORTHEAST)["evidence"]
    [entry] = ev["freshness"]
    assert entry["data_through"] == want
    assert dt.date.fromisoformat(want) <= as_of and entry["age_days"] >= 0
    assert entry["stale"] is (entry["age_days"] > 1)
    assert end.isoformat() in entry["sql"]["text"]


def test_a_past_as_of_flags_staleness_at_that_date(fresh_graph, duckdb_connector):
    service = _service(fresh_graph, duckdb_connector)
    rows = duckdb_connector.execute(
        "SELECT DISTINCT CAST(ordered_at AS DATE) AS d FROM public.orders"
    ).to_pylist()
    days = sorted(r["d"] for r in rows)
    fresh_day = days[len(days) // 2]
    ev = service.query(REVENUE.model_copy(update={"as_of": fresh_day}), NORTHEAST)["evidence"]
    assert ev["freshness"][0]["data_through"] == fresh_day.isoformat()
    assert ev["freshness"][0]["age_days"] == 0
    assert ev["freshness"][0]["stale"] is False and "warnings" not in ev
    # Before the first day there is no data yet: nothing to judge, no warning.
    early = days[0] - dt.timedelta(days=1)
    ev = service.query(REVENUE.model_copy(update={"as_of": early}), NORTHEAST)["evidence"]
    assert ev["freshness"][0]["data_through"] is None and "warnings" not in ev
    # A day followed by a gap of at least 3 days gives a stale answer two days later.
    gaps = [a for a, b in zip(days, days[1:], strict=False) if (b - a).days >= 3]
    if gaps:
        late = gaps[0] + dt.timedelta(days=2)
        ev = service.query(REVENUE.model_copy(update={"as_of": late}), NORTHEAST)["evidence"]
        assert ev["freshness"][0]["data_through"] == gaps[0].isoformat()
        assert ev["freshness"][0]["age_days"] == 2 and ev["freshness"][0]["stale"] is True
        assert ev["warnings"][0]["code"] == "stale_data"


def test_time_range_sql_is_unchanged_without_as_of(fresh_graph):
    """`dimension_values` passes no `as_of`: its time range SQL is as before DEC-64."""
    from cosmos_semantic.planner import Planner

    planner = Planner(fresh_graph, "duckdb")
    plain = planner.plan_time_range("orders.ordered_at", NORTHEAST).sql
    assert "WHERE" not in plain
    bounded = planner.plan_time_range("orders.ordered_at", NORTHEAST, as_of=dt.date(2024, 1, 15))
    assert "2024-01-16" in bounded.sql and bounded.as_of == dt.date(2024, 1, 15)
    assert bounded.rules_as_of == dt.date(2024, 1, 15)


def test_negative_ages_are_never_reported():
    from cosmos_semantic.evidence import freshness_entry

    item = {
        "model": "orders",
        "time_dimension": "orders.ordered_at",
        "max_age": "1 day",
        "max_age_days": 1,
        "data_through": "2024-01-20",
    }
    entry = freshness_entry(item, dt.date(2024, 1, 15))
    assert entry["age_days"] is None and entry["stale"] is None and entry["error"]


def test_explain_change_lists_each_stale_warning_once(fresh_graph, duckdb_connector):
    from cosmos_semantic.service import ChangeRequest, Period

    service = _service(fresh_graph, duckdb_connector)
    latest = dt.date.fromisoformat(
        service.query(REVENUE, NORTHEAST)["evidence"]["freshness"][0]["data_through"]
    )
    change = ChangeRequest(
        metric="revenue",
        before=Period(start=latest - dt.timedelta(days=60), end=latest - dt.timedelta(days=31)),
        after=Period(start=latest - dt.timedelta(days=30), end=latest),
        dimensions=["orders.status"],
        as_of=latest + dt.timedelta(days=5),
    )
    ev = service.explain_change(change, NORTHEAST)["evidence"]
    assert all(q["warnings"] for q in ev["queries"].values())
    assert ev["warnings"] == [
        {
            "code": "stale_data",
            "model": "orders",
            "data_through": latest.isoformat(),
            "age_days": 5,
            "max_age": "1 day",
        }
    ]
