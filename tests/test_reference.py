"""Roadmap gates: the engine returns the same result as hand-written SQL."""

from __future__ import annotations

import pytest

from cosmos_semantic.compiler import compile_project
from cosmos_semantic.errors import ModelError
from cosmos_semantic.evidence import EvidenceBuilder, sql_hash
from cosmos_semantic.loader import load_project
from cosmos_semantic.planner import Planner, Principal, QueryRequest
from cosmos_semantic.reference import ReferenceCase, load_cases, run_case
from cosmos_semantic.spec import Project

from .conftest import CASES, EXAMPLE

ALL = load_cases(CASES)
ADVANCED = load_cases(CASES.with_name("queries_advanced.yml"))
SQL_CASES = [c for c in ALL + ADVANCED if c.question is None]


def _check(case, graph, connector):
    result = run_case(case, graph, connector)
    if result.status == "skip":
        pytest.skip(result.detail)
    assert result.status == "pass", f"{case.id}: {result.detail}"


@pytest.mark.parametrize("case", SQL_CASES, ids=lambda c: c.id)
def test_reference_duckdb(case, graph, duckdb_connector):
    _check(case, graph, duckdb_connector)


@pytest.mark.postgres
@pytest.mark.parametrize("case", SQL_CASES, ids=lambda c: c.id)
def test_reference_postgres(case, graph, postgres_connector):
    _check(case, graph, postgres_connector)


@pytest.mark.sqlserver
@pytest.mark.parametrize("case", SQL_CASES, ids=lambda c: c.id)
def test_reference_sqlserver(case, graph, sqlserver_connector):
    _check(case, graph, sqlserver_connector)


@pytest.mark.databricks
@pytest.mark.parametrize("case", SQL_CASES, ids=lambda c: c.id)
def test_reference_databricks(case, graph, databricks_connector):
    _check(case, graph, databricks_connector)


@pytest.mark.snowflake
@pytest.mark.parametrize("case", SQL_CASES, ids=lambda c: c.id)
def test_reference_snowflake(case, graph, snowflake_connector):
    _check(case, graph, snowflake_connector)


@pytest.mark.mysql
@pytest.mark.parametrize("case", SQL_CASES, ids=lambda c: c.id)
def test_reference_mysql(case, graph, mysql_connector):
    _check(case, graph, mysql_connector)


@pytest.mark.mariadb
@pytest.mark.parametrize("case", SQL_CASES, ids=lambda c: c.id)
def test_reference_mariadb(case, graph, mariadb_connector):
    _check(case, graph, mariadb_connector)


@pytest.mark.oracle
@pytest.mark.parametrize("case", SQL_CASES, ids=lambda c: c.id)
def test_reference_oracle(case, graph, oracle_connector):
    _check(case, graph, oracle_connector)


@pytest.mark.bigquery
@pytest.mark.parametrize("case", SQL_CASES, ids=lambda c: c.id)
def test_reference_bigquery(case, graph, bigquery_connector):
    _check(case, graph, bigquery_connector)


@pytest.mark.trino
@pytest.mark.parametrize("case", SQL_CASES, ids=lambda c: c.id)
def test_reference_trino(case, graph, trino_connector):
    _check(case, graph, trino_connector)


def test_year_to_date_distinct_count_is_refused(duckdb_connector):
    """A year-to-date over a `count_distinct` measure cannot be in a valid model (validation
    refuses it, so it is not in the example and has no case in the YAML files); a model loaded
    despite the error still gets no number from the planner (DEC-21)."""
    data = load_project(EXAMPLE).model_dump(mode="json")
    data["metrics"].append(
        {
            "name": "buyers_year_to_date",
            "type": "cumulative",
            "measure": "buyers",
            "grain_to_date": "year",
        }
    )
    with pytest.raises(ModelError, match="year-to-date over a `count_distinct` measure"):
        compile_project(Project.model_validate(data))
    loaded = compile_project(Project.model_validate(data), strict=False)
    case = ReferenceCase(
        id="DEC21-COUNT-DISTINCT",
        category="tempo",
        phase=3,
        title="Distinct buyers year to date is refused (a buyer would count once per day)",
        request=QueryRequest(
            metrics=["buyers_year_to_date"], dimensions=["orders.ordered_at__month"]
        ),
        expect_error="QueryError",
    )
    result = run_case(case, loaded, duckdb_connector)
    assert result.status == "pass", result.detail
    assert "cannot be accumulated" in result.detail


def test_there_are_twenty_cases():
    assert len(ALL) == 20
    assert len({c.id for c in ALL}) == 20


def test_offset_cases_cross_a_year_change_and_an_empty_month(graph, duckdb_connector):
    """A35, A36 and A67 prove what they claim on any day the suite runs (the data follows the
    clock): A35 has a January that reads the December before (DEC-18). A36's filter leaves a
    month out, and the month after it still reads that month's whole revenue (DEC-54); A67
    leaves the same month out with a filter the planner cannot split, so the month after it
    gets NULL."""
    by_id = {c.id: c for c in ADVANCED}
    month = "orders__ordered_at__month"

    def rows(case_id, filters=None):
        request = by_id[case_id].request
        if filters is not None:
            request = request.model_copy(update={"filters": filters})
        compiled = Planner(graph, "duckdb").plan(request)
        return duckdb_connector.execute(compiled.sql).to_pylist()

    def index(value):
        return value.year * 12 + value.month

    a35 = {index(r[month]): r for r in rows("A35")}
    januaries = [k for k in a35 if k % 12 == 1 and k - 1 in a35]
    assert januaries
    for k in januaries:
        assert a35[k]["revenue_prev_month"] == pytest.approx(a35[k - 1]["revenue"])

    def completed(case_id, filters=None):
        return {
            index(r[month]): r
            for r in rows(case_id, filters)
            if r["orders__status"] == "completed" and r[month] is not None
        }

    def gaps(found):
        months = sorted(found)
        return [k for k, before in zip(months[1:], months, strict=False) if k - before > 1]

    unfiltered = completed("A36", [])
    a36, a67 = completed("A36"), completed("A67")
    assert set(a36) == set(a67), "both filters keep the same months"
    assert gaps(a36), "the filter must leave a month without orders"
    for k in gaps(a36):
        assert k - 1 in unfiltered and k - 1 not in a36
        assert a36[k]["revenue_prev_month"] == pytest.approx(unfiltered[k]["revenue_prev_month"])
        assert a36[k]["revenue_mom_growth"] is not None
        assert a67[k]["revenue_prev_month"] is None
        assert a67[k]["revenue_mom_growth"] is None


# -- Offsets in weeks and years (DEC-46) ---------------------------------------------------
# Not in the example (each export test counts its metrics), so these cases run here against
# the example plus two metrics, on every database available. The hand-written SQL pairs
# periods by a number (year * 12 + month, the year, or days since 2000-01-01), never by date
# arithmetic, so the check is independent of the engine's interval SQL.
WEEKS_YEARS_METRICS = [
    {
        "name": "revenue_prev_year",
        "type": "derived",
        "expr": "{revenue}",
        "inputs": [{"metric": "revenue", "offset": "1 year"}],
    },
    {
        "name": "order_count_2_weeks_earlier",
        "type": "derived",
        "expr": "{order_count}",
        "inputs": [{"metric": "order_count", "offset": "2 weeks"}],
    },
]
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
]
DIALECTS = ("duckdb", "postgres", "tsql", "mysql", "oracle", "databricks", "snowflake", "bigquery")


def _two_weeks(sql: str) -> str:
    """A37's hand-written SQL (orders of the day 7 days before), 14 days back instead."""
    assert sql.count("cur.k - 7") == 1 and sql.count("order_count_7_days_earlier") == 1
    return sql.replace("cur.k - 7", "cur.k - 14").replace(
        "order_count_7_days_earlier", "order_count_2_weeks_earlier"
    )


A37 = next(c for c in ADVANCED if c.id == "A37")
WEEKS_YEARS_CASES = [
    ReferenceCase(
        id="DEC46-1-YEAR-BY-MONTH",
        category="tempo",
        phase=3,
        title="Revenue and revenue of the same month one year before, by month",
        request=QueryRequest(
            metrics=["revenue", "revenue_prev_year"], dimensions=["orders.ordered_at__month"]
        ),
        sql="""
WITH monthly AS (
  SELECT DATE_TRUNC('month', ordered_at) AS mon,
         EXTRACT(YEAR FROM ordered_at) * 12 + EXTRACT(MONTH FROM ordered_at) AS k,
         SUM(amount) AS revenue
  FROM public.orders
  GROUP BY DATE_TRUNC('month', ordered_at),
           EXTRACT(YEAR FROM ordered_at) * 12 + EXTRACT(MONTH FROM ordered_at)
)
SELECT cur.mon AS orders__ordered_at__month, cur.revenue AS revenue,
       prev.revenue AS revenue_prev_year
FROM monthly cur
LEFT JOIN monthly prev ON prev.k = cur.k - 12
""",
        sql_by_dialect={
            "tsql": """
WITH monthly AS (
  SELECT DATETRUNC(month, ordered_at) AS mon,
         YEAR(ordered_at) * 12 + MONTH(ordered_at) AS k,
         SUM(amount) AS revenue
  FROM public.orders
  GROUP BY DATETRUNC(month, ordered_at), YEAR(ordered_at) * 12 + MONTH(ordered_at)
)
SELECT cur.mon AS orders__ordered_at__month, cur.revenue AS revenue,
       prev.revenue AS revenue_prev_year
FROM monthly cur
LEFT JOIN monthly prev ON prev.k = cur.k - 12
"""
        },
    ),
    ReferenceCase(
        id="DEC46-1-YEAR-BY-YEAR",
        category="tempo",
        phase=3,
        title="Revenue of the year before, by status and year",
        request=QueryRequest(
            metrics=["revenue_prev_year"], dimensions=["orders.status", "orders.ordered_at__year"]
        ),
        sql="""
WITH yearly AS (
  SELECT status, DATE_TRUNC('year', ordered_at) AS yr, EXTRACT(YEAR FROM ordered_at) AS k,
         SUM(amount) AS revenue
  FROM public.orders
  GROUP BY status, DATE_TRUNC('year', ordered_at), EXTRACT(YEAR FROM ordered_at)
)
SELECT cur.status AS orders__status, cur.yr AS orders__ordered_at__year,
       prev.revenue AS revenue_prev_year
FROM yearly cur
LEFT JOIN yearly prev
  ON (prev.status = cur.status OR (prev.status IS NULL AND cur.status IS NULL))
  AND prev.k = cur.k - 1
""",
        sql_by_dialect={
            "tsql": """
WITH yearly AS (
  SELECT status, DATETRUNC(year, ordered_at) AS yr, YEAR(ordered_at) AS k,
         SUM(amount) AS revenue
  FROM public.orders
  GROUP BY status, DATETRUNC(year, ordered_at), YEAR(ordered_at)
)
SELECT cur.status AS orders__status, cur.yr AS orders__ordered_at__year,
       prev.revenue AS revenue_prev_year
FROM yearly cur
LEFT JOIN yearly prev
  ON (prev.status = cur.status OR (prev.status IS NULL AND cur.status IS NULL))
  AND prev.k = cur.k - 1
"""
        },
    ),
    ReferenceCase(
        id="DEC46-2-WEEKS-BY-DAY",
        category="tempo",
        phase=3,
        title="Orders of the same day two weeks before, by day",
        request=QueryRequest(
            metrics=["order_count_2_weeks_earlier"], dimensions=["orders.ordered_at__day"]
        ),
        sql=_two_weeks(A37.sql),
        sql_by_dialect={d: _two_weeks(s) for d, s in A37.sql_by_dialect.items()},
    ),
    ReferenceCase(
        id="DEC46-1-YEAR-BY-WEEK",
        category="tempo",
        phase=3,
        title="An offset of 1 year by week is refused (only by month, quarter or year)",
        request=QueryRequest(metrics=["revenue_prev_year"], dimensions=["orders.ordered_at__week"]),
        expect_error="QueryError",
    ),
]


@pytest.fixture(scope="module")
def weeks_years_graph():
    data = load_project(EXAMPLE).model_dump(mode="json")
    data["metrics"].extend(WEEKS_YEARS_METRICS)
    return compile_project(Project.model_validate(data))


@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize("case", WEEKS_YEARS_CASES, ids=lambda c: c.id)
def test_reference_offsets_in_weeks_and_years(case, source, weeks_years_graph, request):
    _check(case, weeks_years_graph, request.getfixturevalue(source))


def test_offsets_in_weeks_and_years_compile_to_days_and_months(weeks_years_graph):
    """`1 year` gives the SQL (and so the `sql_hash`) of `12 months`, and `2 weeks` that of
    `14 days`, on every dialect: the planner reads only the normalized offset (DEC-46). The
    evidence keeps the offset as written."""
    data = weeks_years_graph.project.model_dump(mode="json")
    normal = {"1 year": "12 months", "2 weeks": "14 days"}
    for metric in data["metrics"]:
        for item in metric.get("inputs") or []:
            item["offset"] = normal.get(item["offset"], item["offset"])
    normalized = compile_project(Project.model_validate(data))
    cases = [c for c in WEEKS_YEARS_CASES if not c.expect_error]
    for case in cases:
        for dialect in DIALECTS:
            written = Planner(weeks_years_graph, dialect).plan(case.request).sql
            same = Planner(normalized, dialect).plan(case.request).sql
            assert written == same, (case.id, dialect)
            assert sql_hash(written) == sql_hash(same)
    builder = EvidenceBuilder(weeks_years_graph)
    assert builder.time("revenue_prev_year", cases[0].request)["shifts"] == [
        {"metric": "revenue_prev_year", "input": "revenue", "offset": "1 year"}
    ]
    assert builder.time("order_count_2_weeks_earlier", cases[2].request)["shifts"] == [
        {"metric": "order_count_2_weeks_earlier", "input": "order_count", "offset": "2 weeks"}
    ]
    assert "1 year earlier" in builder.formula("revenue_prev_year")


# -- Rolling windows in weeks (DEC-27) -----------------------------------------------------
# As the offsets above, not in the example (each export test counts its metrics), so A52 to
# A54 run here against the example plus two metrics, on every database available. A week
# window is read as 7 days: the hand-written SQL is A29's and A30's, the 7-day window as is
# for `1 week` and widened to 14 days (`INTERVAL '13' DAY`) for `2 weeks`.
WEEK_WINDOW_METRICS = [
    {
        "name": "revenue_rolling_1_week",
        "type": "cumulative",
        "measure": "revenue",
        "window": "1 week",
    },
    {
        "name": "revenue_rolling_2_weeks",
        "type": "cumulative",
        "measure": "revenue",
        "window": "2 weeks",
    },
]
A29 = next(c for c in ADVANCED if c.id == "A29")
A30 = next(c for c in ADVANCED if c.id == "A30")


def _one_week(sql: str) -> str:
    """A29's hand-written SQL (7 days), named for the 1-week window."""
    assert sql.count("revenue_rolling_7_days") == 1
    return sql.replace("revenue_rolling_7_days", "revenue_rolling_1_week")


def _fourteen_days(sql: str) -> str:
    """A30's hand-written SQL (the 6 days before each day), with the 13 days before it."""
    assert sql.count("revenue_rolling_7_days") == 1
    six = ("INTERVAL '6' DAY", "DATEADD(day, -6, d.dd)")
    assert sum(sql.count(s) for s in six) == 1
    return (
        sql.replace("revenue_rolling_7_days", "revenue_rolling_2_weeks")
        .replace(six[0], "INTERVAL '13' DAY")
        .replace(six[1], "DATEADD(day, -13, d.dd)")
    )


WEEK_WINDOW_CASES = [
    ReferenceCase(
        id="A52",
        category="tempo",
        phase=3,
        title="Rolling 1-week revenue by day is the rolling 7-day revenue",
        request=QueryRequest(
            metrics=["revenue_rolling_1_week"], dimensions=["orders.ordered_at__day"]
        ),
        sql=_one_week(A29.sql),
        sql_by_dialect={d: _one_week(s) for d, s in A29.sql_by_dialect.items()},
    ),
    ReferenceCase(
        id="A53",
        category="tempo",
        phase=3,
        title="Rolling 2-week revenue by status and day over the last 45 days, with full windows",
        request=QueryRequest(
            metrics=["revenue_rolling_2_weeks", "revenue"],
            dimensions=["orders.status", "orders.ordered_at__day"],
            filters=["{orders.ordered_at} >= CURRENT_DATE - INTERVAL '45' DAY"],
        ),
        sql=_fourteen_days(A30.sql),
        sql_by_dialect={d: _fourteen_days(s) for d, s in A30.sql_by_dialect.items()},
    ),
    ReferenceCase(
        id="A54",
        category="tempo",
        phase=3,
        title="A rolling window in weeks by week is refused (only at day grain)",
        request=QueryRequest(
            metrics=["revenue_rolling_2_weeks"], dimensions=["orders.ordered_at__week"]
        ),
        expect_error="QueryError",
    ),
]


@pytest.fixture(scope="module")
def week_window_graph():
    data = load_project(EXAMPLE).model_dump(mode="json")
    data["metrics"].extend(WEEK_WINDOW_METRICS)
    return compile_project(Project.model_validate(data))


def test_week_window_case_ids_are_free():
    """A52 to A54 live here; `reference/queries_advanced.yml` must not reuse their ids."""
    taken = {c.id for c in ALL + ADVANCED}
    assert not taken & {c.id for c in WEEK_WINDOW_CASES}


@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize("case", WEEK_WINDOW_CASES, ids=lambda c: c.id)
def test_reference_windows_in_weeks(case, source, week_window_graph, request):
    _check(case, week_window_graph, request.getfixturevalue(source))


def test_windows_in_weeks_compile_to_days(week_window_graph):
    """`1 week` gives the SQL (and so the `sql_hash`) of `7 days`, and `2 weeks` that of
    `14 days`, on every dialect: the planner reads only the window's days (DEC-27). The
    evidence keeps the window as written."""
    data = week_window_graph.project.model_dump(mode="json")
    normal = {"1 week": "7 days", "2 weeks": "14 days"}
    for metric in data["metrics"]:
        if metric.get("window"):
            metric["window"] = normal.get(metric["window"], metric["window"])
    normalized = compile_project(Project.model_validate(data))
    assert normalized.metrics["revenue_rolling_2_weeks"].window == "14 days"
    cases = [c for c in WEEK_WINDOW_CASES if not c.expect_error]
    for case in cases:
        for dialect in DIALECTS:
            written = Planner(week_window_graph, dialect).plan(case.request).sql
            same = Planner(normalized, dialect).plan(case.request).sql
            assert written == same, (case.id, dialect)
            assert sql_hash(written) == sql_hash(same)
    builder = EvidenceBuilder(week_window_graph)
    time = builder.time("revenue_rolling_2_weeks", cases[1].request)
    assert (time["kind"], time["window"], time["days"]) == ("window", "2 weeks", 14)
    assert builder.time("revenue_rolling_1_week", cases[0].request)["window"] == "1 week"
    assert "over the 2 weeks ending on each day" in builder.formula("revenue_rolling_2_weeks")


# -- Expressions in standard SQL (DEC-53) --------------------------------------------------
# Model and filter expressions are standard SQL on every database. As the cases above, these
# run here against the example plus a dimension and a metric (each export test counts the
# example's members), on every database available. The data has no backslash, no quote and no
# `c_nceled` or `ca_d`, so each LIKE pattern matches no row where its backslash escapes the `_`
# and none where LIKE has no default escape (SQL Server, Oracle, Trino) either; read without
# the backslash, as BigQuery did, it matches `canceled` or `card`. Before DEC-53, MySQL,
# MariaDB, Databricks and BigQuery read "status" as a string, and Databricks wrote 'O''Brien'
# as CONCAT('O', 'Brien').
STANDARD_SQL_DIMENSION = {
    "name": "status_label",
    "type": "categorical",
    "expr": "CASE WHEN \"status\" = 'canceled' THEN 'O''Brien' ELSE \"status\" END",
}
STANDARD_SQL_METRIC = {
    "name": "revenue_escaped_filter",
    "type": "simple",
    "measure": "revenue",
    "filter": "{status} NOT LIKE 'c\\_nceled' AND {status} <> 'O''Brien'",
}
# A double-quoted lower-case name is another column where unquoted names fold to upper case.
FOLDS_TO_UPPER_CASE = ("oracle", "snowflake")
STANDARD_SQL_CASES = [
    ReferenceCase(
        id="A63",
        category="filters",
        phase=3,
        title="Payments by method, with request filters holding a doubled quote and a LIKE escape",
        request=QueryRequest(
            metrics=["payment_count", "paid_value"],
            dimensions=["payments.method"],
            filters=[
                "{payments.method} NOT LIKE 'ca\\_d'",
                "{payments.method} <> 'O''Brien'",
            ],
        ),
        sql="""
SELECT method AS payments__method, COUNT(*) AS payment_count, SUM(value) AS paid_value
FROM public.payments
WHERE method NOT LIKE 'ca\\_d' AND method <> 'O''Brien'
GROUP BY method
""",
    ),
    ReferenceCase(
        id="A64",
        category="filters",
        phase=3,
        title="Revenue by a dimension whose expression has double-quoted names and a doubled quote",
        request=QueryRequest(
            metrics=["revenue", "order_count"], dimensions=["orders.status_label"]
        ),
        sql="""
SELECT CASE WHEN status = 'canceled' THEN 'O''Brien' ELSE status END AS orders__status_label,
       SUM(amount) AS revenue, COUNT(*) AS order_count
FROM public.orders
GROUP BY CASE WHEN status = 'canceled' THEN 'O''Brien' ELSE status END
""",
    ),
    ReferenceCase(
        id="A65",
        category="filters",
        phase=3,
        title="Revenue by status of a metric whose filter has a LIKE escape and a doubled quote",
        request=QueryRequest(metrics=["revenue_escaped_filter"], dimensions=["orders.status"]),
        sql="""
SELECT status AS orders__status,
       SUM(CASE WHEN status NOT LIKE 'c\\_nceled' AND status <> 'O''Brien' THEN amount END)
         AS revenue_escaped_filter
FROM public.orders
GROUP BY status
""",
    ),
]
STANDARD_SQL_SOURCES = [*SOURCES, "trino_connector"]


@pytest.fixture(scope="module")
def standard_sql_graph():
    data = load_project(EXAMPLE).model_dump(mode="json")
    orders = next(m for m in data["semantic_models"] if m["name"] == "orders")
    orders["dimensions"].append(STANDARD_SQL_DIMENSION)
    data["metrics"].append(STANDARD_SQL_METRIC)
    return compile_project(Project.model_validate(data))


def test_standard_sql_case_ids_are_free():
    """A63 to A65 live here; `reference/queries_advanced.yml` must not reuse their ids."""
    taken = {c.id for c in ALL + ADVANCED + WEEK_WINDOW_CASES}
    assert not taken & {c.id for c in STANDARD_SQL_CASES}


@pytest.mark.parametrize("source", STANDARD_SQL_SOURCES)
@pytest.mark.parametrize("case", STANDARD_SQL_CASES, ids=lambda c: c.id)
def test_reference_standard_sql_expressions(case, source, standard_sql_graph, request):
    connector = request.getfixturevalue(source)
    if case.id == "A64" and connector.dialect in FOLDS_TO_UPPER_CASE:
        pytest.skip(f"{connector.dialect} folds unquoted names to upper case")
    _check(case, standard_sql_graph, connector)


def test_standard_sql_cases_catch_the_dialect_reading(standard_sql_graph, duckdb_connector):
    """Each case proves something: on DuckDB, the SQL the dialect reading gave the affected
    databases (a string for "status", the LIKE escape dropped) returns other rows than the
    standard reading."""
    wrong = {
        "A63": ("NOT LIKE 'ca\\_d'", "NOT LIKE 'ca_d'"),
        "A64": ('orders."status"', "'status'"),
        "A65": ("NOT LIKE 'c\\_nceled'", "NOT LIKE 'c_nceled'"),
    }
    for case in STANDARD_SQL_CASES:
        sql = Planner(standard_sql_graph, "duckdb").plan(case.request, Principal()).sql
        before, after = wrong[case.id]
        assert before in sql, (case.id, sql)
        right = duckdb_connector.execute(sql).to_pylist()
        broken = duckdb_connector.execute(sql.replace(before, after)).to_pylist()
        assert right and sorted(map(str, right)) != sorted(map(str, broken)), case.id


# -- Rolling windows over a distinct count (DEC-49) ----------------------------------------
# Not in the example, as the windows in weeks above: the dbt and Cube exports refuse them until
# checked, and each export test counts the example's metrics. The hand-written SQL picks the
# output days, then counts the distinct customers of each day's whole window from the facts,
# so a customer who buys on several days of a window counts once.
DISTINCT_WINDOW_METRICS = [
    {
        "name": "buyers_rolling_7_days",
        "type": "cumulative",
        "measure": "buyers",
        "window": "7 days",
    },
    {
        "name": "buyers_rolling_30_days",
        "type": "cumulative",
        "measure": "buyers",
        "window": "30 days",
    },
    {
        "name": "buyers_rolling_2_weeks",
        "type": "cumulative",
        "measure": "buyers",
        "window": "2 weeks",
    },
]
DISTINCT_WINDOW_CASES = [
    ReferenceCase(
        id="A56",
        category="tempo",
        phase=3,
        title="Distinct buyers of the 7 days ending on each day, with the day's buyers alongside",
        request=QueryRequest(
            metrics=["buyers_rolling_7_days", "buyers"], dimensions=["orders.ordered_at__day"]
        ),
        sql="""
SELECT d.dd AS orders__ordered_at__day,
       COUNT(DISTINCT o.customer_id) AS buyers_rolling_7_days,
       COUNT(DISTINCT CASE WHEN o.ordered_at >= d.dd THEN o.customer_id END) AS buyers
FROM (SELECT DISTINCT DATE_TRUNC('day', ordered_at) AS dd FROM public.orders) d
JOIN public.orders o
  ON o.ordered_at >= d.dd - INTERVAL '6' DAY AND o.ordered_at < d.dd + INTERVAL '1' DAY
GROUP BY d.dd
""",
        sql_by_dialect={
            "tsql": """
SELECT d.dd AS orders__ordered_at__day,
       COUNT(DISTINCT o.customer_id) AS buyers_rolling_7_days,
       COUNT(DISTINCT CASE WHEN o.ordered_at >= d.dd THEN o.customer_id END) AS buyers
FROM (SELECT DISTINCT DATETRUNC(day, ordered_at) AS dd FROM public.orders) d
JOIN public.orders o
  ON o.ordered_at >= DATEADD(day, -6, d.dd) AND o.ordered_at < DATEADD(day, 1, d.dd)
GROUP BY d.dd
"""
        },
    ),
    # A filter on the time dimension chooses the output days and each window still reads the
    # 29 days before them (DEC-34); the status filter and the row filter on customers restrict
    # the facts first, and a null segment is a group of its own.
    ReferenceCase(
        id="A57",
        category="tempo",
        phase=3,
        title="Distinct buyers of 30 days by segment and day, last 45 days, under a row filter",
        request=QueryRequest(
            metrics=["buyers_rolling_30_days", "buyers"],
            dimensions=["customers.segment", "orders.ordered_at__day"],
            filters=[
                "{orders.ordered_at} >= CURRENT_DATE - INTERVAL '45' DAY",
                "{orders.status} = 'completed'",
            ],
        ),
        user={"region": "Northeast"},
        sql="""
WITH f AS (
  SELECT c.segment, o.ordered_at, o.customer_id
  FROM public.orders o LEFT JOIN public.customers c ON c.customer_id = o.customer_id
  WHERE o.status = 'completed' AND c.region = 'Northeast'
)
SELECT d.segment AS customers__segment, d.dd AS orders__ordered_at__day,
       COUNT(DISTINCT f.customer_id) AS buyers_rolling_30_days,
       COUNT(DISTINCT CASE WHEN f.ordered_at >= d.dd THEN f.customer_id END) AS buyers
FROM (
  SELECT DISTINCT segment, DATE_TRUNC('day', ordered_at) AS dd FROM f
  WHERE ordered_at >= CURRENT_DATE - INTERVAL '45' DAY
) d
JOIN f
  ON (f.segment = d.segment OR (f.segment IS NULL AND d.segment IS NULL))
  AND f.ordered_at >= d.dd - INTERVAL '29' DAY AND f.ordered_at < d.dd + INTERVAL '1' DAY
GROUP BY d.segment, d.dd
""",
        sql_by_dialect={
            "tsql": """
WITH f AS (
  SELECT c.segment, o.ordered_at, o.customer_id
  FROM public.orders o LEFT JOIN public.customers c ON c.customer_id = o.customer_id
  WHERE o.status = 'completed' AND c.region = 'Northeast'
)
SELECT d.segment AS customers__segment, d.dd AS orders__ordered_at__day,
       COUNT(DISTINCT f.customer_id) AS buyers_rolling_30_days,
       COUNT(DISTINCT CASE WHEN f.ordered_at >= d.dd THEN f.customer_id END) AS buyers
FROM (
  SELECT DISTINCT segment, DATETRUNC(day, ordered_at) AS dd FROM f
  WHERE ordered_at >= DATEADD(day, -45, CAST(GETDATE() AS DATE))
) d
JOIN f
  ON (f.segment = d.segment OR (f.segment IS NULL AND d.segment IS NULL))
  AND f.ordered_at >= DATEADD(day, -29, d.dd) AND f.ordered_at < DATEADD(day, 1, d.dd)
GROUP BY d.segment, d.dd
"""
        },
    ),
    # A window in weeks (DEC-27) is 14 days, here under a range on the day; the hand-written
    # SQL selects the days by a range on the column.
    ReferenceCase(
        id="A58",
        category="tempo",
        phase=3,
        title="Distinct buyers of 2 weeks by day, for the days between 60 and 30 days ago",
        request=QueryRequest(
            metrics=["buyers_rolling_2_weeks"],
            dimensions=["orders.ordered_at__day"],
            filters=[
                "{orders.ordered_at__day} >= CURRENT_DATE - INTERVAL '60' DAY "
                "AND {orders.ordered_at__day} < CURRENT_DATE - INTERVAL '30' DAY"
            ],
        ),
        sql="""
SELECT d.dd AS orders__ordered_at__day, COUNT(DISTINCT o.customer_id) AS buyers_rolling_2_weeks
FROM (
  SELECT DISTINCT DATE_TRUNC('day', ordered_at) AS dd FROM public.orders
  WHERE ordered_at >= CURRENT_DATE - INTERVAL '60' DAY
    AND ordered_at < CURRENT_DATE - INTERVAL '30' DAY
) d
JOIN public.orders o
  ON o.ordered_at >= d.dd - INTERVAL '13' DAY AND o.ordered_at < d.dd + INTERVAL '1' DAY
GROUP BY d.dd
""",
        sql_by_dialect={
            "tsql": """
SELECT d.dd AS orders__ordered_at__day, COUNT(DISTINCT o.customer_id) AS buyers_rolling_2_weeks
FROM (
  SELECT DISTINCT DATETRUNC(day, ordered_at) AS dd FROM public.orders
  WHERE ordered_at >= DATEADD(day, -60, CAST(GETDATE() AS DATE))
    AND ordered_at < DATEADD(day, -30, CAST(GETDATE() AS DATE))
) d
JOIN public.orders o
  ON o.ordered_at >= DATEADD(day, -13, d.dd) AND o.ordered_at < DATEADD(day, 1, d.dd)
GROUP BY d.dd
"""
        },
    ),
]


@pytest.fixture(scope="module")
def distinct_window_graph():
    data = load_project(EXAMPLE).model_dump(mode="json")
    data["metrics"].extend(DISTINCT_WINDOW_METRICS)
    return compile_project(Project.model_validate(data))


def test_distinct_window_case_ids_are_free():
    """A56 to A58 live here; `reference/queries_advanced.yml` must not reuse their ids."""
    taken = {c.id for c in ALL + ADVANCED + WEEK_WINDOW_CASES}
    assert not taken & {c.id for c in DISTINCT_WINDOW_CASES}


@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize("case", DISTINCT_WINDOW_CASES, ids=lambda c: c.id)
def test_reference_distinct_count_windows(case, source, distinct_window_graph, request):
    _check(case, distinct_window_graph, request.getfixturevalue(source))


def test_distinct_count_windows_differ_from_summed_daily_counts(
    distinct_window_graph, duckdb_connector
):
    """A56 proves what it claims on the demo data: on some days a customer buys on several days
    of the window, so the window's distinct count is below the sum of the daily ones."""
    compiled = Planner(distinct_window_graph, "duckdb").plan(DISTINCT_WINDOW_CASES[0].request)
    rows = duckdb_connector.execute(compiled.sql).to_pylist()
    daily = {r["orders__ordered_at__day"]: r["buyers"] for r in rows}
    below = 0
    for r in rows:
        day = r["orders__ordered_at__day"]
        summed = sum(n for d, n in daily.items() if 0 <= (day - d).days <= 6)
        assert r["buyers_rolling_7_days"] <= summed
        below += r["buyers_rolling_7_days"] < summed
    assert below > 0


def test_distinct_count_windows_apply_the_row_filter_to_the_facts(distinct_window_graph):
    """The facts each window reads pass the same row filters as the daily aggregate."""
    case = DISTINCT_WINDOW_CASES[1]
    principal = Principal(user=case.user)
    for dialect in DIALECTS:
        compiled = Planner(distinct_window_graph, dialect).plan(case.request, principal)
        applied = {f["applied_in"] for f in compiled.trace.row_filters}
        assert {"orders_agg", "buyers_facts_lookback_30_days"} <= applied, dialect


# -- Rolling windows over an average (DEC-60) ------------------------------------------------
# Not in the example, for the same reason as the distinct-count windows above. The hand-written
# SQL picks the output days, then takes AVG over the facts of each day's whole window, so the
# reference is the true average of the window's rows, never an average of daily averages. A71
# averages an integer column (no database may divide integers) and A72 a measure that is NULL
# on most orders (AVG skips them, and so must the window).
AVG_WINDOW_MEASURES = [
    {"name": "order_value", "agg": "avg", "expr": "amount"},
    {"name": "given_discount", "agg": "avg", "expr": "NULLIF(discount, 0)"},
]
AVG_WINDOW_METRICS = [
    {
        "name": "order_value_rolling_7_days",
        "type": "cumulative",
        "measure": "order_value",
        "window": "7 days",
    },
    {
        "name": "avg_quantity_rolling_30_days",
        "type": "cumulative",
        "measure": "avg_quantity",
        "window": "30 days",
    },
    {
        "name": "given_discount_rolling_2_weeks",
        "type": "cumulative",
        "measure": "given_discount",
        "window": "2 weeks",
    },
]
AVG_WINDOW_CASES = [
    ReferenceCase(
        id="A70",
        category="tempo",
        phase=3,
        title="Average order value of the 7 days ending on each day, with the day's average",
        request=QueryRequest(
            metrics=["order_value_rolling_7_days", "order_value"],
            dimensions=["orders.ordered_at__day"],
        ),
        sql="""
SELECT d.dd AS orders__ordered_at__day,
       AVG(o.amount) AS order_value_rolling_7_days,
       AVG(CASE WHEN o.ordered_at >= d.dd THEN o.amount END) AS order_value
FROM (SELECT DISTINCT DATE_TRUNC('day', ordered_at) AS dd FROM public.orders) d
JOIN public.orders o
  ON o.ordered_at >= d.dd - INTERVAL '6' DAY AND o.ordered_at < d.dd + INTERVAL '1' DAY
GROUP BY d.dd
""",
        sql_by_dialect={
            "tsql": """
SELECT d.dd AS orders__ordered_at__day,
       AVG(o.amount) AS order_value_rolling_7_days,
       AVG(CASE WHEN o.ordered_at >= d.dd THEN o.amount END) AS order_value
FROM (SELECT DISTINCT DATETRUNC(day, ordered_at) AS dd FROM public.orders) d
JOIN public.orders o
  ON o.ordered_at >= DATEADD(day, -6, d.dd) AND o.ordered_at < DATEADD(day, 1, d.dd)
GROUP BY d.dd
"""
        },
    ),
    # Units per item of the items of completed orders, over 30 days, by the order's customer
    # segment: a filter on the time dimension chooses the output days and each window still
    # reads the 29 days before them (DEC-34); the status filter and the row filter on customers
    # restrict the facts first, and a null segment is a group of its own.
    ReferenceCase(
        id="A71",
        category="tempo",
        phase=3,
        title="Average units per item of 30 days by segment and day, last 45 days, row filter",
        request=QueryRequest(
            metrics=["avg_quantity_rolling_30_days", "avg_quantity"],
            dimensions=["customers.segment", "orders.ordered_at__day"],
            filters=[
                "{orders.ordered_at} >= CURRENT_DATE - INTERVAL '45' DAY",
                "{orders.status} = 'completed'",
            ],
        ),
        user={"region": "Northeast"},
        sql="""
WITH f AS (
  SELECT c.segment, o.ordered_at, CAST(i.quantity AS DOUBLE PRECISION) AS quantity
  FROM public.order_items i
  LEFT JOIN public.orders o ON o.order_id = i.order_id
  LEFT JOIN public.customers c ON c.customer_id = o.customer_id
  WHERE o.status = 'completed' AND c.region = 'Northeast'
)
SELECT d.segment AS customers__segment, d.dd AS orders__ordered_at__day,
       AVG(f.quantity) AS avg_quantity_rolling_30_days,
       AVG(CASE WHEN f.ordered_at >= d.dd THEN f.quantity END) AS avg_quantity
FROM (
  SELECT DISTINCT segment, DATE_TRUNC('day', ordered_at) AS dd FROM f
  WHERE ordered_at >= CURRENT_DATE - INTERVAL '45' DAY
) d
JOIN f
  ON (f.segment = d.segment OR (f.segment IS NULL AND d.segment IS NULL))
  AND f.ordered_at >= d.dd - INTERVAL '29' DAY AND f.ordered_at < d.dd + INTERVAL '1' DAY
GROUP BY d.segment, d.dd
""",
        sql_by_dialect={
            "tsql": """
WITH f AS (
  SELECT c.segment, o.ordered_at, CAST(i.quantity AS FLOAT) AS quantity
  FROM public.order_items i
  LEFT JOIN public.orders o ON o.order_id = i.order_id
  LEFT JOIN public.customers c ON c.customer_id = o.customer_id
  WHERE o.status = 'completed' AND c.region = 'Northeast'
)
SELECT d.segment AS customers__segment, d.dd AS orders__ordered_at__day,
       AVG(f.quantity) AS avg_quantity_rolling_30_days,
       AVG(CASE WHEN f.ordered_at >= d.dd THEN f.quantity END) AS avg_quantity
FROM (
  SELECT DISTINCT segment, DATETRUNC(day, ordered_at) AS dd FROM f
  WHERE ordered_at >= DATEADD(day, -45, CAST(GETDATE() AS DATE))
) d
JOIN f
  ON (f.segment = d.segment OR (f.segment IS NULL AND d.segment IS NULL))
  AND f.ordered_at >= DATEADD(day, -29, d.dd) AND f.ordered_at < DATEADD(day, 1, d.dd)
GROUP BY d.segment, d.dd
"""
        },
    ),
    # A window in weeks (DEC-27) is 14 days, here under a range on the day. The measure is NULL
    # for the orders without a discount, which count in neither the sum nor the count; the
    # output days include the days whose orders have no discount.
    ReferenceCase(
        id="A72",
        category="tempo",
        phase=3,
        title="Average discount given, of 2 weeks by day, for the days between 60 and 30 days ago",
        request=QueryRequest(
            metrics=["given_discount_rolling_2_weeks", "given_discount"],
            dimensions=["orders.ordered_at__day"],
            filters=[
                "{orders.ordered_at__day} >= CURRENT_DATE - INTERVAL '60' DAY "
                "AND {orders.ordered_at__day} < CURRENT_DATE - INTERVAL '30' DAY"
            ],
        ),
        sql="""
SELECT d.dd AS orders__ordered_at__day,
       AVG(NULLIF(o.discount, 0)) AS given_discount_rolling_2_weeks,
       AVG(CASE WHEN o.ordered_at >= d.dd THEN NULLIF(o.discount, 0) END) AS given_discount
FROM (
  SELECT DISTINCT DATE_TRUNC('day', ordered_at) AS dd FROM public.orders
  WHERE ordered_at >= CURRENT_DATE - INTERVAL '60' DAY
    AND ordered_at < CURRENT_DATE - INTERVAL '30' DAY
) d
JOIN public.orders o
  ON o.ordered_at >= d.dd - INTERVAL '13' DAY AND o.ordered_at < d.dd + INTERVAL '1' DAY
GROUP BY d.dd
""",
        sql_by_dialect={
            "tsql": """
SELECT d.dd AS orders__ordered_at__day,
       AVG(NULLIF(o.discount, 0)) AS given_discount_rolling_2_weeks,
       AVG(CASE WHEN o.ordered_at >= d.dd THEN NULLIF(o.discount, 0) END) AS given_discount
FROM (
  SELECT DISTINCT DATETRUNC(day, ordered_at) AS dd FROM public.orders
  WHERE ordered_at >= DATEADD(day, -60, CAST(GETDATE() AS DATE))
    AND ordered_at < DATEADD(day, -30, CAST(GETDATE() AS DATE))
) d
JOIN public.orders o
  ON o.ordered_at >= DATEADD(day, -13, d.dd) AND o.ordered_at < DATEADD(day, 1, d.dd)
GROUP BY d.dd
"""
        },
    ),
]


@pytest.fixture(scope="module")
def avg_window_graph():
    data = load_project(EXAMPLE).model_dump(mode="json")
    orders = next(m for m in data["semantic_models"] if m["name"] == "orders")
    orders["measures"].extend(AVG_WINDOW_MEASURES)
    data["metrics"].extend(AVG_WINDOW_METRICS)
    return compile_project(Project.model_validate(data))


def test_avg_window_case_ids_are_free():
    """A70 to A72 live here; `reference/queries_advanced.yml` must not reuse their ids."""
    others = [
        *ALL,
        *ADVANCED,
        *WEEKS_YEARS_CASES,
        *WEEK_WINDOW_CASES,
        *STANDARD_SQL_CASES,
        *DISTINCT_WINDOW_CASES,
    ]
    assert not {c.id for c in others} & {c.id for c in AVG_WINDOW_CASES}


@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize("case", AVG_WINDOW_CASES, ids=lambda c: c.id)
def test_reference_avg_windows(case, source, avg_window_graph, request):
    _check(case, avg_window_graph, request.getfixturevalue(source))


def test_avg_windows_differ_from_the_average_of_daily_averages(avg_window_graph, duckdb_connector):
    """A70 and A71 prove what they claim on the demo data: days have different numbers of
    orders, so the window's average is not the average of its daily averages; and the average
    of whole units per item is not a whole number, so nothing divided integers."""
    case = AVG_WINDOW_CASES[0]
    compiled = Planner(avg_window_graph, "duckdb").plan(case.request)
    rows = duckdb_connector.execute(compiled.sql).to_pylist()
    daily = {r["orders__ordered_at__day"]: r["order_value"] for r in rows}
    differ = 0
    for r in rows:
        day = r["orders__ordered_at__day"]
        averages = [v for d, v in daily.items() if 0 <= (day - d).days <= 6]
        differ += abs(r["order_value_rolling_7_days"] - sum(averages) / len(averages)) > 1e-6
    assert differ > 0

    case = AVG_WINDOW_CASES[1]
    compiled = Planner(avg_window_graph, "duckdb").plan(case.request, Principal(user=case.user))
    values = [
        r["avg_quantity_rolling_30_days"]
        for r in duckdb_connector.execute(compiled.sql).to_pylist()
    ]
    assert values and any(v != int(v) for v in values)
    # The facts each window reads pass the same row filters as the daily aggregate.
    applied = {f["applied_in"] for f in compiled.trace.row_filters}
    assert {"order_items_agg", "avg_quantity_facts_lookback_30_days"} <= applied


# -- A rolling window by a joined model's dimension (#72) ----------------------------------
# A96 runs on every database over the demo data, whose orders all have a customer and a day.
# Here it runs on a copy with orders that have no customer (an unknown id and a null id) and
# orders without a day (one for a customer with a segment, one for a customer without), and
# each test shows the case fails against engine SQL broken in the way it guards against.
ORPHAN_IDS = (900_001, 900_002)
NO_DAY_IDS = (900_003, 900_004)


@pytest.fixture(scope="module")
def orphan_connector(tables):
    from cosmos_semantic import demo_data
    from cosmos_semantic.connectors import DataSourceConfig, connect

    connector = connect(DataSourceConfig(type="duckdb"))
    demo_data.load(connector, tables)
    south = "SELECT MIN(customer_id) AS k FROM public.customers WHERE region = 'South' AND "
    with_segment = connector.execute(south + "segment IS NOT NULL").to_pylist()[0]["k"]
    without_segment = connector.execute(south + "segment IS NULL").to_pylist()[0]["k"]
    assert with_segment is not None and without_segment is not None
    day = "CAST(CURRENT_DATE AS TIMESTAMP) - INTERVAL 3 DAY + INTERVAL 10 HOUR"
    connector.connection.execute(
        "INSERT INTO public.orders (order_id, customer_id, ordered_at, status, amount, discount)"
        f" VALUES ({ORPHAN_IDS[0]}, 987654, {day}, 'completed', 111.0, 0),"
        f" ({ORPHAN_IDS[1]}, NULL, {day} - INTERVAL 40 DAY, 'completed', 222.0, 0),"
        f" ({NO_DAY_IDS[0]}, {with_segment}, NULL, 'completed', 333.0, 0),"
        f" ({NO_DAY_IDS[1]}, {without_segment}, NULL, 'completed', 444.0, 0)"
    )
    yield connector
    connector.close()


@pytest.fixture(scope="module")
def no_row_filter_graph():
    """The example without the customers' row filter, so orders without a customer stay in."""
    data = load_project(EXAMPLE).model_dump(mode="json")
    for model in data["semantic_models"]:
        if model["name"] == "customers":
            model["row_filters"] = []
    return compile_project(Project.model_validate(data))


def _a96_without_row_filter() -> ReferenceCase:
    case = next(c for c in ADVANCED if c.id == "A96")
    where = "  WHERE c.region = 'South'\n"
    assert where in case.sql and all(where in s for s in case.sql_by_dialect.values())
    return case.model_copy(
        update={
            "id": "A96-NO-ROW-FILTER",
            "user": None,
            "sql": case.sql.replace(where, ""),
            "sql_by_dialect": {d: s.replace(where, "") for d, s in case.sql_by_dialect.items()},
        }
    )


def _broken(monkeypatch, before: str, after: str) -> None:
    """Makes the planner used by `run_case` return its SQL with ``before`` replaced."""
    plan = Planner.plan

    def broken_plan(self, *args, **kwargs):
        compiled = plan(self, *args, **kwargs)
        assert before in compiled.sql, compiled.sql
        compiled.sql = compiled.sql.replace(before, after)
        return compiled

    monkeypatch.setattr(Planner, "plan", broken_plan)


def test_rolling_window_by_a_joined_dimension_keeps_null_days_null(graph, orphan_connector):
    """A96 passes on data with orders without a day, and each such order is a row of its own
    whose value is null (#68), in its segment and in the null segment."""
    case = next(c for c in ADVANCED if c.id == "A96")
    assert run_case(case, graph, orphan_connector).status == "pass"
    sql = Planner(graph, "duckdb").plan(case.request, Principal(user=case.user)).sql
    rows = orphan_connector.execute(sql).to_pylist()
    no_day = [r for r in rows if r["orders__ordered_at__day"] is None]
    assert len(no_day) == 2
    assert any(r["customers__segment"] is None for r in no_day)
    assert all(r["revenue_rolling_7_days"] is None for r in no_day)
    assert any(r["customers__segment"] is None and r["revenue_rolling_7_days"] for r in rows)


def test_rolling_window_by_a_joined_dimension_keeps_orders_without_a_customer(
    no_row_filter_graph, orphan_connector
):
    """Without the row filter, the orders without a customer are in the null segment's
    windows, on the day of each and the six after it."""
    case = _a96_without_row_filter()
    result = run_case(case, no_row_filter_graph, orphan_connector)
    assert result.status == "pass", result.detail
    sql = Planner(no_row_filter_graph, "duckdb").plan(case.request).sql
    rows = orphan_connector.execute(sql).to_pylist()
    orphan_days = orphan_connector.execute(
        "SELECT DATE_TRUNC('day', ordered_at) AS d FROM public.orders "
        f"WHERE order_id IN {ORPHAN_IDS}"
    ).to_pylist()
    null_segment_days = {
        r["orders__ordered_at__day"] for r in rows if r["customers__segment"] is None
    }
    assert {r["d"] for r in orphan_days} <= null_segment_days


@pytest.mark.parametrize(
    ("before", "after"),
    [
        # An inner join drops the rows of the days without orders (the null day).
        ("LEFT JOIN orders_agg AS prev", "JOIN orders_agg AS prev"),
        # `=` never matches a null segment to itself: its windows come out null.
        ("IS NOT DISTINCT FROM", "="),
    ],
    ids=["inner-join-window", "equals"],
)
def test_a96_fails_against_broken_window_sql(before, after, graph, orphan_connector, monkeypatch):
    case = next(c for c in ADVANCED if c.id == "A96")
    _broken(monkeypatch, before, after)
    assert run_case(case, graph, orphan_connector).status == "fail"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        # An inner join to the customers drops the orders without a customer.
        (
            "LEFT JOIN public.customers AS customers",
            "INNER JOIN public.customers AS customers",
        ),
        ("LEFT JOIN orders_agg AS prev", "JOIN orders_agg AS prev"),
        ("IS NOT DISTINCT FROM", "="),
    ],
    ids=["inner-join-customers", "inner-join-window", "equals"],
)
def test_a96_without_row_filter_fails_against_broken_sql(
    before, after, no_row_filter_graph, orphan_connector, monkeypatch
):
    case = _a96_without_row_filter()
    _broken(monkeypatch, before, after)
    assert run_case(case, no_row_filter_graph, orphan_connector).status == "fail"


def test_a96_equals_is_caught_on_the_demo_data(graph, duckdb_connector, monkeypatch):
    """The demo data alone has customers without a segment, so every database's run of A96
    catches `=` in place of the null-safe match."""
    case = next(c for c in ADVANCED if c.id == "A96")
    _broken(monkeypatch, "IS NOT DISTINCT FROM", "=")
    assert run_case(case, graph, duckdb_connector).status == "fail"
