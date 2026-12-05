"""A failed connection or query never shows the source's password in its error text.

The drivers we use do not put the password in their errors today (checked below against a
closed port, which fails the same way before authentication as a wrong password fails after
it); ``redact_secrets`` keeps it that way if one ever does.
"""

from __future__ import annotations

import pyarrow as pa
import pytest

from cosmos_semantic import connectors
from cosmos_semantic.connectors import Connector, DataSourceConfig, connect, redact_secrets
from cosmos_semantic.errors import ConnectorError

PASSWORD = "Zq7:p@ss/w#rd%"
ENCODED = "Zq7%3Ap%40ss%2Fw%23rd%25"


def _config(**kwargs) -> DataSourceConfig:
    uri = f"postgresql://reader:{ENCODED}@127.0.0.1:1/sales?sslmode=require"
    return DataSourceConfig(**{"type": "postgres", "uri": uri, **kwargs})


def test_redact_secrets_covers_the_uri_and_options():
    config = _config(options={"password": "opt-secret-1", "access_token": "tok-secret-2"})
    text = f"failed {config.uri} with {PASSWORD}, opt-secret-1 and tok-secret-2"
    safe = redact_secrets(text, config)
    for secret in (PASSWORD, ENCODED, "opt-secret-1", "tok-secret-2"):
        assert secret not in safe
    assert "reader" in safe and "127.0.0.1" in safe


def test_redact_secrets_without_secrets_changes_nothing():
    config = DataSourceConfig(type="duckdb", path=":memory:")
    assert redact_secrets("anything at all", config) == "anything at all"


class _Leaky(Connector):
    def _run(self, sql: str, fetch_limit: int) -> pa.Table:
        raise RuntimeError(f"cannot reach {self.config.uri}")


def test_query_error_is_redacted_and_not_chained():
    with pytest.raises(ConnectorError) as info:
        _Leaky(_config()).execute("SELECT 1 AS x")
    assert ENCODED not in str(info.value) and PASSWORD not in str(info.value)
    assert info.value.__cause__ is None and info.value.__suppress_context__


def test_connect_error_is_redacted_and_not_chained(monkeypatch):
    def leaky(config):
        raise RuntimeError(f"login failed with password {PASSWORD}")

    monkeypatch.setattr(connectors, "_connect", leaky)
    with pytest.raises(ConnectorError) as info:
        connect(_config())
    assert PASSWORD not in str(info.value)
    assert info.value.__cause__ is None and info.value.__suppress_context__


def test_connect_error_without_secret_is_unchanged(monkeypatch):
    def failing(config):
        raise RuntimeError("host not found")

    monkeypatch.setattr(connectors, "_connect", failing)
    with pytest.raises(RuntimeError, match="host not found"):
        connect(_config())


def _error_text(config: DataSourceConfig) -> str:
    try:
        connect(config).execute("SELECT 1 AS x")
    except Exception as exc:  # noqa: BLE001 - whatever the driver raises
        parts, seen = [], exc
        while seen is not None:  # the whole chain, as a traceback would print it
            parts.append(f"{type(seen).__name__}: {seen}")
            seen = seen.__cause__ or seen.__context__
        return "\n".join(parts)
    pytest.fail("connecting to a closed port succeeded")


def test_postgres_driver_error_has_no_password():
    pytest.importorskip("adbc_driver_postgresql")
    text = _error_text(_config())
    assert PASSWORD not in text and ENCODED not in text


def test_sqlserver_driver_error_has_no_password():
    pytest.importorskip("pymssql")
    uri = f"mssql+pymssql://reader:{ENCODED}@127.0.0.1:1/sales?encryption=require&login_timeout=2"
    text = _error_text(DataSourceConfig(type="sqlserver", uri=uri))
    assert PASSWORD not in text and ENCODED not in text
