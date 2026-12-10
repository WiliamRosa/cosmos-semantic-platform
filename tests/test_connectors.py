"""The source's ``timeout_seconds`` on DuckDB and SQL Server (DEC-92): a query that runs longer
is stopped and refused with a clear error, and the connection keeps working afterwards."""

from __future__ import annotations

import os
import time
from types import SimpleNamespace

import pytest

from cosmos_semantic.connectors import (
    DataSourceConfig,
    _is_sqlserver_timeout,
    _sqlserver_query_timeout,
    connect,
    ensure_read_only,
)
from cosmos_semantic.errors import ConnectorError

# Ten billion rows: minutes of work on any machine, so one second always runs out first.
SLOW_DUCKDB = "SELECT sum(a.range * b.range) AS s FROM range(100000) a, range(100000) b"
# A triple cross join of the system catalog: billions of rows, and a single SELECT (the
# connectors refuse WAITFOR, which is not a query). The filter makes SQL Server visit every
# row: a bare COUNT_BIG(*) of a cross join is answered from the row counts in a tenth of a
# second, which is why an unfiltered version of this query never reached the timeout.
SLOW_SQLSERVER = (
    "SELECT COUNT_BIG(*) AS n FROM sys.all_objects a "
    "CROSS JOIN sys.all_objects b CROSS JOIN sys.all_objects c "
    "WHERE (a.object_id ^ b.object_id ^ c.object_id) % 7 = 3"
)


@pytest.fixture
def duckdb_one_second():
    connector = connect(DataSourceConfig(type="duckdb", timeout_seconds=1))
    yield connector
    connector.close()


def test_duckdb_stops_a_query_at_the_timeout(duckdb_one_second):
    started = time.monotonic()
    with pytest.raises(ConnectorError, match="1-second timeout"):
        duckdb_one_second.execute(SLOW_DUCKDB)
    assert time.monotonic() - started < 10
    # The connection is not left interrupted: the next query runs.
    assert duckdb_one_second.execute("SELECT 42 AS answer").to_pylist() == [{"answer": 42}]


def test_duckdb_queries_within_the_timeout_are_not_touched(duckdb_one_second):
    for _ in range(3):
        table = duckdb_one_second.execute("SELECT count(*) AS n FROM range(1000)")
        assert table.to_pylist() == [{"n": 1000}]


class _SpyConnection:
    """Forwards to the DuckDB connection and records interrupts."""

    def __init__(self, con) -> None:
        self._con = con
        self.interrupts = 0

    def sql(self, sql):
        return self._con.sql(sql)

    def interrupt(self) -> None:
        self.interrupts += 1
        self._con.interrupt()

    def close(self) -> None:
        self._con.close()


def test_a_timer_firing_after_the_query_cannot_interrupt_a_later_one(monkeypatch):
    timers = []

    class CapturedTimer:
        def __init__(self, interval, function) -> None:
            self.function = function
            self.cancelled = False
            timers.append(self)

        def start(self) -> None:
            pass

        def cancel(self) -> None:
            self.cancelled = True

    monkeypatch.setattr("cosmos_semantic.connectors.threading.Timer", CapturedTimer)
    connector = connect(DataSourceConfig(type="duckdb", timeout_seconds=1))
    spy = _SpyConnection(connector.connection)
    connector._con = spy
    try:
        connector.execute("SELECT 1 AS x")
        (timer,) = timers
        assert timer.cancelled
        # The timer thread lost the race with the query's end and runs anyway.
        timer.function()
        assert spy.interrupts == 0
        assert connector.execute("SELECT 2 AS x").to_pylist() == [{"x": 2}]
    finally:
        connector.close()


def test_the_slow_sqlserver_query_is_a_single_select():
    ensure_read_only(SLOW_SQLSERVER, "tsql")


def _proxied(dbapi_connection):
    return SimpleNamespace(connection=SimpleNamespace(dbapi_connection=dbapi_connection))


def test_sqlserver_timeout_is_set_on_pymssql_and_pyodbc_connections():
    pymssql_like = SimpleNamespace(_conn=SimpleNamespace(query_timeout=0))
    _sqlserver_query_timeout(_proxied(pymssql_like), 7)
    assert pymssql_like._conn.query_timeout == 7

    pyodbc_like = SimpleNamespace(timeout=0)
    _sqlserver_query_timeout(_proxied(pyodbc_like), 7)
    assert pyodbc_like.timeout == 7


@pytest.mark.parametrize(
    "message",
    [
        "(20003, b'DB-Lib error message 20003, severity 6:\\nAdaptive Server connection timed out')",
        "('HYT00', '[HYT00] [Microsoft][ODBC Driver 18 for SQL Server]Query timeout expired (0)')",
    ],
)
def test_sqlserver_driver_timeouts_are_recognized(message):
    assert _is_sqlserver_timeout(SimpleNamespace(orig=Exception(message)))


def test_other_sqlserver_errors_are_not_timeouts():
    assert not _is_sqlserver_timeout(
        SimpleNamespace(orig=Exception("(208, b\"Invalid object name 'nope'.\")"))
    )


def test_sqlserver_stops_a_query_at_the_timeout():
    uri = os.environ.get("COSMOS_MSSQL_URI")
    if not uri:
        pytest.skip("set COSMOS_MSSQL_URI to run against SQL Server")
    connector = connect(DataSourceConfig(type="sqlserver", uri=uri, timeout_seconds=1))
    try:
        started = time.monotonic()
        with pytest.raises(ConnectorError, match="1-second timeout"):
            connector.execute(SLOW_SQLSERVER)
        assert time.monotonic() - started < 15
        # After a timeout the next query still gets a working connection.
        assert connector.execute("SELECT 42 AS answer").to_pylist() == [{"answer": 42}]
    finally:
        connector.close()
