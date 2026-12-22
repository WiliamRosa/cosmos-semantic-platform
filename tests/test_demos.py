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


class _NoExtension:
    """A DuckDB connection that fails the moment the tpch extension is asked for, as offline."""

    def __init__(self, con):
        self._con = con
        self.asked = False

    def execute(self, sql, *args):
        if "tpch" in sql.lower() and ("LOAD" in sql or "INSTALL" in sql):
            self.asked = True
            raise duckdb.IOException("Failed to download extension")
        return self._con.execute(sql, *args)


@pytest.fixture
def offline(monkeypatch):
    """A file-less DuckDB connector whose tpch extension cannot load; yields (connector, con)."""
    connector = connect(DataSourceConfig(type="duckdb"))
    wrapped = _NoExtension(connector.connection)
    monkeypatch.setattr(type(connector), "connection", property(lambda self: wrapped))
    try:
        yield connector, wrapped
    finally:
        connector.close()


def _user_orders(connector):
    """A user's own `orders` table whose columns all carry the TPC-H prefix."""
    connector.run_script("CREATE TABLE orders (o_orderkey INTEGER, o_totalprice DOUBLE)")
    connector.run_script("INSERT INTO orders VALUES (1, 9.5)")


def _load_or_skip(runner, args):
    result = runner.invoke(app, args)
    if result.exit_code != 0 and "tpch` extension" in result.output:
        if os.environ.get("COSMOS_REQUIRE_TPCH") == "1":
            pytest.fail(f"{result.output}; COSMOS_REQUIRE_TPCH=1 requires it")
        pytest.skip("DuckDB's tpch extension is not available (no network?)")
    return result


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


def test_user_table_with_tpch_columns_is_refused_before_the_extension(offline):
    """Security review of #236: a user's `orders` with TPC-H-like columns is not demo data.

    The refusal names every such table and comes before DuckDB is asked for the extension, so
    it holds offline too."""
    connector, con = offline
    _user_orders(connector)
    connector.run_script("CREATE TABLE customer (c_custkey INTEGER)")
    connector.run_script("CREATE VIEW nation AS SELECT 1 AS n_nationkey")
    with pytest.raises(CosmosError) as refused:
        demos.load_tpch(connector)
    message = str(refused.value)
    assert message.startswith("refusing to replace customer, nation, orders:")
    assert "--force" in message
    assert not con.asked
    rows = connector.execute("SELECT o_orderkey, o_totalprice FROM orders").to_pylist()
    assert rows == [{"o_orderkey": 1, "o_totalprice": 9.5}]


def test_force_and_own_output_get_past_the_refusal(offline):
    """With --force, or on tables an earlier load marked, loading goes on to the extension."""
    connector, con = offline
    _user_orders(connector)
    with pytest.raises(CosmosError, match="first run needs network access"):
        demos.load_tpch(connector, force=True)
    assert con.asked
    con.asked = False
    connector.run_script(f"COMMENT ON TABLE orders IS '{demos.MARKER}'")
    with pytest.raises(CosmosError, match="first run needs network access"):
        demos.load_tpch(connector)
    assert con.asked
    # Nothing was dropped: the extension failed before any table was touched.
    assert connector.execute("SELECT COUNT(*) AS n FROM orders").to_pylist() == [{"n": 1}]


def test_demo_data_tpch_refuses_a_user_table_unless_forced(tmp_path, monkeypatch):
    """Through the CLI: refused and untouched without --force; replaced by TPC-H with it."""
    write_starter(tmp_path, demo="tpch")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COSMOS_DUCKDB_PATH", raising=False)
    (tmp_path / "data").mkdir()
    path = tmp_path / "data" / "tpch.duckdb"
    con = duckdb.connect(str(path))
    con.execute("CREATE TABLE orders (o_orderkey INTEGER, o_totalprice DOUBLE)")
    con.execute("INSERT INTO orders VALUES (1, 9.5)")
    con.close()
    runner = CliRunner()

    refused = runner.invoke(app, ["demo-data", "--demo", "tpch"])
    assert refused.exit_code == 1
    assert "refusing to replace orders" in refused.output and "--force" in refused.output
    con = duckdb.connect(str(path))
    assert con.execute("SELECT * FROM orders").fetchall() == [(1, 9.5)]
    con.close()

    forced = _load_or_skip(runner, ["demo-data", "--demo", "tpch", "--force"])
    assert forced.exit_code == 0, forced.output
    con = duckdb.connect(str(path))
    try:
        assert con.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 15_000
        marked = con.execute(
            "SELECT COUNT(*) FROM duckdb_tables() WHERE comment = ?", [demos.MARKER]
        ).fetchone()[0]
        assert marked == len(demos.TPCH_TABLES)
    finally:
        con.close()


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
    loaded = _load_or_skip(runner, ["demo-data", "--demo", "tpch"])
    assert loaded.exit_code == 0, loaded.output
    assert "lineitem=" in loaded.output and (tmp_path / "data" / "tpch.duckdb").exists()

    # Loading again replaces the TPC-H tables it made, without --force.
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


# DEC-140: `cosmos serve --demo ecommerce|tpch`, a working console in one command.


@pytest.fixture
def served(monkeypatch, tmp_path):
    """Runs in an empty folder with no identity settings and uvicorn replaced by a recorder, so
    `cosmos serve` returns instead of serving; yields the list of uvicorn.run keyword calls."""
    import uvicorn

    for name in (
        "COSMOS_OIDC_ISSUER",
        "COSMOS_OIDC_AUDIENCE",
        "COSMOS_OIDC_CONSOLE_CLIENT_ID",
        "COSMOS_DEV_API_KEYS",
    ):
        monkeypatch.delenv(name, raising=False)
    # `serve --demo` points COSMOS_DUCKDB_PATH at the demo's file; restore it after the test.
    monkeypatch.setenv("COSMOS_DUCKDB_PATH", str(tmp_path / "elsewhere.duckdb"))
    monkeypatch.chdir(tmp_path)
    calls = _Calls()

    def run(app, **kw):
        calls.append(kw)
        calls.apps.append(app)

    monkeypatch.setattr(uvicorn, "run", run)
    return calls


class _Calls(list):
    """The keyword arguments of each uvicorn.run call; `apps` holds the apps it was given."""

    def __init__(self):
        super().__init__()
        self.apps = []


def _snapshot(folder):
    return {p: p.stat().st_mtime_ns for p in sorted(folder.rglob("*"))}


def test_serve_demo_creates_the_folder_and_serves_on_loopback(served, tmp_path):
    result = CliRunner().invoke(app, ["serve", "--demo", "ecommerce"])
    assert result.exit_code == 0, result.output
    folder = tmp_path / "cosmos-demo"
    assert (folder / "semantic").is_dir() and (folder / "connections.yml").is_file()
    data = folder / "data" / "ecommerce.duckdb"
    assert data.is_file()
    assert not (tmp_path / "elsewhere.duckdb").exists()
    with duckdb.connect(str(data), read_only=True) as con:
        assert con.execute("SELECT count(*) FROM public.customers").fetchone()[0] == 2_000
    assert served == [{"host": "127.0.0.1", "port": 8080}]
    assert "http://127.0.0.1:8080/console" in result.output
    assert "development mode: calls without credentials are accepted" in result.output


def test_serve_demo_reuses_an_existing_demo_and_writes_nothing(served, tmp_path):
    runner = CliRunner()
    assert runner.invoke(app, ["serve", "--demo", "ecommerce"]).exit_code == 0
    folder = tmp_path / "cosmos-demo"
    before = _snapshot(folder)
    result = runner.invoke(app, ["serve", "--demo", "ecommerce", "--port", "9000"])
    assert result.exit_code == 0, result.output
    assert "reusing the ecommerce demo" in result.output and "created" not in result.output
    assert _snapshot(folder) == before
    assert served[-1] == {"host": "127.0.0.1", "port": 9000}


def test_serve_demo_tpch_loads_through_demo_data(served, tmp_path, monkeypatch):
    loads = []

    def fake_load(connector, scale_factor=demos.DEFAULT_SCALE_FACTOR, *, force=False):
        loads.append((connector.config.path, scale_factor, force))
        connector.run_script("CREATE TABLE region AS SELECT 0 AS r_regionkey")
        return {"region": 1}

    monkeypatch.setattr(demos, "load_tpch", fake_load)
    result = CliRunner().invoke(app, ["serve", "--demo", "tpch"])
    assert result.exit_code == 0, result.output
    data = tmp_path / "cosmos-demo" / "data" / "tpch.duckdb"
    assert loads == [(str(data.resolve()), 0.01, False)] and data.is_file()
    assert (tmp_path / "cosmos-demo" / "semantic" / "tpch.yml").is_file()
    assert served == [{"host": "127.0.0.1", "port": 8080}]


def test_serve_demo_finishes_a_demo_whose_data_load_failed(served, tmp_path):
    # An earlier run wrote the project and stopped before the data (TPC-H offline, say).
    write_starter(tmp_path / "cosmos-demo")
    result = CliRunner().invoke(app, ["serve", "--demo", "ecommerce"])
    assert result.exit_code == 0, result.output
    assert (tmp_path / "cosmos-demo" / "data" / "ecommerce.duckdb").is_file()


def test_serve_demo_refuses_a_folder_that_is_not_a_demo(served, tmp_path):
    folder = tmp_path / "cosmos-demo"
    folder.mkdir()
    (folder / "notes.txt").write_text("mine", encoding="utf-8")
    before = _snapshot(folder)
    result = CliRunner().invoke(app, ["serve", "--demo", "ecommerce"])
    assert result.exit_code == 1
    assert "is not a Cosmos ecommerce demo project" in result.output
    assert _snapshot(folder) == before and served == []


def test_serve_demo_refuses_the_other_demo_folder(served, tmp_path):
    write_starter(tmp_path / "cosmos-demo", demo="tpch")
    before = _snapshot(tmp_path / "cosmos-demo")
    result = CliRunner().invoke(app, ["serve", "--demo", "ecommerce"])
    assert result.exit_code == 1 and "holds the tpch demo" in result.output
    assert _snapshot(tmp_path / "cosmos-demo") == before and served == []


def test_serve_demo_uses_an_empty_existing_folder(served, tmp_path):
    (tmp_path / "cosmos-demo").mkdir()
    result = CliRunner().invoke(app, ["serve", "--demo", "ecommerce"])
    assert result.exit_code == 0, result.output
    assert (tmp_path / "cosmos-demo" / "connections.yml").is_file()


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.10", "localhost"])
def test_serve_demo_never_binds_beyond_loopback(served, tmp_path, host):
    result = CliRunner().invoke(app, ["serve", "--demo", "ecommerce", "--host", host])
    assert result.exit_code == 1
    assert "listens on 127.0.0.1 only" in result.output
    assert served == [] and not (tmp_path / "cosmos-demo").exists()


def test_serve_demo_refuses_an_unknown_demo(served, tmp_path):
    result = CliRunner().invoke(app, ["serve", "--demo", "saas"])
    assert result.exit_code == 1 and "unknown demo `saas`" in result.output
    assert served == [] and not (tmp_path / "cosmos-demo").exists()


def test_serve_without_demo_is_unchanged(served, tmp_path):
    # No project, no demo folder: `serve` fails on the missing model as before.
    result = CliRunner().invoke(app, ["serve", "--allow-anonymous", "--host", "0.0.0.0"])
    assert result.exit_code != 0 and served == []
    assert not (tmp_path / "cosmos-demo").exists()
    write_starter(tmp_path)
    result = CliRunner().invoke(app, ["serve", "--allow-anonymous", "--host", "0.0.0.0"])
    assert result.exit_code == 0, result.output
    assert served == [{"host": "0.0.0.0", "port": 8080}]
    assert not (tmp_path / "cosmos-demo").exists()


def _get(app, host, path="/v1/members"):
    from fastapi.testclient import TestClient

    # No lifespan (`with`): the MCP session manager may start only once per app.
    return TestClient(app).get(path, headers={"host": host})


def test_serve_demo_answers_loopback_host_names_only(served):
    # DNS rebinding: a page on evil.example whose name resolves to 127.0.0.1 sends its own Host.
    assert CliRunner().invoke(app, ["serve", "--demo", "ecommerce"]).exit_code == 0
    api = served.apps[0]
    for host in ("127.0.0.1:8080", "localhost:8080", "127.0.0.1", "localhost"):
        assert _get(api, host).status_code == 200, host
    for host in ("evil.example", "evil.example:8080", "127.0.0.1.evil.example", "0.0.0.0:8080"):
        assert _get(api, host).status_code == 400, host
        assert _get(api, host, "/console").status_code == 400, host


def test_anonymous_loopback_serve_checks_the_host_too(served, tmp_path):
    write_starter(tmp_path)
    runner = CliRunner()
    assert runner.invoke(app, ["serve", "--allow-anonymous"]).exit_code == 0
    assert _get(served.apps[-1], "localhost:8080").status_code == 200
    assert _get(served.apps[-1], "evil.example").status_code == 400
    assert runner.invoke(app, ["serve", "--allow-anonymous", "--host", "localhost"]).exit_code == 0
    assert served[-1]["host"] == "localhost"
    assert _get(served.apps[-1], "localhost:8080").status_code == 200
    assert _get(served.apps[-1], "evil.example").status_code == 400
    # Bound elsewhere on purpose, the server keeps answering any Host, as before.
    assert runner.invoke(app, ["serve", "--allow-anonymous", "--host", "0.0.0.0"]).exit_code == 0
    assert _get(served.apps[-1], "evil.example").status_code == 200


def test_serve_demo_refuses_an_edited_connections_file(served, tmp_path):
    folder = tmp_path / "cosmos-demo"
    write_starter(folder)
    elsewhere = tmp_path / "mine.duckdb"
    text = (folder / "connections.yml").read_text(encoding="utf-8")
    (folder / "connections.yml").write_text(
        text.replace("${COSMOS_DUCKDB_PATH:-data/ecommerce.duckdb}", str(elsewhere)),
        encoding="utf-8",
    )
    before = _snapshot(folder)
    result = CliRunner().invoke(app, ["serve", "--demo", "ecommerce"])
    assert result.exit_code == 1
    assert "is not the one `cosmos init --demo ecommerce` generates" in result.output
    assert _snapshot(folder) == before and served == [] and not elsewhere.exists()


@pytest.mark.parametrize(
    "link", ["cosmos-demo", "cosmos-demo/data", "cosmos-demo/data/ecommerce.duckdb"]
)
def test_serve_demo_refuses_symbolic_links(served, tmp_path, link):
    target = tmp_path / "target"
    target.mkdir()
    if link != "cosmos-demo":
        write_starter(tmp_path / "cosmos-demo")
        (tmp_path / "cosmos-demo" / "data").mkdir(exist_ok=True)
        if link.endswith(".duckdb"):
            target = target / "real.duckdb"
            target.write_bytes(b"")
        else:
            (tmp_path / "cosmos-demo" / "data").rmdir()
    try:
        (tmp_path / link).symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("symbolic links are not available here")
    result = CliRunner().invoke(app, ["serve", "--demo", "ecommerce"])
    assert result.exit_code == 1 and "is a symbolic link" in result.output
    assert served == [] and list(tmp_path.joinpath("target").iterdir()) in ([], [target])
    assert not target.is_file() or target.stat().st_size == 0


def test_serve_demo_refuses_a_dangling_symbolic_link(served, tmp_path):
    try:
        (tmp_path / "cosmos-demo").symlink_to(tmp_path / "gone", target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links are not available here")
    result = CliRunner().invoke(app, ["serve", "--demo", "ecommerce"])
    assert result.exit_code == 1 and "is a symbolic link" in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert not (tmp_path / "gone").exists() and served == []


@pytest.mark.parametrize("option", [["--model", "semantic"], ["-c", "connections.yml"]])
def test_serve_demo_takes_no_model_or_connections(served, tmp_path, option):
    result = CliRunner().invoke(app, ["serve", "--demo", "ecommerce", *option])
    assert result.exit_code == 1 and "takes no" in result.output
    assert served == [] and not (tmp_path / "cosmos-demo").exists()


def test_serve_demo_warns_when_identity_is_configured(served, tmp_path, monkeypatch):
    keys = tmp_path / "keys.yml"
    keys.write_text("keys: {k1: {subject: a@example.com, user: {region: Midwest}}}\n")
    monkeypatch.setenv("COSMOS_DEV_API_KEYS", str(keys))
    result = CliRunner().invoke(app, ["serve", "--demo", "ecommerce"])
    assert result.exit_code == 0, result.output
    assert "warning: COSMOS_DEV_API_KEYS set: --demo requires credentials" in result.output
    assert "calls without credentials are accepted" not in result.output
    # Fails closed: with identity configured, a call without credentials is refused.
    assert _get(served.apps[0], "127.0.0.1:8080").status_code == 401
