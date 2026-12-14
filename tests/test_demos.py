"""DEC-111, first slice: start on either bundled example without a database of your own.

`cosmos init --demo tpch` writes the TPC-H model, which ships inside the package as a copy of
examples/tpch/semantic/tpch.yml, and `cosmos demo-data --demo tpch` fills a DuckDB file with the
data of DuckDB's `tpch` extension, on which the TPC-H reference cases must still pass. Without
network access DuckDB cannot download the extension, and the loading test is skipped (or fails
with COSMOS_REQUIRE_TPCH=1), as in tests/test_tpch.py."""

from __future__ import annotations

import os

import duckdb
import pytest
import yaml
from typer.testing import CliRunner

from cosmos_semantic import demos
from cosmos_semantic.cli import app
from cosmos_semantic.compiler import compile_project
from cosmos_semantic.connectors import DataSourceConfig, connect, load_connections
from cosmos_semantic.errors import CosmosError
from cosmos_semantic.loader import load_project
from cosmos_semantic.reference import load_cases, run_case
from cosmos_semantic.starter import write_starter

from .conftest import TPCH


def test_packaged_tpch_model_is_the_example():
    assert demos.TPCH_MODEL.read_bytes() == (TPCH / "semantic" / "tpch.yml").read_bytes()


def test_tpch_starter_project_validates(tmp_path):
    written = write_starter(tmp_path, demo="tpch")
    assert {p.relative_to(tmp_path).as_posix() for p in written} == {
        "semantic/tpch.yml",
        "connections.yml",
        "dev-keys.yml",
    }
    graph = compile_project(load_project(tmp_path / "semantic"))
    assert {"promo_revenue_share", "discount_rate"} <= set(graph.metrics)
    first = (tmp_path / "semantic" / "tpch.yml").read_text(encoding="utf-8").splitlines()[0]
    assert first.startswith("# yaml-language-server: $schema=https://raw.githubusercontent.com/")
    config = yaml.safe_load((tmp_path / "connections.yml").read_text(encoding="utf-8"))
    assert config["data_sources"]["local"]["path"] == "${COSMOS_DUCKDB_PATH:-data/tpch.duckdb}"


def test_ecommerce_stays_the_default(tmp_path):
    write_starter(tmp_path)
    text = (tmp_path / "connections.yml").read_text(encoding="utf-8")
    assert "data/ecommerce.duckdb" in text and "{demo}" not in text


def test_unknown_demo_is_refused(tmp_path):
    with pytest.raises(CosmosError, match="unknown demo `saas`"):
        write_starter(tmp_path, demo="saas")
    result = CliRunner().invoke(app, ["init", str(tmp_path / "p"), "--demo", "saas"])
    assert result.exit_code == 1 and "unknown demo" in result.output
    assert not (tmp_path / "p").exists()


def test_init_tpch_prints_its_next_steps(tmp_path):
    result = CliRunner().invoke(app, ["init", str(tmp_path / "p"), "--demo", "tpch"])
    assert result.exit_code == 0, result.output
    assert "cosmos demo-data --demo tpch" in result.output


def test_tpch_data_needs_duckdb(tmp_path, monkeypatch):
    write_starter(tmp_path, demo="tpch")
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["demo-data", "--demo", "tpch", "--target", "parquet:out"])
    assert result.exit_code == 1 and "duckdb data source" in result.output
    connector = connect(DataSourceConfig(type="duckdb"))
    connector.config = DataSourceConfig(type="postgres", uri="postgresql://x")
    with pytest.raises(CosmosError, match="use a `duckdb` data source"):
        demos.load_tpch(connector)


def test_tpch_data_never_replaces_other_tables(tmp_path):
    """The e-commerce demo has an `orders` table: loading TPC-H beside it must not drop it."""
    connector = connect(DataSourceConfig(type="duckdb", path=str(tmp_path / "shop.duckdb")))
    try:
        connector.run_script("CREATE TABLE orders (order_id INTEGER, amount DOUBLE)")
        connector.run_script("INSERT INTO orders VALUES (1, 9.5)")
        with pytest.raises(CosmosError, match="refusing to replace orders"):
            demos.load_tpch(connector)
        assert connector.execute("SELECT COUNT(*) AS n FROM orders").to_pylist() == [{"n": 1}]
    finally:
        connector.close()


def test_scale_factor_is_bounded():
    connector = connect(DataSourceConfig(type="duckdb"))
    try:
        for bad in (0, -1, 11):
            with pytest.raises(CosmosError, match="--scale-factor"):
                demos.load_tpch(connector, bad)
    finally:
        connector.close()


def test_extension_failure_is_explained(monkeypatch):
    class Offline:
        def __init__(self, con):
            self._con = con

        def execute(self, sql, *args):
            if "tpch" in sql.lower() and ("LOAD" in sql or "INSTALL" in sql):
                raise duckdb.IOException("Failed to download extension")
            return self._con.execute(sql, *args)

    connector = connect(DataSourceConfig(type="duckdb"))
    real = connector.connection
    monkeypatch.setattr(type(connector), "connection", property(lambda self: Offline(real)))
    try:
        with pytest.raises(CosmosError, match="first run needs network access"):
            demos.load_tpch(connector)
    finally:
        connector.close()


def test_demo_data_tpch_loads_and_answers(tmp_path, monkeypatch):
    """End to end: init, load at a small scale factor, then the reference cases on that file."""
    write_starter(tmp_path, demo="tpch")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COSMOS_DUCKDB_PATH", raising=False)
    runner = CliRunner()
    loaded = runner.invoke(app, ["demo-data", "--demo", "tpch"])
    if loaded.exit_code != 0 and "tpch` extension" in loaded.output:
        if os.environ.get("COSMOS_REQUIRE_TPCH") == "1":
            pytest.fail(f"{loaded.output}; COSMOS_REQUIRE_TPCH=1 requires it")
        pytest.skip("DuckDB's tpch extension is not available (no network?)")
    assert loaded.exit_code == 0, loaded.output
    assert "lineitem=" in loaded.output and (tmp_path / "data" / "tpch.duckdb").exists()

    # Loading again replaces the TPC-H tables instead of failing.
    again = runner.invoke(app, ["demo-data", "--demo", "tpch"])
    assert again.exit_code == 0, again.output

    result = runner.invoke(app, ["query", "revenue", "--by", "region.name", "--json"])
    assert result.exit_code == 0, result.output
    assert '"region__name"' in result.output

    graph = compile_project(load_project(tmp_path / "semantic"))
    config = load_connections(tmp_path / "connections.yml").data_sources["local"]
    connector = connect(config)
    try:
        for case in load_cases(TPCH / "queries.yml"):
            outcome = run_case(case, graph, connector)
            assert outcome.status == "pass", f"{case.id}: {outcome.detail}"
    finally:
        connector.close()
