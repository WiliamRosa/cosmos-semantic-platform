"""Connectors: run read-only SQL and always return an Arrow table.

ADBC is the default path; SQLAlchemy is the fallback for sources without a mature ADBC driver
(ADR 0007). DuckDB serves development and tests without a server.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import tempfile
import threading
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Literal
from urllib.parse import unquote, urlsplit

import pyarrow as pa
import sqlglot
import yaml
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator
from sqlglot import exp

from cosmos_semantic.errors import ConnectorError, CosmosError, ModelError, QueryError

log = logging.getLogger(__name__)

_ENV_RE = re.compile(r"\$\{([A-Z_][A-Z0-9_]*)(?::-([^}]*))?\}")

DIALECTS = {
    "postgres": "postgres",
    "duckdb": "duckdb",
    "databricks": "databricks",
    "snowflake": "snowflake",
    "sqlserver": "tsql",
    "mysql": "mysql",
    "mariadb": "mysql",  # SQLGlot has no MariaDB dialect; the MySQL one covers what we generate
    "oracle": "oracle",
    "bigquery": "bigquery",
    "trino": "trino",
}


class CostRates(BaseModel):
    """Estimated cost of a query on a data source, for `cosmos usage`."""

    model_config = ConfigDict(extra="forbid")

    per_query: float = Field(0.0, ge=0)
    per_second: float = Field(0.0, ge=0, description="Per second of query duration.")
    per_1k_rows: float = Field(0.0, ge=0, description="Per 1,000 rows returned.")
    currency: str = "USD"


class DataSourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal[
        "postgres",
        "duckdb",
        "databricks",
        "snowflake",
        "sqlserver",
        "mysql",
        "mariadb",
        "oracle",
        "bigquery",
        "trino",
    ]
    driver: Literal["adbc", "sqlalchemy", "native"] | None = Field(
        None,
        description=(
            "Default: adbc for postgres, native for duckdb, databricks, snowflake, oracle, "
            "bigquery and trino, sqlalchemy for sqlserver, mysql and mariadb."
        ),
    )
    uri: str | None = None
    path: str | None = Field(None, description="DuckDB database file.")
    files: dict[str, str] = Field(
        {},
        description=(
            "DuckDB only: CSV and Parquet files to query as tables, by the table name the model "
            "reads (`orders` or `public.orders`), each a path relative to the connections file's "
            "folder, such as `data/orders.parquet`. Without `path`, the database is in memory."
        ),
    )
    options: dict[str, Any] = {}
    schema_map: dict[str, str] = Field(
        {},
        description="Per-source schema renames, such as `public: dbo`, without changing the model.",
    )
    max_rows: int = Field(10_000, ge=1)
    timeout_seconds: int = Field(30, ge=1)
    cost: CostRates | None = Field(None, description="Rates for the usage and cost report.")
    # The folder that relative `files` paths resolve against: the connections file's folder
    # when it was loaded from a file (`load_connections`), the working directory otherwise.
    _base_dir: Path | None = PrivateAttr(None)

    @model_validator(mode="after")
    def _files_are_duckdb_only(self) -> DataSourceConfig:
        # ModelError, not ValueError, as in ConnectionsFile: pydantic would echo the input.
        if self.files and self.type != "duckdb":
            raise ModelError(
                f"connections: `files` is only valid for `type: duckdb` (this source is "
                f"`{self.type}`)"
            )
        for table, raw in self.files.items():
            _check_file_entry(table, raw)
        return self

    @property
    def dialect(self) -> str:
        return DIALECTS[self.type]

    @property
    def base_dir(self) -> Path:
        return self._base_dir or Path.cwd()


class ConnectionsFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data_sources: dict[str, DataSourceConfig]
    default: str | None = None

    @model_validator(mode="after")
    def _default_names_a_source(self) -> ConnectionsFile:
        # A ModelError, not a ValueError: pydantic would wrap a ValueError with the input,
        # which holds the expanded connection settings. Never the value written either: a
        # misplaced line could hold a secret (as `cosmos validate --connections` reports it).
        if self.default is not None and self.default not in self.data_sources:
            raise ModelError(
                "connections: `default` names no data source (sources: "
                f"{', '.join(self.data_sources)})"
            )
        return self


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):

        def sub(m: re.Match[str]) -> str:
            name, default = m.group(1), m.group(2)
            if name in os.environ:
                return os.environ[name]
            if default is not None:
                return default
            raise ModelError(f"environment variable `{name}` is not set")

        return _ENV_RE.sub(sub, value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


_SECRET_OPTIONS = ("password", "access_token", "private_key_passphrase", "token")


def _secrets(config: DataSourceConfig) -> set[str]:
    """The secret values of a source: the password in its URI (as written and decoded) and
    password-like options."""
    found: set[str] = set()
    if config.uri:
        try:
            password = urlsplit(config.uri).password
        except ValueError:
            password = None
        if password:
            found |= {password, unquote(password)}
    for key in _SECRET_OPTIONS:
        value = config.options.get(key)
        if isinstance(value, str) and value:
            found.add(value)
    return found


def redact_secrets(text: str, config: DataSourceConfig) -> str:
    """Replaces every secret of the source in an error text with ``***``. No driver we use puts
    the password in its errors today; this keeps it that way if one ever does."""
    for secret in sorted(_secrets(config), key=len, reverse=True):
        text = text.replace(secret, "***")
    return text


def load_connections(path: str | Path) -> ConnectionsFile:
    with Path(path).open(encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    conns = ConnectionsFile.model_validate(_expand_env(raw))
    base = Path(path).resolve().parent
    for config in conns.data_sources.values():
        config._base_dir = base
    return conns


# A DuckDB `files` entry (DEC-161): a local CSV or Parquet file under the connections file's
# folder. No URL (DuckDB would read `https://` or `s3://` through httpfs), no glob (DuckDB
# expands `*`, `?`, `[...]` and `{a,b}` in a path), nothing outside the folder.
_FILE_TABLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")
_URL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_GLOB_CHARS = frozenset("*?[]{}")
FILE_SUFFIXES = (".csv", ".csv.gz", ".parquet")


def _has_file_suffix(name: str) -> bool:
    return name.lower().endswith(FILE_SUFFIXES)


def _check_file_entry(table: str, raw: str) -> None:
    """The checks of a `files` entry that need no file system: the table name, and a path that
    is no URL, no glob and a CSV or Parquet file. Raises ModelError."""
    if not _FILE_TABLE_RE.match(table):
        raise ModelError(
            f"connections: `files` table `{table}` must be a name or `schema.name` of letters, "
            "digits and underscores"
        )
    where = f"connections: `files.{table}`"
    if not raw or any(ord(c) < 32 or ord(c) == 127 for c in raw):
        raise ModelError(f"{where} is empty or holds a control character")
    if "://" in raw or _URL_RE.match(raw):
        raise ModelError(f"{where} is a URL; only local files are read")
    if _GLOB_CHARS & set(raw):
        raise ModelError(f"{where} holds a glob character (`*`, `?`, `[`, `]`, `{{`, `}}`)")
    if not _has_file_suffix(raw):
        raise ModelError(f"{where} must end in {', '.join(FILE_SUFFIXES)}")


def resolve_file(table: str, raw: str, base_dir: Path) -> Path:
    """The real path of a `files` entry, after `_check_file_entry`: ``base_dir / raw`` with every
    symlink resolved, which must be inside ``base_dir`` (itself resolved) and an existing file
    with a CSV or Parquet suffix, and with no glob or control character in its full path.
    Raises ConnectorError. The errors name the table only, never the path: it can hold the
    value of an environment variable."""
    try:
        _check_file_entry(table, raw)
    except ModelError as exc:
        raise ConnectorError(str(exc)) from None
    where = f"connections: `files.{table}`"
    try:
        base = base_dir.resolve(strict=True)
        real = (base / raw).resolve(strict=False)
        inside = real.is_relative_to(base)
        is_file = inside and real.is_file()
    except (OSError, RuntimeError, ValueError):
        # A path too long for the system, a symlink loop, a folder that is gone.
        raise ConnectorError(f"{where} cannot be resolved") from None
    if not inside:
        raise ConnectorError(f"{where} is outside the connections file's folder")
    if not is_file:
        raise ConnectorError(f"{where} does not exist or is not a file")
    if not _has_file_suffix(real.name):
        raise ConnectorError(f"{where} resolves to a file that is not CSV or Parquet")
    full = str(real)
    if _GLOB_CHARS & set(full) or any(ord(c) < 32 or ord(c) == 127 for c in full):
        # DuckDB would expand a glob anywhere in the path, the folders included.
        raise ConnectorError(
            f"{where} resolves to a path with a glob character (`*`, `?`, `[`, `]`, `{{`, `}}`) "
            "or a control character; rename the folder or the file"
        )
    return real


def _sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def ensure_read_only(sql: str, dialect: str) -> None:
    try:
        statements = sqlglot.parse(sql, read=dialect)
    except sqlglot.errors.ParseError as exc:
        raise ConnectorError(f"invalid SQL: {exc}") from exc
    except RecursionError:
        # The planner's SQL nests a request filter inside its CTEs, so a filter the expression
        # parser just accepted can still be too deep to parse again here. It is the request's
        # error, and nothing runs.
        raise QueryError("the query is nested too deeply to check; simplify its filters") from None
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise ConnectorError("only a single SELECT query is allowed")
    for node in statements[0].walk():
        if isinstance(
            node, exp.Insert | exp.Update | exp.Delete | exp.Merge | exp.Create | exp.Drop
        ):
            raise ConnectorError("only read access is allowed")


class Connector(ABC):
    def __init__(self, config: DataSourceConfig) -> None:
        self.config = config

    @property
    def dialect(self) -> str:
        return self.config.dialect

    def execute(self, sql: str, *, max_rows: int | None = None) -> pa.Table:
        ensure_read_only(sql, self.dialect)
        limit = max_rows or self.config.max_rows
        try:
            table = self._run(sql, limit + 1)
        except ConnectorError:
            raise
        except Exception as exc:  # driver errors vary per source
            text = f"{type(exc).__name__}: {exc}"
            safe = redact_secrets(text, self.config)
            if safe != text:
                # The driver's own exception holds the secret; do not chain it into tracebacks.
                raise ConnectorError(safe) from None
            raise ConnectorError(text) from exc
        if table.num_rows > limit:
            raise ConnectorError(
                f"the result exceeded the {limit}-row limit; use filters, fewer dimensions or `limit`"
            )
        return table

    def run_script(self, sql: str) -> None:
        """Runs setup DDL/DML (demo data). Never used for queries."""
        raise ConnectorError(f"{type(self).__name__} does not run scripts")

    @abstractmethod
    def _run(self, sql: str, fetch_limit: int) -> pa.Table: ...

    def close(self) -> None:  # noqa: B027
        pass


def _timeout_error(config: DataSourceConfig) -> ConnectorError:
    """The error of a query stopped at the source's timeout, for the sources whose driver
    reports it in a form of its own (DuckDB and SQL Server)."""
    return ConnectorError(
        f"the query ran longer than the source's {int(config.timeout_seconds)}-second timeout "
        "(`timeout_seconds`) and was stopped; use filters, fewer dimensions or a higher timeout"
    )


class DuckDBConnector(Connector):
    """DuckDB has no statement timeout setting: a timer interrupts the connection when a query
    runs longer than the source's timeout. The timer is cancelled when the query ends, and a
    timer that fires after that does nothing, so it cannot stop a later query. The interrupt
    stops whatever the connection is running, so it assumes one query at a time per connection."""

    def __init__(self, config: DataSourceConfig) -> None:
        super().__init__(config)
        import duckdb

        self._duckdb = duckdb
        self._temp_dir: str | None = None
        self._file_paths: dict[str, str] = {}
        if not config.files:
            self._con = duckdb.connect(config.path or ":memory:")
        else:
            files = {t: resolve_file(t, raw, config.base_dir) for t, raw in config.files.items()}
            # Never download an extension (httpfs, ...) to read a file.
            self._con = duckdb.connect(
                config.path or ":memory:",
                config={"autoinstall_known_extensions": False, "autoload_known_extensions": False},
            )
            try:
                self._create_file_views(files, in_memory=config.path in (None, ":memory:"))
            except Exception:
                self.close()
                raise
        self._interrupt_lock = threading.Lock()

    def _create_file_views(self, files: dict[str, Path], *, in_memory: bool) -> None:
        """A view per file (DEC-161), then the connection may read those files only: external
        access is off, with the files as the only allowed paths, and the setting is locked."""
        for table, real in files.items():
            parts = table.split(".")
            if not in_memory and len(parts) > 1:
                # On a database file the views are temporary (nothing is written to it), and
                # DuckDB's temporary catalog has no schemas.
                raise ConnectorError(
                    f"connections: `files` table `{table}` needs an in-memory database: on a "
                    "database file (`path`) name the table without a schema"
                )
            if in_memory and len(parts) > 1:
                self._con.execute(f'CREATE SCHEMA IF NOT EXISTS "{parts[0]}"')
            name = ".".join(f'"{p}"' for p in parts)
            if real.name.lower().endswith(".parquet"):
                reader = f"read_parquet({_sql_string(str(real))})"
            else:
                # Types are detected from every row, not a sample: a decimal after the first
                # 20,480 rows must not be read as an integer column and rounded.
                reader = f"read_csv({_sql_string(str(real))}, sample_size = -1)"
            temp = "" if in_memory else "TEMP "
            try:
                self._con.execute(f"CREATE {temp}VIEW {name} AS SELECT * FROM {reader}")
            except self._duckdb.Error as exc:
                # Never DuckDB's text: a CSV error quotes the line it read and the path.
                log.warning(
                    "could not read the file behind table %s (%s)", table, type(exc).__name__
                )
                raise ConnectorError(f"could not read the file behind table `{table}`") from None
            self._file_paths[table] = str(real)
        allowed = ", ".join(_sql_string(str(p)) for p in files.values())
        self._con.execute(f"SET allowed_paths = [{allowed}]")
        # A private folder for DuckDB's spill files, so the default (`.tmp` in the working
        # directory) is not used; spilling needs no allowed directory with external access off.
        self._temp_dir = tempfile.mkdtemp(prefix="cosmos-duckdb-")
        self._con.execute(f"SET temp_directory = {_sql_string(self._temp_dir)}")
        self._con.execute("SET enable_external_access = false")
        self._con.execute("SET lock_configuration = true")

    @property
    def connection(self):
        return self._con

    def _run(self, sql: str, fetch_limit: int) -> pa.Table:
        state = {"running": True, "interrupted": False}

        def interrupt() -> None:
            with self._interrupt_lock:
                if state["running"]:
                    state["interrupted"] = True
                    self._con.interrupt()

        timer = threading.Timer(self.config.timeout_seconds, interrupt)
        timer.daemon = True
        timer.start()
        try:
            relation = self._con.sql(sql)
            batch = min(fetch_limit, 100_000)
            if hasattr(relation, "to_arrow_reader"):
                reader = relation.to_arrow_reader(batch)
            else:
                reader = relation.fetch_arrow_reader(batch)
            return _read_limited(reader, fetch_limit)
        except self._duckdb.InterruptException:
            if state["interrupted"]:
                raise _timeout_error(self.config) from None
            raise
        except self._duckdb.BinderException as exc:
            # A file replaced after connect (by one without a header, say) makes DuckDB list
            # its first row as candidate column names: name the table only (DEC-161). The
            # file's columns reach the query through its view only, so a query that reads no
            # `files` table keeps DuckDB's message (its candidates are other tables' columns).
            tables = self._query_file_tables(sql) if self._file_paths else []
            if not tables:
                raise
            log.warning("binder error on the files behind %s (%s)", tables, type(exc).__name__)
            noun = "table" if len(tables) == 1 else "tables"
            raise ConnectorError(
                f"the query does not match the columns of the file behind {noun} "
                f"{', '.join(f'`{t}`' for t in tables)}; reconnect if the file changed"
            ) from None
        except (
            self._duckdb.DataError,
            self._duckdb.InvalidInputException,
            self._duckdb.IOException,
        ) as exc:
            if not self._file_paths:
                raise
            # A conversion or CSV error quotes the file's rows (even rows a filter excludes)
            # and its path: name the table only (DEC-161).
            tables = self._file_tables(sql, str(exc))
            log.warning("could not read the files behind %s (%s)", tables, type(exc).__name__)
            noun = "table" if len(tables) == 1 else "tables"
            raise ConnectorError(
                f"could not read the file behind {noun} {', '.join(f'`{t}`' for t in tables)}: "
                "a value does not convert to its column's type, or the file is malformed"
            ) from None
        finally:
            with self._interrupt_lock:
                state["running"] = False
            timer.cancel()

    def _file_tables(self, sql: str, error: str) -> list[str]:
        """The `files` tables an error is about: those whose path it names, else those the
        query reads, else all of them."""
        named = [t for t, p in self._file_paths.items() if p in error]
        return named or self._query_file_tables(sql) or list(self._file_paths)

    def _query_file_tables(self, sql: str) -> list[str]:
        """The `files` tables the query reads, by name."""
        with contextlib.suppress(Exception):
            read = {
                ".".join(part for part in (table.db, table.name) if part).lower()
                for table in sqlglot.parse_one(sql, read="duckdb").find_all(exp.Table)
            }
            return [t for t in self._file_paths if t.lower() in read]
        return []

    def run_script(self, sql: str) -> None:
        self._con.execute(sql)

    def close(self) -> None:
        self._con.close()
        if self._temp_dir:
            shutil.rmtree(self._temp_dir, ignore_errors=True)
            self._temp_dir = None


class ADBCPostgresConnector(Connector):
    def __init__(self, config: DataSourceConfig) -> None:
        super().__init__(config)
        import adbc_driver_manager.dbapi as dbapi
        import adbc_driver_postgresql

        if not config.uri:
            raise ModelError("a postgres source needs `uri`")
        driver = _loadable_path(adbc_driver_postgresql._driver_path())
        self._con = dbapi.connect(driver=driver, db_kwargs={"uri": config.uri})

    @property
    def connection(self):
        return self._con

    def _run(self, sql: str, fetch_limit: int) -> pa.Table:
        try:
            with self._con.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute(
                    f"SET LOCAL statement_timeout = {int(self.config.timeout_seconds) * 1000}"
                )
                cur.execute(sql)
                return _postgres_numeric(_read_limited(cur.fetch_record_batch(), fetch_limit))
        finally:
            self._con.rollback()

    def run_script(self, sql: str) -> None:
        with self._con.cursor() as cur:
            cur.execute(sql)
        self._con.commit()

    def close(self) -> None:
        self._con.close()


class DatabricksConnector(Connector):
    """Databricks SQL warehouse; the official connector fetches results as Arrow (CloudFetch)."""

    def __init__(self, config: DataSourceConfig) -> None:
        super().__init__(config)
        from databricks import sql as dbsql

        opts = {k: v for k, v in config.options.items() if v not in (None, "")}
        auth: dict[str, Any] = {}
        if opts.get("access_token"):
            auth["access_token"] = opts["access_token"]
        elif opts.get("profile"):
            # Databricks CLI profile (OAuth): `databricks auth login --profile <name>`.
            from databricks.sdk.core import Config

            sdk_config = Config(profile=opts["profile"])
            opts.setdefault("server_hostname", sdk_config.hostname)
            auth["credentials_provider"] = lambda: sdk_config.authenticate
        else:
            raise ModelError("a databricks source needs options.access_token or options.profile")
        missing = [k for k in ("server_hostname", "http_path") if not opts.get(k)]
        if missing:
            raise ModelError(f"a databricks source needs options: {', '.join(missing)}")
        self._con = dbsql.connect(
            server_hostname=opts["server_hostname"],
            http_path=opts["http_path"],
            catalog=opts.get("catalog"),
            schema=opts.get("schema"),
            **auth,
        )

    def _run(self, sql: str, fetch_limit: int) -> pa.Table:
        with self._con.cursor() as cur:
            cur.execute(sql)
            return cur.fetchmany_arrow(fetch_limit)

    def run_script(self, sql: str) -> None:
        with self._con.cursor() as cur:
            for statement in sqlglot.transpile(sql, read="databricks", write="databricks"):
                cur.execute(statement)

    def close(self) -> None:
        self._con.close()


class SnowflakeConnector(Connector):
    """Snowflake warehouse; the official connector fetches results as Arrow.

    Authentication is whatever ``snowflake.connector.connect`` accepts in ``options``: a key pair
    (``private_key_file``), a named connection from ``~/.snowflake/connections.toml``
    (``connection_name``), an ``authenticator`` such as ``externalbrowser``, or a password.
    """

    # Session settings that make results match the other databases: weeks start on Monday and
    # week numbers are ISO; a query never runs longer than the source's timeout.
    _SESSION = {"WEEK_START": 1, "WEEK_OF_YEAR_POLICY": 1}

    def __init__(self, config: DataSourceConfig) -> None:
        super().__init__(config)
        import snowflake.connector

        opts = {k: v for k, v in config.options.items() if v not in (None, "")}
        if not opts.get("connection_name"):
            missing = [k for k in ("account", "user") if not opts.get(k)]
            if missing:
                raise ModelError(
                    f"a snowflake source needs options: {', '.join(missing)} "
                    "(or options.connection_name)"
                )
        if opts.get("private_key_file"):
            opts["private_key_file"] = os.path.expanduser(opts["private_key_file"])
        session = {
            **self._SESSION,
            "STATEMENT_TIMEOUT_IN_SECONDS": int(config.timeout_seconds),
            **opts.pop("session_parameters", {}),
        }
        self._con = snowflake.connector.connect(session_parameters=session, **opts)

    def _run(self, sql: str, fetch_limit: int) -> pa.Table:
        with self._con.cursor() as cur:
            cur.execute(sql)
            batches, count = [], 0
            for batch in cur.fetch_arrow_batches():
                batches.append(batch)
                count += batch.num_rows
                if count >= fetch_limit:
                    break
            if batches:
                table = pa.concat_tables(batches).slice(0, fetch_limit)
            else:
                table = _empty_table([d.name for d in cur.description or []])
        return _fold_upper_names(table)

    def run_script(self, sql: str) -> None:
        with self._con.cursor() as cur:
            for statement in sqlglot.transpile(sql, read="snowflake", write="snowflake"):
                cur.execute(statement)

    def close(self) -> None:
        self._con.close()


def _set_options(config: DataSourceConfig) -> dict[str, Any]:
    """The options with a value: an unset ``${VAR:-}`` counts as absent."""
    return {k: v for k, v in config.options.items() if v not in (None, "")}


def source_warnings(conns: ConnectionsFile) -> list[str]:
    """Settings that work but are risky, for ``cosmos check`` to print."""
    warnings = []
    for name, config in conns.data_sources.items():
        if config.type != "bigquery":
            continue
        opts = _set_options(config)
        if not opts.get("api_endpoint") and not opts.get("maximum_bytes_billed"):
            warnings.append(
                f"data source {name!r} (bigquery) has no options.maximum_bytes_billed: "
                "a query can scan, and bill, any amount of data"
            )
    return warnings


class BigQueryConnector(Connector):
    """Google BigQuery through the official client; results come back as Arrow.

    ``options``: ``project`` (required), ``location``, ``credentials_file`` (a service account
    key; without it the client uses Application Default Credentials, as after
    ``gcloud auth application-default login``), ``maximum_bytes_billed`` (a query that would
    scan more fails instead of running) and ``api_endpoint`` (an emulator, for tests, which
    connects with anonymous credentials; a source that sets it with ``credentials_file`` is
    refused). The model's schemas are BigQuery datasets: map them with ``schema_map``, such as
    ``public: cosmos_demo``.
    """

    def __init__(self, config: DataSourceConfig) -> None:
        super().__init__(config)
        from google.cloud import bigquery

        opts = _set_options(config)
        if not opts.get("project"):
            raise ModelError("a bigquery source needs options.project")
        unknown = set(opts) - {
            "project",
            "location",
            "credentials_file",
            "maximum_bytes_billed",
            "api_endpoint",
        }
        if unknown:
            raise ModelError(f"unknown bigquery options: {', '.join(sorted(unknown))}")
        if opts.get("api_endpoint") and opts.get("credentials_file"):
            # The endpoint would win with anonymous credentials, and the key would be ignored
            # without a word: a source meant for BigQuery could talk to whatever answers there.
            raise ModelError(
                "a bigquery source sets both options.api_endpoint and options.credentials_file: "
                "api_endpoint is only for the emulator, which takes no credentials; unset one"
            )
        kwargs: dict[str, Any] = {"project": opts["project"], "location": opts.get("location")}
        if opts.get("api_endpoint"):
            from google.api_core.client_options import ClientOptions
            from google.auth.credentials import AnonymousCredentials

            kwargs["client_options"] = ClientOptions(api_endpoint=opts["api_endpoint"])
            kwargs["credentials"] = AnonymousCredentials()
        elif opts.get("credentials_file"):
            from google.oauth2 import service_account

            kwargs["credentials"] = service_account.Credentials.from_service_account_file(
                os.path.expanduser(opts["credentials_file"])
            )
        self._bigquery = bigquery
        self._client = bigquery.Client(**kwargs)
        self._max_bytes = opts.get("maximum_bytes_billed")
        self.emulated = bool(opts.get("api_endpoint"))

    @property
    def client(self):
        return self._client

    def _query(self, sql: str):
        """Starts a query job. The client's default retries wait up to ten minutes; a query here
        gives up after the source's timeout, and a failed job is not run again."""
        config = self._bigquery.QueryJobConfig(
            job_timeout_ms=int(self.config.timeout_seconds) * 1000
        )
        if self._max_bytes:
            config.maximum_bytes_billed = int(self._max_bytes)
        retry = self._bigquery.DEFAULT_RETRY.with_timeout(self.config.timeout_seconds)
        job = self._client.query(sql, job_config=config, retry=retry, job_retry=None)
        return job, retry

    def _run(self, sql: str, fetch_limit: int) -> pa.Table:
        job, retry = self._query(sql)
        rows = job.result(timeout=self.config.timeout_seconds, retry=retry, max_results=fetch_limit)
        return rows.to_arrow(create_bqstorage_client=False).slice(0, fetch_limit)

    def run_script(self, sql: str) -> None:
        for statement in sqlglot.transpile(sql, read="bigquery", write="bigquery"):
            job, retry = self._query(statement)
            job.result(timeout=self.config.timeout_seconds, retry=retry)

    def close(self) -> None:
        self._client.close()


class TrinoConnector(Connector):
    """Trino and Starburst through the official ``trino`` client.

    ``uri``: ``trino://user@host:port/catalog`` (plain HTTP, as in the local container) or
    ``trino://user:password@host:443/catalog?http_scheme=https``. ``options`` set or override
    its parts: ``host``, ``port``, ``user``, ``password`` (basic authentication, over HTTPS
    only), ``access_token`` (a JWT), ``catalog``, ``http_scheme``, ``verify`` (TLS
    verification, or a CA bundle path), ``roles``, ``source`` and ``session_properties``. The
    model's schemas are schemas of the catalog: map them with ``schema_map``, such as
    ``public: cosmos``. A query stops after the source's timeout (``query_max_run_time``).
    """

    _OPTIONS = {
        "host",
        "port",
        "user",
        "password",
        "access_token",
        "catalog",
        "http_scheme",
        "verify",
        "roles",
        "source",
        "session_properties",
    }

    def __init__(self, config: DataSourceConfig) -> None:
        super().__init__(config)
        import trino.auth
        import trino.dbapi

        opts = {**_trino_uri_options(config.uri)}
        opts.update({k: v for k, v in config.options.items() if v not in (None, "")})
        unknown = set(opts) - self._OPTIONS
        if unknown:
            raise ModelError(f"unknown trino options: {', '.join(sorted(unknown))}")
        missing = [k for k in ("host", "user", "catalog") if not opts.get(k)]
        if missing:
            raise ModelError(f"a trino source needs {', '.join(missing)} (in `uri` or options)")
        auth = None
        if opts.get("access_token"):
            auth = trino.auth.JWTAuthentication(opts["access_token"])
        elif opts.get("password"):
            auth = trino.auth.BasicAuthentication(opts["user"], opts["password"])
        session = dict(opts.get("session_properties") or {})
        if "query_max_run_time" in session:
            raise ModelError(
                "trino session_properties cannot set query_max_run_time; "
                "use the source's timeout_seconds"
            )
        session["query_max_run_time"] = f"{int(config.timeout_seconds)}s"
        verify = _trino_verify(opts.get("verify", True))
        if verify is False:
            log.warning("trino source: TLS certificate verification is disabled (verify: false)")
        kwargs: dict[str, Any] = {
            "host": opts["host"],
            "user": opts["user"],
            "catalog": opts["catalog"],
            "session_properties": session,
            "verify": verify,
            "source": opts.get("source", "cosmos-semantic"),
        }
        for key in ("port", "http_scheme", "roles"):
            if opts.get(key):
                kwargs[key] = int(opts[key]) if key == "port" else opts[key]
        if auth is not None:
            kwargs["auth"] = auth
        self._con = trino.dbapi.connect(**kwargs)

    @property
    def connection(self):
        return self._con

    def _run(self, sql: str, fetch_limit: int) -> pa.Table:
        cur = self._con.cursor()
        try:
            cur.execute(sql)
            rows = cur.fetchmany(fetch_limit)
            names = _unique_names([d[0] for d in cur.description or []])
        finally:
            cur.close()  # cancels the query when rows past the limit are left on the server
        if not rows:
            return _empty_table(names)
        return pa.table({n: [r[i] for r in rows] for i, n in enumerate(names)})

    def run_script(self, sql: str) -> None:
        cur = self._con.cursor()
        try:
            for statement in sqlglot.transpile(sql, read="trino", write="trino"):
                cur.execute(statement)
                cur.fetchall()  # a statement runs to the end only while its results are read
        finally:
            cur.close()

    def close(self) -> None:
        self._con.close()


def _trino_uri_options(uri: str | None) -> dict[str, Any]:
    """``trino://user[:password]@host[:port]/catalog[?http_scheme=https]`` -> options."""
    if not uri:
        return {}
    from urllib.parse import parse_qsl, unquote, urlsplit

    parts = urlsplit(uri)
    if parts.scheme != "trino":
        raise ModelError("a trino `uri` starts with trino://")
    query = dict(parse_qsl(parts.query))
    unknown = set(query) - {"http_scheme", "verify", "source"}
    if unknown:
        raise ModelError(f"unknown trino uri parameters: {', '.join(sorted(unknown))}")
    out: dict[str, Any] = {
        "host": parts.hostname,
        "port": parts.port,
        "user": unquote(parts.username) if parts.username else None,
        "password": unquote(parts.password) if parts.password else None,
        "catalog": parts.path.strip("/").split("/")[0] or None,
        **query,
    }
    return {k: v for k, v in out.items() if v not in (None, "")}


def _trino_verify(value: Any) -> bool | str:
    """``verify`` from YAML or a URI: a boolean, or the path of a CA bundle."""
    if isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"
    if isinstance(value, str):
        return os.path.expanduser(value)
    return bool(value)


class OracleConnector(Connector):
    """Oracle Database through python-oracledb in thin mode: pure Python, no Instant Client.

    ``options`` go to ``oracledb.connect``: ``user``, ``password`` and ``dsn``
    (``host:port/service`` or a TNS alias). Wallet options (``config_dir``, ``wallet_location``,
    ``wallet_password``) pass through as well, but only Oracle Database Free is tested.
    """

    # Session settings that make literals and sorting behave like the other databases.
    _SESSION = (
        "ALTER SESSION SET NLS_DATE_FORMAT = 'YYYY-MM-DD HH24:MI:SS' "
        "NLS_TIMESTAMP_FORMAT = 'YYYY-MM-DD HH24:MI:SS.FF' "
        "NLS_NUMERIC_CHARACTERS = '.,' NLS_SORT = BINARY NLS_COMP = BINARY"
    )

    def __init__(self, config: DataSourceConfig) -> None:
        super().__init__(config)
        import oracledb

        opts = {k: v for k, v in config.options.items() if v not in (None, "")}
        missing = [k for k in ("user", "dsn") if not opts.get(k)]
        if missing:
            raise ModelError(f"an oracle source needs options: {', '.join(missing)}")
        for key in ("config_dir", "wallet_location"):
            if opts.get(key):
                opts[key] = os.path.expanduser(opts[key])
        self._con = oracledb.connect(**opts)
        self._con.call_timeout = int(config.timeout_seconds) * 1000
        with self._con.cursor() as cur:
            cur.execute(self._SESSION)

    @property
    def connection(self):
        return self._con

    def _run(self, sql: str, fetch_limit: int) -> pa.Table:
        with self._con.cursor() as cur:
            cur.arraysize = min(fetch_limit, 10_000)
            cur.execute(sql)
            names = _unique_names([d[0] for d in cur.description or []])
            rows = cur.fetchmany(fetch_limit)
        if not rows:
            return _fold_upper_names(_empty_table(names))
        return _fold_upper_names(
            pa.table({n: [_oracle_value(r[i]) for r in rows] for i, n in enumerate(names)})
        )

    def run_script(self, sql: str) -> None:
        with self._con.cursor() as cur:
            cur.execute(sql)
        self._con.commit()

    def close(self) -> None:
        self._con.close()


def _oracle_value(value: Any) -> Any:
    """LOBs arrive as handles; read them so Arrow sees plain values."""
    if hasattr(value, "read"):
        return value.read()
    return value


def _fold_upper_names(table: pa.Table) -> pa.Table:
    """Snowflake and Oracle fold unquoted identifiers to upper case, so the aliases the planner
    writes (``orders__status``) come back as ``ORDERS__STATUS``. Every alias the engine generates
    is lower case, so an all-upper-case name is folded back; mixed-case names stay as they are."""
    names = [n.lower() if n.isupper() else n for n in table.column_names]
    return table.rename_columns(names)


def _empty_table(names: list[str]) -> pa.Table:
    """An empty result has no data to take the types from; build a table with null-typed
    columns that keep the names."""
    return pa.table({n: pa.array([], type=pa.null()) for n in _unique_names(names)})


class SQLAlchemyConnector(Connector):
    def __init__(self, config: DataSourceConfig) -> None:
        super().__init__(config)
        import sqlalchemy as sa

        if not config.uri:
            raise ModelError(f"a {config.type} source using sqlalchemy needs `uri`")
        self._engine = sa.create_engine(config.uri)
        setup = _session_setup(config)
        if setup:

            @sa.event.listens_for(self._engine, "connect")
            def _on_connect(dbapi_con, _record) -> None:
                cur = dbapi_con.cursor()
                try:
                    for statement in setup:
                        cur.execute(statement)
                finally:
                    cur.close()

    def _run(self, sql: str, fetch_limit: int) -> pa.Table:
        import sqlalchemy as sa

        with self._engine.connect() as con:
            sqlserver = self.config.type == "sqlserver"
            if sqlserver:
                _sqlserver_query_timeout(con, int(self.config.timeout_seconds))
            try:
                result = con.execute(sa.text(sql))
                names = _unique_names(list(result.keys()))
                rows = result.fetchmany(fetch_limit)
            except sa.exc.DBAPIError as exc:
                if sqlserver and _is_sqlserver_timeout(exc):
                    raise _timeout_error(self.config) from None
                raise
        return pa.table({n: [r[i] for r in rows] for i, n in enumerate(names)})

    def run_script(self, sql: str) -> None:
        import sqlalchemy as sa

        with self._engine.begin() as con:
            if self.config.type == "sqlserver":
                # Setup scripts (demo data) are not queries and run without the timeout.
                _sqlserver_query_timeout(con, 0)
            con.execute(sa.text(sql))

    def close(self) -> None:
        self._engine.dispose()


def _session_setup(config: DataSourceConfig) -> list[str]:
    """Per-connection settings for SQLAlchemy sources. MySQL and MariaDB: ``||`` concatenates
    (as in standard SQL) and queries stop at the source's timeout."""
    if config.type == "mysql":
        return [
            "SET SESSION sql_mode = CONCAT(@@sql_mode, ',PIPES_AS_CONCAT')",
            f"SET SESSION max_execution_time = {int(config.timeout_seconds) * 1000}",
        ]
    if config.type == "mariadb":
        return [
            "SET SESSION sql_mode = CONCAT(@@sql_mode, ',PIPES_AS_CONCAT')",
            f"SET SESSION max_statement_time = {int(config.timeout_seconds)}",
        ]
    return []


def _sqlserver_query_timeout(con, seconds: int) -> None:
    """Sets the query timeout of a SQL Server connection before each query (0: none). pymssql
    keeps it in FreeTDS, which applies it to the whole process, so it is set again right
    before every query rather than once per connection; pyodbc keeps it per connection."""
    dbapi_con = con.connection.dbapi_connection
    inner = getattr(dbapi_con, "_conn", None)  # pymssql
    if inner is not None and hasattr(inner, "query_timeout"):
        inner.query_timeout = seconds
    elif hasattr(dbapi_con, "timeout"):  # pyodbc
        dbapi_con.timeout = seconds


def _is_sqlserver_timeout(exc: Exception) -> bool:
    """pymssql reports a query timeout as DB-Lib error 20003; pyodbc as SQLSTATE HYT00."""
    text = str(getattr(exc, "orig", exc))
    return any(
        marker in text
        for marker in ("message 20003", "Adaptive Server connection timed out", "HYT00")
    )


def _unique_names(names: list[str]) -> list[str]:
    """Unnamed or repeated result columns (SQL Server returns "" for expressions without an
    alias) would collapse into one Arrow column; give each a distinct name instead."""
    seen: dict[str, int] = {}
    out = []
    for i, name in enumerate(names, start=1):
        base = name or f"column_{i}"
        count = seen.get(base, 0)
        seen[base] = count + 1
        out.append(base if count == 0 else f"{base}_{count + 1}")
    return out


def _postgres_numeric(table: pa.Table) -> pa.Table:
    """The ADBC driver returns Postgres NUMERIC as text (an opaque type). Converts it to an exact
    decimal using the values' own scale; falls back to float64 if 38 digits are not enough."""
    import decimal

    for i, field in enumerate(table.schema):
        if (field.metadata or {}).get(b"ADBC:postgresql:typname") != b"numeric":
            continue
        column = table.column(i)
        if isinstance(column.type, pa.ExtensionType):
            column = pa.chunked_array(
                [chunk.storage for chunk in column.chunks], type=column.type.storage_type
            )
        values = [
            None if t is None or t == "NaN" else decimal.Decimal(t) for t in column.to_pylist()
        ]
        known = [v.as_tuple() for v in values if v is not None]
        scale = max((max(-t.exponent, 0) for t in known), default=0)
        whole = max((max(len(t.digits) + t.exponent, 1) for t in known), default=1)
        if scale <= 18 and whole + scale <= 38:
            array = pa.array(values, type=pa.decimal128(38, scale))
        else:
            array = pa.array([None if v is None else float(v) for v in values], type=pa.float64())
        table = table.set_column(i, pa.field(field.name, array.type), array)
    return table


def _loadable_path(path: str) -> str:
    """The ADBC driver manager cannot load DLLs from non-ASCII paths on Windows; the short
    (8.3) name of the same file is ASCII-only."""
    if os.name != "nt" or path.isascii():
        return path
    import ctypes

    buffer = ctypes.create_unicode_buffer(32_768)
    if (
        ctypes.windll.kernel32.GetShortPathNameW(path, buffer, len(buffer))
        and buffer.value.isascii()
    ):
        return buffer.value
    raise ConnectorError(
        f"the ADBC driver is in a non-ASCII path ({path}) and Windows has no short name for it; "
        "install the Python environment in an ASCII-only path"
    )


def _read_limited(reader: pa.RecordBatchReader, limit: int) -> pa.Table:
    batches, count = [], 0
    for batch in reader:
        batches.append(batch)
        count += batch.num_rows
        if count >= limit:
            break
    if not batches:
        return reader.schema.empty_table()
    return pa.Table.from_batches(batches).slice(0, limit)


def connect(config: DataSourceConfig) -> Connector:
    """A connector for the source. A driver error that would show one of the source's secrets
    is raised as a ConnectorError with the secret redacted and without the original exception."""
    try:
        return _connect(config)
    except CosmosError:
        raise
    except Exception as exc:  # driver errors vary per source
        text = f"{type(exc).__name__}: {exc}"
        safe = redact_secrets(text, config)
        if safe == text:
            raise
        raise ConnectorError(safe) from None


def _connect(config: DataSourceConfig) -> Connector:
    driver = (
        config.driver
        or {
            "postgres": "adbc",
            "duckdb": "native",
            "databricks": "native",
            "snowflake": "native",
            "oracle": "native",
            "bigquery": "native",
            "trino": "native",
            "sqlserver": "sqlalchemy",
            "mysql": "sqlalchemy",
            "mariadb": "sqlalchemy",
        }[config.type]
    )
    if config.type == "duckdb":
        return DuckDBConnector(config)
    if config.type == "postgres" and driver == "adbc":
        return ADBCPostgresConnector(config)
    if config.type == "databricks":
        return DatabricksConnector(config)
    if config.type == "snowflake":
        return SnowflakeConnector(config)
    if config.type == "oracle":
        return OracleConnector(config)
    if config.type == "bigquery":
        return BigQueryConnector(config)
    if config.type == "trino":
        return TrinoConnector(config)
    if driver == "sqlalchemy":
        return SQLAlchemyConnector(config)
    raise ModelError(f"unsupported combination: {config.type} with {driver}")
