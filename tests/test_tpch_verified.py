"""DEC-142: verified questions and reconciliation cases for the TPC-H demo.

The verified questions live in the TPC-H model (examples/tpch/semantic/tpch.yml, packaged as
the `--demo tpch` model), so `cosmos serve --demo tpch` hands them to agents; the
reconciliation cases are in examples/tpch/reconciliations.yml. Each verified question has
hand-written SQL here (``HAND_WRITTEN``), which never goes through the engine.

On a few hand-made rows in the TPC-H schema (no network needed), the engine and the
hand-written SQL agree and every reconciliation case matches. On the demo's own data (DuckDB's
`tpch` extension at the default scale factor, skipped without network as in
tests/test_tpch.py), the hand-written SQL gives the `expect` values in the model, the questions
pass `cosmos check` and the reconciliation cases match.
"""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from cosmos_semantic import demos
from cosmos_semantic.checks import run_checks, run_ok
from cosmos_semantic.cli import app
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.connectors import DataSourceConfig, connect
from cosmos_semantic.loader import load_project
from cosmos_semantic.readiness import (
    agent_examples,
    check_verified_question,
    verified_question_issues,
)
from cosmos_semantic.reconcile import check_zoo_case, load_zoo
from cosmos_semantic.reference import _close, _norm
from cosmos_semantic.spec import VerifiedQuestion

from .conftest import TPCH, tpch_connector

CASES_FILE = TPCH / "reconciliations.yml"
THROUGH = "l_shipdate <= DATE '1998-09-02'"

# The answer to each verified question, written by hand against the TPC-H tables.
HAND_WRITTEN = {
    "pricing_summary_by_status": f"""
        SELECT l_returnflag AS lineitem__return_flag, l_linestatus AS lineitem__line_status,
               SUM(l_quantity) AS quantity, SUM(l_extendedprice) AS gross_revenue,
               SUM(l_extendedprice * (1 - l_discount)) AS revenue, COUNT(*) AS line_count
        FROM lineitem WHERE {THROUGH}
        GROUP BY l_returnflag, l_linestatus""",
    "average_quantity_by_status": f"""
        SELECT l_returnflag AS lineitem__return_flag, l_linestatus AS lineitem__line_status,
               AVG(l_quantity) AS avg_quantity
        FROM lineitem WHERE {THROUGH}
        GROUP BY l_returnflag, l_linestatus""",
    "revenue_shipped_through_1998_09_02": f"""
        SELECT SUM(l_extendedprice * (1 - l_discount)) AS revenue, COUNT(*) AS line_count
        FROM lineitem WHERE {THROUGH}""",
    "discount_rate_shipped": f"""
        SELECT SUM(l_extendedprice * l_discount) / SUM(l_extendedprice) AS discount_rate
        FROM lineitem WHERE {THROUGH}""",
    "returned_revenue_shipped": f"""
        SELECT SUM(l_extendedprice * (1 - l_discount)) AS returned_revenue
        FROM lineitem WHERE {THROUGH} AND l_returnflag = 'R'""",
    "promo_revenue_share_september_1995": """
        SELECT 100.0 * SUM(CASE WHEN p.p_type LIKE 'PROMO%'
                                THEN l.l_extendedprice * (1 - l.l_discount) END)
               / SUM(l.l_extendedprice * (1 - l.l_discount)) AS promo_revenue_share
        FROM lineitem l JOIN part p ON p.p_partkey = l.l_partkey
        WHERE l.l_shipdate >= DATE '1995-09-01' AND l.l_shipdate < DATE '1995-10-01'""",
}

# A few rows in the TPC-H schema, every foreign key found (as in TPC-H data): two regions,
# returned and open lines on both sides of 1998-09-02, promotional and other parts shipped in
# September 1995.
SAMPLE = """
CREATE TABLE region (r_regionkey INTEGER, r_name VARCHAR);
CREATE TABLE nation (n_nationkey INTEGER, n_name VARCHAR, n_regionkey INTEGER);
CREATE TABLE customer (c_custkey INTEGER, c_nationkey INTEGER, c_mktsegment VARCHAR);
CREATE TABLE part (p_partkey INTEGER, p_brand VARCHAR, p_type VARCHAR, p_size INTEGER);
CREATE TABLE orders (o_orderkey INTEGER, o_custkey INTEGER, o_orderdate DATE,
                     o_orderstatus VARCHAR, o_orderpriority VARCHAR, o_totalprice DECIMAL(15,2));
CREATE TABLE lineitem (l_orderkey INTEGER, l_partkey INTEGER, l_returnflag VARCHAR,
                       l_linestatus VARCHAR, l_shipmode VARCHAR, l_shipdate DATE,
                       l_extendedprice DECIMAL(15,2), l_discount DECIMAL(15,2),
                       l_quantity DECIMAL(15,2));
INSERT INTO region VALUES (0, 'AMERICA'), (1, 'EUROPE');
INSERT INTO nation VALUES (0, 'BRAZIL', 0), (1, 'FRANCE', 1), (2, 'GERMANY', 1);
INSERT INTO customer VALUES (1, 0, 'BUILDING'), (2, 1, 'MACHINERY'), (3, 2, 'BUILDING');
INSERT INTO part VALUES (1, 'Brand#11', 'PROMO BRUSHED TIN', 5),
                        (2, 'Brand#12', 'STANDARD PLATED STEEL', 10);
INSERT INTO orders VALUES
  (1, 1, DATE '1995-08-20', 'F', '1-URGENT', 3000.00),
  (2, 2, DATE '1996-03-02', 'F', '2-HIGH', 1500.00),
  (3, 3, DATE '1998-08-01', 'O', '3-MEDIUM', 2200.00),
  (4, 1, DATE '1998-08-15', 'O', '5-LOW', 900.00);
INSERT INTO lineitem VALUES
  (1, 1, 'R', 'F', 'AIR', DATE '1995-09-03', 1000.00, 0.05, 10),
  (1, 2, 'A', 'F', 'RAIL', DATE '1995-09-20', 2000.00, 0.10, 20),
  (2, 1, 'N', 'F', 'MAIL', DATE '1996-03-10', 1500.00, 0.00, 15),
  (3, 2, 'N', 'O', 'SHIP', DATE '1998-08-20', 1200.00, 0.07, 12),
  (3, 1, 'N', 'O', 'TRUCK', DATE '1998-09-02', 1000.00, 0.02, 7),
  (4, 2, 'N', 'O', 'AIR', DATE '1998-09-10', 900.00, 0.04, 9);
"""


@pytest.fixture(scope="module")
def graph():
    return compile_project(load_project(TPCH / "semantic"))


@pytest.fixture(scope="module")
def sample():
    connector = connect(DataSourceConfig(type="duckdb"))
    connector.run_script(SAMPLE)
    yield connector
    connector.close()


@pytest.fixture(scope="module")
def tpch_demo():
    # The scale factor `cosmos demo-data --demo tpch` loads by default.
    connector = tpch_connector(demos.DEFAULT_SCALE_FACTOR)
    yield connector
    connector.close()


def _rows(connector, sql: str) -> list[dict]:
    return connector.execute(sql).to_pylist()


def _same(got: list[dict], want: list[dict]) -> bool:
    """Rows equal in any order, on the columns of ``want``, as `cosmos check` compares."""
    keys = sorted({k for row in want for k in row})

    def norm(row: dict) -> tuple:
        values = (_norm(row.get(k)) for k in keys)
        return tuple(float(v) if isinstance(v, int) else v for v in values)

    def order(t: tuple) -> tuple:
        return tuple((v is None, str(type(v)), v if v is not None else 0) for v in t)

    a, b = sorted(map(norm, got), key=order), sorted(map(norm, want), key=order)
    return len(a) == len(b) and all(_close(x, y) for x, y in zip(a, b, strict=True))


# -- without data -------------------------------------------------------------------------------


def test_every_verified_question_has_hand_written_sql_and_expected_rows(graph):
    questions = graph.project.verified_questions
    assert 4 <= len(questions) <= 8
    assert {q.id for q in questions} == set(HAND_WRITTEN)
    assert all(q.expect for q in questions)


def test_the_demo_serves_the_verified_questions_to_agents(graph):
    # The packaged `--demo tpch` model is the example (tests/test_demos.py), so the demo
    # carries the same questions.
    demo = compile_project(load_project(demos.TPCH_MODEL.parent))
    assert [q.id for q in demo.project.verified_questions] == list(HAND_WRITTEN)
    assert verified_question_issues(graph) == []
    examples = agent_examples(graph)
    assert [e["id"] for e in examples] == list(HAND_WRITTEN)
    assert [e["id"] for e in agent_examples(graph, "promo_revenue_share")] == [
        "promo_revenue_share_september_1995"
    ]


def test_check_plans_the_questions_without_a_data_source(graph):
    run = run_checks(graph, model_hash="h", verified_questions=True)
    assert {q["outcome"] for q in run["verified_questions"]} == {"skipped"}
    assert run_ok(run)


def test_reconciliation_cases_load():
    cases = load_zoo(CASES_FILE)
    assert 2 <= len(cases) <= 4
    assert len({c.id for c in cases}) == len(cases)
    assert all(c.expect is None and len(c.request.metrics) == 1 for c in cases)


# -- on a few hand-made rows --------------------------------------------------------------------


@pytest.mark.parametrize("qid", list(HAND_WRITTEN))
def test_engine_answers_as_the_hand_written_sql_on_sample_rows(qid, graph, sample):
    vq = next(q for q in graph.project.verified_questions if q.id == qid)
    want = _rows(sample, HAND_WRITTEN[qid])
    assert want and all(v is not None for row in want for v in row.values())
    # The question's request, checked against the hand-written SQL's rows instead of `expect`.
    probe = VerifiedQuestion.model_validate({**vq.model_dump(), "expect": want})
    item, detail = check_verified_question(probe, graph, sample)
    assert item["outcome"] == "pass", detail


def test_reconciliation_cases_match_on_sample_rows(graph, sample):
    for case in load_zoo(CASES_FILE):
        ok, report = check_zoo_case(case, graph, sample)
        assert ok, f"{case.id}: {report['status']} {report['causes']}"


# -- on the demo's TPC-H data -------------------------------------------------------------------


@pytest.mark.parametrize("qid", list(HAND_WRITTEN))
def test_hand_written_sql_gives_the_expected_values(qid, graph, tpch_demo):
    vq = next(q for q in graph.project.verified_questions if q.id == qid)
    got = _rows(tpch_demo, HAND_WRITTEN[qid])
    assert _same(got, vq.expect), f"{qid}: {got} != {vq.expect}"


def test_verified_questions_pass_on_the_demo_data(graph, tpch_demo):
    run = run_checks(graph, model_hash="h", connector=tpch_demo, verified_questions=True)
    outcomes = {q["id"]: q["outcome"] for q in run["verified_questions"]}
    assert outcomes == dict.fromkeys(HAND_WRITTEN, "pass")
    assert run_ok(run)


def test_reconciliation_cases_match_on_the_demo_data(graph, tpch_demo):
    run = run_checks(graph, model_hash="h", connector=tpch_demo, cases=load_zoo(CASES_FILE))
    assert run["reconciliations"]
    assert {r["outcome"] for r in run["reconciliations"]} == {"pass"}, run["reconciliations"]
    assert {r["status"] for r in run["reconciliations"]} == {"match"}


def test_cli_check_on_a_tpch_demo_project(tmp_path, monkeypatch, tpch_demo):
    """`cosmos init --demo tpch`, `cosmos demo-data --demo tpch`, then `cosmos check` with the
    reconciliation cases: the questions and the cases pass."""
    del tpch_demo  # skips this test, as the others, when the extension is unavailable
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COSMOS_DUCKDB_PATH", raising=False)
    runner = CliRunner()
    assert runner.invoke(app, ["init", ".", "--demo", "tpch"]).exit_code == 0
    loaded = runner.invoke(app, ["demo-data", "--demo", "tpch"])
    assert loaded.exit_code == 0, loaded.output
    result = runner.invoke(app, ["check", "--cases", str(CASES_FILE)])
    assert result.exit_code == 0, result.output
