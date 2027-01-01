"""CSV and Parquet files queried with no database: a DuckDB source with `files:` (DEC-161).

Each file becomes a view named as the table the model reads; paths resolve against the
connections file's folder and must stay inside it; URLs and globs are refused; the connection
can read the listed files and nothing else."""

from __future__ import annotations

import json
import os
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest
from typer.testing import CliRunner

from cosmos_semantic.cli import app
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.connectors import DataSourceConfig, connect, load_connections
from cosmos_semantic.engine import Engine
from cosmos_semantic.errors import ConnectorError, ModelError
from cosmos_semantic.loader import load_project
from cosmos_semantic.planner import Principal, QueryRequest
from cosmos_semantic.service import SemanticService

runner = CliRunner()

MODEL = """\
version: 1
user_context:
  region:
    claim: region
    required: true
semantic_models:
  - name: orders
    table: public.orders
    entities:
      - {name: order, type: primary, expr: order_id}
      - {name: customer, type: foreign, expr: customer_id}
    measures:
      - {name: revenue, agg: sum, expr: amount}
      - {name: order_count, agg: count}
  - name: customers
    table: customers
    entities:
      - {name: customer, type: primary, expr: customer_id}
    dimensions:
      - {name: region, type: categorical}
    row_filters:
      - {name: by_region, filter: "{region} = $user.region"}
"""

NORTH = Principal(user={"region": "North"}, channel="api", subject="ana@example.com")

# The hand-written SQL of `revenue` and `order_count` by region for a North user.
REFERENCE_SQL = """
SELECT c.region, SUM(o.amount) AS revenue, COUNT(*) AS order_count
FROM {orders} AS o
JOIN {customers} AS c ON c.customer_id = o.customer_id
WHERE c.region = 'North'
GROUP BY c.region
"""


def _write_data(folder: Path, *, csv_name: str = "customers.csv") -> None:
    (folder / "data").mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE orders AS SELECT * FROM (VALUES "
        "(1, 10, 120.50::DECIMAL(12,2)), (2, 10, 79.25::DECIMAL(12,2)), "
        "(3, 20, 300.00::DECIMAL(12,2)), (4, 30, 15.75::DECIMAL(12,2)), "
        "(5, 30, 4.50::DECIMAL(12,2))) AS t(order_id, customer_id, amount)"
    )
    target = str(folder / "data" / "orders.parquet").replace("'", "''")
    con.execute(f"COPY orders TO '{target}' (FORMAT parquet)")
    (folder / "data" / "customers.csv").write_text(
        "customer_id,region\n10,North\n20,South\n30,North\n", encoding="utf-8"
    )
    if csv_name != "customers.csv":
        import gzip

        with gzip.open(folder / "data" / csv_name, "wb") as fh:
            fh.write((folder / "data" / "customers.csv").read_bytes())
    con.close()


def _project(tmp_path: Path, files: dict[str, str], extra: str = "") -> Path:
    _write_data(tmp_path)
    (tmp_path / "semantic").mkdir(exist_ok=True)
    (tmp_path / "semantic" / "model.yml").write_text(MODEL, encoding="utf-8")
    lines = ["data_sources:", "  files:", "    type: duckdb", "    files:"]
    lines += [f"      {table}: {json.dumps(path)}" for table, path in files.items()]
    path = tmp_path / "connections.yml"
    path.write_text("\n".join(lines) + "\n" + extra, encoding="utf-8")
    return path


FILES = {"public.orders": "data/orders.parquet", "customers": "data/customers.csv"}


def test_csv_and_parquet_answer_a_query_with_evidence_and_row_filters(tmp_path):
    conns = load_connections(_project(tmp_path, FILES))
    graph = compile_project(load_project(tmp_path / "semantic"))
    engine = Engine(graph, conns)
    service = SemanticService(engine, audit_path=tmp_path / "audit.jsonl")
    request = QueryRequest(metrics=["revenue", "order_count"], dimensions=["customers.region"])
    result = service.query(request, NORTH)
    assert result["rows"] == [{"customers__region": "North", "revenue": 220.0, "order_count": 4}]
    ev = result["evidence"]
    assert ev["data_source"]["dialect"] == "duckdb"
    assert "by_region" in json.dumps(ev["policies"])
    engine.close()


def test_hand_written_sql_over_the_parquet_view_gives_the_same_number(tmp_path):
    """Reference case: Cosmos over the files, hand-written SQL over the same views, and the same
    hand-written SQL over the data loaded into tables give one number."""
    conns = load_connections(_project(tmp_path, FILES))
    graph = compile_project(load_project(tmp_path / "semantic"))
    engine = Engine(graph, conns)
    request = QueryRequest(metrics=["revenue", "order_count"], dimensions=["customers.region"])
    cosmos = engine.query(request, NORTH).to_pylist()
    connector = engine.connector("files")
    over_views = connector.execute(
        REFERENCE_SQL.format(orders="public.orders", customers="customers")
    ).to_pylist()
    engine.close()

    loaded = duckdb.connect()
    loaded.execute(
        "CREATE TABLE o AS SELECT * FROM read_parquet(?)", [str(tmp_path / "data/orders.parquet")]
    )
    loaded.execute(
        "CREATE TABLE c AS SELECT * FROM read_csv(?)", [str(tmp_path / "data/customers.csv")]
    )
    rows = loaded.execute(REFERENCE_SQL.format(orders="o", customers="c")).fetchall()
    loaded.close()

    expected = Decimal("220.00")
    assert Decimal(str(cosmos[0]["revenue"])) == expected
    assert cosmos[0]["order_count"] == 4
    assert Decimal(str(over_views[0]["revenue"])) == expected
    assert rows == [("North", expected, 4)]


def test_a_gzipped_csv_is_read(tmp_path):
    _write_data(tmp_path, csv_name="customers.csv.gz")
    config = DataSourceConfig(type="duckdb", files={"customers": "data/customers.csv.gz"})
    config._base_dir = tmp_path
    connector = connect(config)
    assert connector.execute("SELECT count(*) AS n FROM customers").to_pylist() == [{"n": 3}]
    connector.close()


def test_the_connection_reads_the_listed_files_only(tmp_path):
    conns = load_connections(_project(tmp_path, {"customers": "data/customers.csv"}))
    connector = connect(conns.data_sources["files"])
    other = str(tmp_path / "data" / "orders.parquet")
    with pytest.raises(ConnectorError, match="Permission"):
        connector.execute(f"SELECT * FROM read_parquet('{other}')")
    with pytest.raises(ConnectorError, match="Permission"):
        connector.execute("SELECT * FROM read_csv('https://example.com/x.csv')")
    with pytest.raises(ConnectorError, match="only a single SELECT"):
        connector.execute("DROP VIEW customers")
    assert connector.execute("SELECT count(*) AS n FROM customers").to_pylist() == [{"n": 3}]
    connector.close()


@pytest.mark.parametrize("path", ["../outside.csv", "data/../../outside.csv"])
def test_a_path_outside_the_folder_is_refused(tmp_path, path):
    (tmp_path / "outside.csv").write_text("a\n1\n", encoding="utf-8")
    project = tmp_path / "project"
    project.mkdir()
    conns = load_connections(_project(project, {"customers": path}))
    with pytest.raises(ConnectorError, match="outside the connections file's folder"):
        connect(conns.data_sources["files"])


def test_an_absolute_path_is_refused_outside_and_read_inside(tmp_path):
    (tmp_path / "outside.csv").write_text("a\n1\n", encoding="utf-8")
    project = tmp_path / "project"
    project.mkdir()
    conns = load_connections(_project(project, {"customers": str(tmp_path / "outside.csv")}))
    with pytest.raises(ConnectorError, match="outside"):
        connect(conns.data_sources["files"])
    inside = str(project / "data" / "customers.csv")
    connector = connect(
        load_connections(_project(project, {"customers": inside})).data_sources["files"]
    )
    assert connector.execute("SELECT count(*) AS n FROM customers").to_pylist() == [{"n": 3}]
    connector.close()


def test_a_symlink_that_leaves_the_folder_is_refused(tmp_path):
    secret = tmp_path / "secret.csv"
    secret.write_text("a\n1\n", encoding="utf-8")
    project = tmp_path / "project"
    (project / "data").mkdir(parents=True)
    try:
        os.symlink(secret, project / "data" / "link.csv")
        os.symlink(tmp_path, project / "up", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available")
    for path in ("data/link.csv", "up/secret.csv"):
        conns = load_connections(_project(project, {"customers": path}))
        with pytest.raises(ConnectorError, match="outside"):
            connect(conns.data_sources["files"])


@pytest.mark.parametrize(
    "path",
    [
        "http://example.com/orders.csv",
        "https://example.com/orders.parquet",
        "s3://bucket/orders.parquet",
        "gcs://bucket/orders.parquet",
        "data/*.csv",
        "data/orders?.csv",
        "data/[ab].csv",
        "data/{a,b}.csv",
        "data/orders.json",
        "data/orders",
        "",
    ],
)
def test_urls_globs_and_other_files_are_refused(path):
    with pytest.raises(ModelError):
        DataSourceConfig(type="duckdb", files={"orders": path})


@pytest.mark.parametrize("table", ["a.b.c", "orders;drop", '"x"', "1orders", ""])
def test_table_names_must_be_plain_identifiers(table):
    with pytest.raises(ModelError, match="must be a name"):
        DataSourceConfig(type="duckdb", files={table: "data/orders.csv"})


def test_files_are_for_duckdb_only():
    with pytest.raises(ModelError, match="only valid for `type: duckdb`"):
        DataSourceConfig(type="postgres", uri="postgresql://x/y", files={"o": "o.csv"})


def test_a_missing_file_is_refused_on_connect(tmp_path):
    conns = load_connections(_project(tmp_path, {"customers": "data/nope.csv"}))
    with pytest.raises(ConnectorError, match="does not exist"):
        connect(conns.data_sources["files"])


def test_a_database_file_gets_temporary_views_and_is_not_changed(tmp_path):
    db = tmp_path / "local.duckdb"
    duckdb.connect(str(db)).close()
    extra = f"    path: {json.dumps(str(db))}\n"
    conns = load_connections(_project(tmp_path, {"customers": "data/customers.csv"}, extra))
    connector = connect(conns.data_sources["files"])
    assert connector.execute("SELECT count(*) AS n FROM customers").to_pylist() == [{"n": 3}]
    connector.close()
    with duckdb.connect(str(db)) as con:
        assert con.execute("SELECT count(*) FROM duckdb_views() WHERE NOT internal").fetchall() == [
            (0,)
        ]
    conns = load_connections(_project(tmp_path, FILES, extra))
    with pytest.raises(ConnectorError, match="in-memory database"):
        connect(conns.data_sources["files"])


def test_validate_connections_reports_missing_and_refused_files(tmp_path):
    (tmp_path / "outside.csv").write_text("a\n1\n", encoding="utf-8")
    project = tmp_path / "project"
    project.mkdir()
    files = {
        "public.orders": "data/orders.parquet",
        "customers": "data/missing.csv",
        "escape": "../outside.csv",
        "remote": "https://example.com/x.csv",
        "glob": "data/*.csv",
    }
    path = _project(project, files)
    result = runner.invoke(
        app, ["validate", "-m", str(project / "semantic"), "-c", str(path), "--json"]
    )
    assert result.exit_code == 1, result.output
    issues = {i["member"]: i["message"] for i in json.loads(result.output)["issues"]}
    assert "does not exist" in issues["connections:files.files.customers"]
    assert "outside" in issues["connections:files.files.escape"]
    assert "URL" in issues["connections:files.files.remote"]
    assert "glob" in issues["connections:files.files.glob"]
    assert "connections:files.files.public.orders" not in issues

    ok = _project(project, FILES)
    result = runner.invoke(app, ["validate", "-m", str(project / "semantic"), "-c", str(ok)])
    assert result.exit_code == 0, result.output


# -- security review of #281 ---------------------------------------------------------------

LEAKED_CELL = "SECRET-CELL-7f3a"


def _late_bad_row_project(tmp_path: Path) -> Path:
    """Customers with more rows than DuckDB's CSV sniffer samples (20,480), where only a late
    row, which the row filter excludes, holds text in `customer_id`. Every row is read for the
    types, so the column is text, and a dimension that casts it to a number makes DuckDB
    convert each value: its error would quote the late cell."""
    path = _project(tmp_path, FILES)
    model = MODEL.replace(
        "      - {name: region, type: categorical}",
        "      - {name: region, type: categorical}\n"
        "      - {name: code, type: categorical, expr: 'CAST(customer_id AS INTEGER)'}",
    )
    (tmp_path / "semantic" / "model.yml").write_text(model, encoding="utf-8")
    lines = ["customer_id,region", "10,North", "20,South", "30,North"]
    lines += [f"{1000 + i},Elsewhere" for i in range(25_000)]
    lines.append(f"{LEAKED_CELL},Elsewhere")
    (tmp_path / "data" / "customers.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _assert_no_leak(text: str, tmp_path: Path) -> None:
    assert LEAKED_CELL not in text
    assert str(tmp_path) not in text
    assert "customers.csv" not in text
    assert "Original Line" not in text


def test_a_conversion_error_names_the_table_not_the_row_or_the_path(tmp_path):
    conns = load_connections(_late_bad_row_project(tmp_path))
    graph = compile_project(load_project(tmp_path / "semantic"))
    engine = Engine(graph, conns)
    service = SemanticService(engine, audit_path=tmp_path / "audit.jsonl")
    request = QueryRequest(
        metrics=["revenue"], dimensions=["customers.region"], filters=["{customers.code} > 0"]
    )
    with pytest.raises(ConnectorError) as info:
        service.query(request, NORTH)
    message = str(info.value)
    # The error does not say which file; the query read both tables.
    assert message.startswith("could not read the file behind tables `public.orders`, `customers`")
    _assert_no_leak(message, tmp_path)
    assert info.value.__cause__ is None and info.value.__suppress_context__
    engine.close()


def test_a_conversion_error_does_not_leak_over_rest(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from cosmos_semantic.api import create_app
    from cosmos_semantic.auth import Authenticator, AuthSettings, DevKey

    conns = load_connections(_late_bad_row_project(tmp_path))
    graph = compile_project(load_project(tmp_path / "semantic"))
    engine = Engine(graph, conns)
    settings = AuthSettings(
        issuer="https://issuer.example",
        audience="api://cosmos",
        jwks_url="https://example.invalid/keys",
        dev_keys={"dev": DevKey(subject="dev@local", user={"region": "North"})},
    )
    authenticator = Authenticator(settings, graph.project.user_context)
    client = TestClient(create_app(SemanticService(engine), authenticator))
    response = client.post(
        "/v1/query",
        headers={"X-API-Key": "dev"},
        json={
            "metrics": ["revenue"],
            "dimensions": ["customers.region"],
            "filters": ["{customers.code} > 0"],
        },
    )
    assert response.status_code >= 400
    assert "customers" in response.text
    _assert_no_leak(response.text, tmp_path)
    engine.close()


def test_a_bad_file_at_connect_names_the_table_only(tmp_path):
    path = _project(tmp_path, {"public.orders": "data/orders.parquet"})
    (tmp_path / "data" / "orders.parquet").write_text(LEAKED_CELL, encoding="utf-8")
    with pytest.raises(ConnectorError, match="behind table `public.orders`") as info:
        connect(load_connections(path).data_sources["files"])
    _assert_no_leak(str(info.value), tmp_path)
    assert "orders.parquet" not in str(info.value)


def test_errors_do_not_echo_an_expanded_environment_variable(tmp_path, monkeypatch):
    secret_dir = "secret-dir-91ab"
    monkeypatch.setenv("COSMOS_TEST_FILES_DIR", f"../{secret_dir}")
    project = tmp_path / "project"
    project.mkdir()
    files = {"customers": "${COSMOS_TEST_FILES_DIR}/customers.csv"}
    path = _project(project, files)
    with pytest.raises(ConnectorError, match="outside") as info:
        connect(load_connections(path).data_sources["files"])
    assert secret_dir not in str(info.value)

    result = runner.invoke(
        app, ["validate", "-m", str(project / "semantic"), "-c", str(path), "--json"]
    )
    assert result.exit_code == 1, result.output
    assert secret_dir not in result.output
    issues = {i["member"]: i["message"] for i in json.loads(result.output)["issues"]}
    message = issues["connections:files.files.customers"]
    assert "outside" in message and "${COSMOS_TEST_FILES_DIR}/customers.csv" in message


def test_spill_files_go_to_a_private_folder_and_dot_tmp_is_not_readable(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".tmp").mkdir()
    (tmp_path / ".tmp" / "x.csv").write_text("a\n1\n", encoding="utf-8")
    conns = load_connections(_project(tmp_path, {"customers": "data/customers.csv"}))
    connector = connect(conns.data_sources["files"])
    for path in (".tmp/x.csv", str(tmp_path / ".tmp" / "x.csv")):
        with pytest.raises(ConnectorError, match="Permission"):
            connector.execute(f"SELECT * FROM read_csv('{path}')")
    temp_dir = connector.execute("SELECT current_setting('temp_directory') AS d").to_pylist()[0][
        "d"
    ]
    assert Path(temp_dir).name.startswith("cosmos-duckdb-") and Path(temp_dir).is_dir()
    connector.close()
    assert not Path(temp_dir).exists()


def test_a_glob_character_in_the_resolved_path_is_refused(tmp_path):
    project = tmp_path / "proj[1]"
    project.mkdir()
    conns = load_connections(_project(project, {"customers": "data/customers.csv"}))
    with pytest.raises(ConnectorError, match="glob character"):
        connect(conns.data_sources["files"])


def test_a_path_that_cannot_be_resolved_is_refused(tmp_path):
    config = DataSourceConfig(type="duckdb", files={"customers": "a" * 5000 + "/x.csv"})
    config._base_dir = tmp_path
    with pytest.raises(ConnectorError, match="cannot be resolved|does not exist"):
        connect(config)


# -- semantic review of #281: CSV types ----------------------------------------------------

SALES_MODEL = """\
version: 1
semantic_models:
  - name: sales
    table: sales
    entities:
      - {name: sale, type: primary, expr: id}
    dimensions:
      - {name: sold_on, type: categorical, expr: sold_on}
    measures:
      - {name: id_total, agg: sum, expr: id}
      - {name: amount_total, agg: sum, expr: amount}
      - {name: sale_count, agg: count}
"""

SALES_CSV = """id,amount,sold_on
1,0.10,2026-01-02
2,0.20,2026-01-02
3,0.30,2026-01-02
4,19.99,2026-02-01
5,1234.56,2026-02-01
"""

# Hand-written, with explicit types: not read through read_csv.
SALES_TABLE = """
CREATE TABLE sales (id INTEGER, amount DECIMAL(12, 2), sold_on DATE);
INSERT INTO sales VALUES
  (1, 0.10, DATE '2026-01-02'), (2, 0.20, DATE '2026-01-02'), (3, 0.30, DATE '2026-01-02'),
  (4, 19.99, DATE '2026-02-01'), (5, 1234.56, DATE '2026-02-01');
"""

SALES_SQL = """
SELECT sold_on, SUM(id) AS id_total, SUM(amount) AS amount_total, COUNT(*) AS sale_count
FROM sales GROUP BY sold_on ORDER BY sold_on
"""


def test_reference_csv_against_a_table_with_explicit_types(tmp_path):
    """Integers and ISO dates give the same values as an explicitly typed table; CSV decimals
    are DOUBLE (as the quickstart says), so they agree within floating-point rounding."""
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "sales.csv").write_text(SALES_CSV, encoding="utf-8")
    (tmp_path / "semantic").mkdir()
    (tmp_path / "semantic" / "model.yml").write_text(SALES_MODEL, encoding="utf-8")
    path = tmp_path / "connections.yml"
    path.write_text(
        "data_sources:\n  files:\n    type: duckdb\n    files:\n      sales: data/sales.csv\n",
        encoding="utf-8",
    )
    engine = Engine(compile_project(load_project(tmp_path / "semantic")), load_connections(path))
    request = QueryRequest(
        metrics=["id_total", "amount_total", "sale_count"],
        dimensions=["sales.sold_on"],
        order_by=["sales.sold_on"],
    )
    cosmos = engine.query(request, Principal(channel="api")).to_pylist()
    types = engine.connector("files").execute(
        "SELECT typeof(id) AS i, typeof(amount) AS a, typeof(sold_on) AS d FROM sales LIMIT 1"
    )
    engine.close()
    assert types.to_pylist() == [{"i": "BIGINT", "a": "DOUBLE", "d": "DATE"}]

    con = duckdb.connect()
    con.execute(SALES_TABLE)
    expected = con.execute(SALES_SQL).fetchall()
    con.close()

    assert len(cosmos) == len(expected) == 2
    for row, (sold_on, id_total, amount_total, sale_count) in zip(cosmos, expected, strict=True):
        assert row["sales__sold_on"] == sold_on
        assert row["id_total"] == id_total
        assert row["sale_count"] == sale_count
        assert isinstance(amount_total, Decimal)
        assert abs(Decimal(str(row["amount_total"])) - amount_total) < Decimal("1e-9")
    assert expected[0][2] == Decimal("0.60")


def test_csv_types_are_detected_from_every_row(tmp_path):
    """A decimal after DuckDB's 20,480-row sample is not rounded: 30,000 rows of 1 and one of
    1.5 sum to 30001.5."""
    (tmp_path / "data").mkdir()
    lines = ["x"] + ["1"] * 30_000 + ["1.5"]
    (tmp_path / "data" / "values.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    config = DataSourceConfig(type="duckdb", files={"vals": "data/values.csv"})
    config._base_dir = tmp_path
    connector = connect(config)
    assert connector.execute("SELECT sum(x) AS s FROM vals").to_pylist() == [{"s": 30001.5}]
    connector.close()


def test_a_file_replaced_without_a_header_does_not_leak_its_first_row(tmp_path):
    """DuckDB's binder error would list the new first row as candidate column names."""
    conns = load_connections(_project(tmp_path, FILES))
    graph = compile_project(load_project(tmp_path / "semantic"))
    engine = Engine(graph, conns)
    service = SemanticService(engine, audit_path=tmp_path / "audit.jsonl")
    request = QueryRequest(metrics=["revenue"], dimensions=["customers.region"])
    assert service.query(request, NORTH)["rows"]
    (tmp_path / "data" / "customers.csv").write_text(
        "Ann,victim.person@secret.test\nBob,other.person@secret.test\n", encoding="utf-8"
    )
    with pytest.raises(ConnectorError) as info:
        service.query(request, NORTH)
    message = str(info.value)
    assert "does not match the columns of the file behind" in message
    assert "reconnect if the file changed" in message
    for value in ("Ann", "victim.person", "secret.test", "Candidate", str(tmp_path)):
        assert value not in message
    assert info.value.__cause__ is None and info.value.__suppress_context__
    engine.close()


def test_binder_errors_on_other_tables_keep_their_text(tmp_path):
    conns = load_connections(_project(tmp_path, {"customers": "data/customers.csv"}))
    connector = connect(conns.data_sources["files"])
    with pytest.raises(ConnectorError, match="nope"):
        connector.execute("SELECT nope FROM range(3)")
    connector.close()
