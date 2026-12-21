"""A connections file whose `default:` names no data source is refused when it is loaded, for
every command (from the semantic review of #248)."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from cosmos_semantic.cli import app
from cosmos_semantic.connectors import ConnectionsFile, DataSourceConfig, load_connections
from cosmos_semantic.engine import Engine
from cosmos_semantic.errors import ModelError

runner = CliRunner()

SECRET = "s3cr3t-Passw0rd"
MODEL = Path("examples/ecommerce/semantic")


def _write(tmp_path: Path, default: str | None) -> Path:
    lines = [
        "data_sources:",
        "  local:",
        "    type: duckdb",
        "    path: ':memory:'",
        "  warehouse:",
        "    type: postgres",
        "    uri: postgresql://reader:${COSMOS_TEST_PW}@db.example.com/sales",
    ]
    if default is not None:
        lines.insert(0, f"default: {default!r}")
    path = tmp_path / "connections.yml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def _password(monkeypatch):
    monkeypatch.setenv("COSMOS_TEST_PW", SECRET)


@pytest.mark.parametrize("default", ["missing", SECRET, ""])
def test_a_default_that_names_no_source_is_refused_without_the_value(tmp_path, default):
    with pytest.raises(ModelError) as info:
        load_connections(_write(tmp_path, default))
    message = str(info.value)
    assert "`default` names no data source" in message
    assert "local, warehouse" in message
    assert SECRET not in message
    if default:
        assert default not in message


@pytest.mark.parametrize("default", [None, "local", "warehouse"])
def test_a_default_that_names_a_source_or_none_loads(tmp_path, default):
    conns = load_connections(_write(tmp_path, default))
    assert conns.default == default
    assert set(conns.data_sources) == {"local", "warehouse"}


def test_the_model_refuses_it_when_built_in_code_too():
    with pytest.raises(ModelError, match="`default` names no data source"):
        ConnectionsFile(
            data_sources={"local": DataSourceConfig(type="duckdb", path=":memory:")},
            default="other",
        )


def test_the_engine_still_reads_the_only_source_without_default():
    conns = ConnectionsFile(
        data_sources={"local": DataSourceConfig(type="duckdb", path=":memory:")}
    )
    engine = Engine.from_paths(MODEL, conns)
    assert engine.config().type == "duckdb"


def test_cosmos_sql_reports_it_as_an_error_not_a_traceback(tmp_path):
    path = _write(tmp_path, "missing")
    result = runner.invoke(app, ["sql", "revenue", "-m", str(MODEL), "-c", str(path)])
    assert result.exit_code == 1
    assert "error: connections: `default` names no data source" in result.output
    assert SECRET not in result.output
    assert "missing" not in result.output
    assert not isinstance(result.exception, ModelError)


@pytest.mark.parametrize(
    "args",
    [
        ["reference", "-m", str(MODEL)],
        ["demo-data", "--target", "local"],
        ["demo-data", "--demo", "tpch", "--target", "local"],
    ],
)
def test_other_commands_report_it_cleanly_too(tmp_path, args):
    path = _write(tmp_path, "missing")
    result = runner.invoke(app, [*args, "-c", str(path)])
    assert result.exit_code == 1, result.output
    assert "error: connections: `default` names no data source" in result.output
    assert SECRET not in result.output
    assert "missing" not in result.output
    assert not isinstance(result.exception, ModelError)
