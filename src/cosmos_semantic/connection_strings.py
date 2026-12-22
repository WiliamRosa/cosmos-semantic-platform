"""Connection strings for the Azure deployment wizard, normalized to a data source configuration.

A customer pastes what they already have: a JDBC URL (``jdbc:postgresql://…``, ``jdbc:sqlserver://…;``,
``jdbc:oracle:thin:@…``, …), an ADO.NET string from the Azure portal (``Server=tcp:…;Initial
Catalog=…``) or the engine's native URI. :func:`parse_connection_string` turns it into what
``connections.yml`` takes for that type: a ``uri`` (postgres, sqlserver, mysql, trino) or
``options`` (oracle, snowflake, databricks). :func:`from_fields` does the same from host, port,
database, user and password.

The rules:

- Only the properties listed per engine are read. Any other property is refused by name, so a
  Java-only knob (``socketFactory``, ``allowLoadLocalInfile``, ``loggerFile``…) never reaches a
  driver and never silently changes behavior.
- The connection is encrypted unless the string turns it off explicitly.
- An error never quotes the string, since it usually holds a password.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlsplit

FIELD_TYPES = ("postgres", "sqlserver", "mysql", "oracle")
"""Types the wizard can also take as host, port, database, user and password."""

SUPPORTED_TYPES = (*FIELD_TYPES, "snowflake", "databricks", "trino")

DEFAULT_PORTS = {"postgres": 5432, "sqlserver": 1433, "mysql": 3306, "oracle": 1521, "trino": 443}
DEFAULT_SCHEMAS = {"postgres": "public", "sqlserver": "dbo", "mysql": "", "oracle": ""}

# The CA bundle of the container image (Debian's ca-certificates), so MySQL's TLS is verified.
CA_BUNDLE = "/etc/ssl/certs/ca-certificates.crt"

_HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
_DATABASE = re.compile(r"^[^\s/?#;]{1,128}$")


class ConnectionStringError(ValueError):
    """A connection string or field that cannot be used. The message never holds the input."""


@dataclass
class DataSource:
    """What ``connections.yml`` takes for one source, plus what start-up prints about it."""

    type: str
    uri: str | None = None
    options: dict[str, Any] = field(default_factory=dict)
    host: str = ""
    database: str = ""
    user: str = ""
    schema: str = ""

    def describe(self) -> str:
        """A line safe to print: no password, no token."""
        where = f" database {self.database}" if self.database else ""
        who = f", as {self.user}" if self.user else ""
        return f"{self.type}{where} on {self.host}{who}"


# --------------------------------------------------------------------------- shared parsing


def _fail(message: str) -> None:
    raise ConnectionStringError(message)


def _check_host(host: str, kind: str) -> str:
    if not host or not _HOST.match(host):
        _fail(f"{kind}: the host must be a host name or IPv4 address")
    return host


def _check_port(port: Any, kind: str) -> int:
    if port in (None, ""):
        if kind not in DEFAULT_PORTS:
            _fail(f"{kind}: the port is missing")
        return DEFAULT_PORTS[kind]
    text = str(port)
    if not text.isdigit() or not 0 < int(text) < 65536:
        _fail(f"{kind}: the port must be a number from 1 to 65535")
    return int(text)


def _check_database(database: str, kind: str, label: str = "database") -> str:
    if not database or not _DATABASE.match(database):
        _fail(f"{kind}: the {label} name is missing or holds spaces, '/', '?', '#' or ';'")
    return database


def _props(pairs: list[tuple[str, str]], allowed: set[str], kind: str) -> dict[str, str]:
    """Lower-cased property names to values; refuses unknown properties by name."""
    out: dict[str, str] = {}
    unknown = []
    for key, value in pairs:
        name = key.strip().lower()
        if not name:
            continue
        if name not in allowed:
            unknown.append(key.strip())
            continue
        out[name] = value.strip()
    if unknown:
        _fail(f"{kind}: unsupported connection properties: {', '.join(sorted(set(unknown)))}")
    return out


def _semicolon_pairs(text: str) -> list[tuple[str, str]]:
    pairs = []
    for part in text.split(";"):
        if not part.strip():
            continue
        if "=" not in part:
            _fail("a connection property is not written as name=value")
        key, _, value = part.partition("=")
        pairs.append((key, value))
    return pairs


def _query_pairs(query: str) -> list[tuple[str, str]]:
    return parse_qsl(query, keep_blank_values=True)


def _split_url(text: str, kind: str):
    try:
        parts = urlsplit(text)
        parts.port  # noqa: B018 - raises on a bad port
    except ValueError:
        _fail(f"{kind}: the connection string is not a valid URL")
    return parts


def _credentials(parts, props: dict[str, str], user: str | None, password: str | None):
    """User and password: the wizard's fields win, then the URL's, then the properties."""
    u = user or (unquote(parts.username) if parts.username else "") or props.get("user", "")
    p = password or (unquote(parts.password) if parts.password else "") or props.get("password", "")
    return u, p


def _need_login(kind: str, user: str, password: str) -> None:
    if not user:
        _fail(f"{kind}: the user is missing (in the connection string or the User field)")
    if not password:
        _fail(f"{kind}: the password is missing (in the connection string or the Password field)")


def _true(value: str) -> bool:
    return value.strip().lower() in (
        "true",
        "1",
        "yes",
        "on",
        "require",
        "required",
        "strict",
        "mandatory",
    )


def _false(value: str) -> bool:
    return value.strip().lower() in ("false", "0", "no", "off", "disable", "disabled", "optional")


# --------------------------------------------------------------------------- builders


def _postgres(host, port, database, user, password, sslmode="require", schema="") -> DataSource:
    if sslmode not in ("disable", "allow", "prefer", "require", "verify-ca", "verify-full"):
        _fail("postgres: sslmode must be disable, allow, prefer, require, verify-ca or verify-full")
    uri = (
        f"postgresql://{quote(user, safe='')}:{quote(password, safe='')}@{host}:{port}/"
        f"{quote(database, safe='')}?sslmode={sslmode}"
    )
    return DataSource("postgres", uri=uri, host=host, database=database, user=user, schema=schema)


def _sqlserver(host, port, database, user, password, encryption="require", schema="") -> DataSource:
    if encryption not in ("off", "request", "require"):
        _fail("sqlserver: encryption must be off, request or require")
    uri = (
        f"mssql+pymssql://{quote(user, safe='')}:{quote(password, safe='')}@{host}:{port}/"
        f"{quote(database, safe='')}?encryption={encryption}"
    )
    return DataSource("sqlserver", uri=uri, host=host, database=database, user=user, schema=schema)


def _mysql(host, port, database, user, password, tls="verify-identity", kind="mysql") -> DataSource:
    query = {
        "verify-identity": f"?ssl_ca={CA_BUNDLE}",
        "verify-ca": f"?ssl_ca={CA_BUNDLE}&ssl_check_hostname=false",
        "require": f"?ssl_ca={CA_BUNDLE}&ssl_check_hostname=false",
        "disable": "",
    }[tls]
    uri = (
        f"mysql+pymysql://{quote(user, safe='')}:{quote(password, safe='')}@{host}:{port}/"
        f"{quote(database, safe='')}{query}"
    )
    return DataSource(kind, uri=uri, host=host, database=database, user=user)


def _oracle(dsn, user, password, host, database) -> DataSource:
    return DataSource(
        "oracle",
        options={"user": user, "password": password, "dsn": dsn},
        host=host,
        database=database,
        user=user,
    )


# --------------------------------------------------------------------------- per engine

_PG_JDBC = {"user", "password", "ssl", "sslmode", "currentschema", "applicationname"}
_PG_URI = {"sslmode", "application_name", "options"}


def _parse_postgres(text: str, user, password) -> DataSource:
    jdbc = text.lower().startswith("jdbc:postgresql:")
    parts = _split_url(text[5:] if jdbc else text, "postgres")
    if parts.scheme.lower() not in ("postgresql", "postgres"):
        _fail(
            "postgres: the connection string must start with postgresql://, postgres:// or jdbc:postgresql://"
        )
    props = _props(
        _query_pairs(parts.query), _PG_JDBC if jdbc else _PG_URI | {"user", "password"}, "postgres"
    )
    if "options" in props:
        _fail("postgres: the options property is not supported")
    u, p = _credentials(parts, props, user, password)
    _need_login("postgres", u, p)
    sslmode = props.get("sslmode", "")
    if not sslmode and "ssl" in props:
        sslmode = "require" if _true(props["ssl"]) else "disable" if _false(props["ssl"]) else ""
    host = _check_host(parts.hostname or "", "postgres")
    database = _check_database(unquote(parts.path.lstrip("/")), "postgres")
    return _postgres(
        host,
        _check_port(parts.port, "postgres"),
        database,
        u,
        p,
        sslmode=sslmode.lower() or "require",
        schema=props.get("currentschema", ""),
    )


_MSSQL_JDBC = {
    "databasename",
    "database",
    "user",
    "username",
    "password",
    "encrypt",
    "trustservercertificate",
    "hostnameincertificate",
    "logintimeout",
    "applicationname",
}
_MSSQL_ADO = {
    "server",
    "data source",
    "address",
    "addr",
    "initial catalog",
    "database",
    "user id",
    "uid",
    "user",
    "password",
    "pwd",
    "encrypt",
    "trustservercertificate",
    "connection timeout",
    "connect timeout",
    "persist security info",
    "multipleactiveresultsets",
    "application name",
}


def _encryption(props: dict[str, str]) -> str:
    value = props.get("encrypt", "")
    if not value:
        return "require"
    if _true(value):
        return "require"
    if _false(value):
        return "off"
    _fail("sqlserver: encrypt must be true or false")
    return ""


def _parse_sqlserver(text: str, user, password) -> DataSource:
    low = text.lower()
    if low.startswith("jdbc:sqlserver://"):
        rest = text[len("jdbc:sqlserver://") :]
        address, _, tail = rest.partition(";")
        if "\\" in address:
            _fail("sqlserver: a named instance (host\\instance) is not supported; give host:port")
        host, _, port = address.partition(":")
        props = _props(_semicolon_pairs(tail), _MSSQL_JDBC, "sqlserver")
        database = props.get("databasename") or props.get("database", "")
        u = user or props.get("user") or props.get("username", "")
        p = password or props.get("password", "")
    elif "://" in text:
        parts = _split_url(text, "sqlserver")
        if parts.scheme.lower() not in ("mssql", "mssql+pymssql", "sqlserver"):
            _fail(
                "sqlserver: the connection string must start with jdbc:sqlserver://, mssql:// or Server="
            )
        props = _props(_query_pairs(parts.query), {"encryption", "encrypt"}, "sqlserver")
        if "encryption" in props:
            props["encrypt"] = "false" if props.pop("encryption") == "off" else "true"
        host, port = parts.hostname or "", parts.port
        database = unquote(parts.path.lstrip("/"))
        u, p = _credentials(parts, {}, user, password)
    else:  # ADO.NET, as the Azure portal shows it
        props = _props(_semicolon_pairs(text), _MSSQL_ADO, "sqlserver")
        server = (
            props.get("server")
            or props.get("data source")
            or props.get("address")
            or props.get("addr", "")
        )
        server = re.sub(r"^tcp:", "", server, flags=re.I)
        if "\\" in server:
            _fail("sqlserver: a named instance (host\\instance) is not supported; give host,port")
        host, _, port = server.partition(",")
        database = props.get("initial catalog") or props.get("database", "")
        u = user or props.get("user id") or props.get("uid") or props.get("user", "")
        p = password or props.get("password") or props.get("pwd", "")
    _need_login("sqlserver", u, p)
    return _sqlserver(
        _check_host(host.strip(), "sqlserver"),
        _check_port(str(port).strip() if port else "", "sqlserver"),
        _check_database(database, "sqlserver"),
        u,
        p,
        encryption=_encryption(props),
    )


_MYSQL_JDBC = {
    "user",
    "password",
    "sslmode",
    "usessl",
    "requiressl",
    "servertimezone",
    "characterencoding",
    "useunicode",
}
_MYSQL_URI = {"ssl_mode", "charset"}


def _mysql_tls(props: dict[str, str]) -> str:
    mode = (props.get("sslmode") or props.get("ssl_mode") or "").strip().upper()
    if mode:
        table = {
            "VERIFY_IDENTITY": "verify-identity",
            "VERIFY_CA": "verify-ca",
            "REQUIRED": "require",
            "PREFERRED": "require",
            "DISABLED": "disable",
        }
        if mode not in table:
            _fail(
                "mysql: sslMode must be DISABLED, PREFERRED, REQUIRED, VERIFY_CA or VERIFY_IDENTITY"
            )
        return table[mode]
    use_ssl = props.get("usessl") or props.get("requiressl") or ""
    if use_ssl and _false(use_ssl):
        return "disable"
    return "verify-identity"


def _parse_mysql(text: str, user, password) -> DataSource:
    low = text.lower()
    jdbc = low.startswith(("jdbc:mysql:", "jdbc:mariadb:"))
    parts = _split_url(text[5:] if jdbc else text, "mysql")
    scheme = parts.scheme.lower()
    if scheme not in ("mysql", "mariadb", "mysql+pymysql", "mariadb+pymysql"):
        _fail(
            "mysql: the connection string must start with jdbc:mysql://, jdbc:mariadb://, mysql:// or mariadb://"
        )
    props = _props(
        _query_pairs(parts.query),
        _MYSQL_JDBC if jdbc else _MYSQL_URI | {"user", "password"},
        "mysql",
    )
    u, p = _credentials(parts, props, user, password)
    _need_login("mysql", u, p)
    return _mysql(
        _check_host(parts.hostname or "", "mysql"),
        _check_port(parts.port, "mysql"),
        _check_database(unquote(parts.path.lstrip("/")), "mysql"),
        u,
        p,
        tls=_mysql_tls(props),
        kind="mariadb" if scheme.startswith("mariadb") else "mysql",
    )


_ORACLE_EZ = re.compile(
    r"^(?:(?P<proto>tcps?)://)?(?://)?(?P<host>[A-Za-z0-9.-]+)(?::(?P<port>\d+))?"
    r"(?:(?P<sep>[/:])(?P<name>[A-Za-z0-9_.$#-]+))?$"
)


def _parse_oracle(text: str, user, password) -> DataSource:
    low = text.lower()
    if low.startswith("jdbc:oracle:thin:"):
        rest = text[len("jdbc:oracle:thin:") :]
        creds, at, address = rest.rpartition("@")
        if not at:
            _fail("oracle: a JDBC thin URL is written jdbc:oracle:thin:@//host:port/service")
        u = p = ""
        if creds:
            u, _, p = creds.partition("/")
        u, p = user or u, password or p
        address = (
            address.split("?", 1)[0] if "?" in address and not address.startswith("(") else address
        )
        if "?" in text and not address.startswith("("):
            _fail("oracle: connection properties are not supported in the URL")
    elif low.startswith(("oracle://", "oracle+oracledb://")):
        parts = _split_url(text, "oracle")
        props = _props(_query_pairs(parts.query), {"service_name", "sid"}, "oracle")
        u, p = _credentials(parts, {}, user, password)
        host = _check_host(parts.hostname or "", "oracle")
        port = _check_port(parts.port, "oracle")
        name = unquote(parts.path.lstrip("/"))
        if props.get("sid"):
            address = f"{host}:{port}:{props['sid']}"
        else:
            address = f"//{host}:{port}/{props.get('service_name') or name}"
    else:
        _fail("oracle: the connection string must start with jdbc:oracle:thin:@ or oracle://")
        raise AssertionError
    _need_login("oracle", u, p)
    if address.startswith("("):
        if not re.match(r"^\(DESCRIPTION\s*=", address, re.I) or re.search(r"[\r\n]", address):
            _fail("oracle: a connect descriptor must start with (DESCRIPTION=")
        host = re.search(r"HOST\s*=\s*([^)\s]+)", address, re.I)
        return _oracle(address, u, p, host.group(1) if host else "descriptor", "")
    m = _ORACLE_EZ.match(address)
    if not m or not m.group("name"):
        _fail("oracle: the address must be //host:port/service, host:port:SID or a (DESCRIPTION=…)")
    host = _check_host(m.group("host"), "oracle")
    port = _check_port(m.group("port"), "oracle")
    proto = (m.group("proto") or "tcp").lower()
    name = m.group("name")
    if m.group("sep") == ":":  # host:port:SID
        dsn = f"(DESCRIPTION=(ADDRESS=(PROTOCOL={proto.upper()})(HOST={host})(PORT={port}))(CONNECT_DATA=(SID={name})))"
    else:
        dsn = f"{'tcps://' if proto == 'tcps' else ''}{host}:{port}/{name}"
    return _oracle(dsn, u, p, host, name)


_SNOWFLAKE = {"user", "password", "db", "database", "schema", "warehouse", "role", "account"}


def _parse_snowflake(text: str, user, password) -> DataSource:
    low = text.lower()
    jdbc = low.startswith("jdbc:snowflake://")
    parts = _split_url(text[5:] if jdbc else text, "snowflake")
    if parts.scheme.lower() != "snowflake":
        _fail("snowflake: the connection string must start with jdbc:snowflake:// or snowflake://")
    props = _props(_query_pairs(parts.query), _SNOWFLAKE, "snowflake")
    u, p = _credentials(parts, props, user, password)
    _need_login("snowflake", u, p)
    host = (parts.hostname or "").lower()
    account = props.get("account") or re.sub(r"\.snowflakecomputing\.com$", "", host)
    if not account or not re.match(r"^[a-z0-9][a-z0-9._-]{0,254}$", account):
        _fail("snowflake: the account is missing (account.snowflakecomputing.com)")
    path = [unquote(x) for x in parts.path.strip("/").split("/") if x]
    database = props.get("db") or props.get("database") or (path[0] if path else "")
    schema = props.get("schema") or (path[1] if len(path) > 1 else "")
    options = {"account": account, "user": u, "password": p}
    for key, value in (
        ("database", database),
        ("schema", schema),
        ("warehouse", props.get("warehouse", "")),
        ("role", props.get("role", "")),
    ):
        if value:
            options[key] = value
    return DataSource(
        "snowflake",
        options=options,
        host=f"{account}.snowflakecomputing.com",
        database=database,
        user=u,
        schema=schema,
    )


_DATABRICKS = {
    "transportmode",
    "ssl",
    "httppath",
    "authmech",
    "uid",
    "pwd",
    "conncatalog",
    "connschema",
    "usenativequery",
    "http_path",
    "catalog",
    "schema",
}


def _parse_databricks(text: str, user, password) -> DataSource:
    low = text.lower()
    if low.startswith(("jdbc:databricks://", "jdbc:spark://")):
        rest = text.split("://", 1)[1]
        address, _, tail = rest.partition(";")
        host = address.split("/", 1)[0].split(":", 1)[0]
        props = _props(_semicolon_pairs(tail), _DATABRICKS, "databricks")
        if props.get("authmech", "3") != "3":
            _fail("databricks: only personal access token authentication (AuthMech=3) is supported")
        if props.get("ssl", "1") not in ("1", "true"):
            _fail("databricks: ssl=0 is not supported")
        uid = props.get("uid", "token")
        if uid != "token":
            _fail("databricks: with a personal access token, UID must be token")
        token = password or props.get("pwd", "")
        http_path = props.get("httppath", "")
        catalog, schema = props.get("conncatalog", ""), props.get("connschema", "")
    elif low.startswith("databricks://"):
        parts = _split_url(text, "databricks")
        props = _props(_query_pairs(parts.query), {"http_path", "catalog", "schema"}, "databricks")
        host = parts.hostname or ""
        token = password or (unquote(parts.password) if parts.password else "")
        http_path = props.get("http_path", "")
        catalog, schema = props.get("catalog", ""), props.get("schema", "")
    else:
        _fail(
            "databricks: the connection string must start with jdbc:databricks:// or databricks://"
        )
        raise AssertionError
    host = _check_host(host, "databricks")
    if not token:
        _fail("databricks: the personal access token is missing (PWD=…, or the Password field)")
    if not re.match(r"^/sql/[A-Za-z0-9/._-]+$", http_path):
        _fail(
            "databricks: httpPath is missing; copy it from the SQL warehouse's connection details"
        )
    options = {"server_hostname": host, "http_path": http_path, "access_token": token}
    if catalog:
        options["catalog"] = catalog
    if schema:
        options["schema"] = schema
    return DataSource(
        "databricks", options=options, host=host, database=catalog, user="token", schema=schema
    )


_TRINO_JDBC = {"user", "password", "ssl", "source"}


def _parse_trino(text: str, user, password) -> DataSource:
    jdbc = text.lower().startswith("jdbc:trino://")
    parts = _split_url(text[5:] if jdbc else text, "trino")
    if parts.scheme.lower() != "trino":
        _fail("trino: the connection string must start with jdbc:trino:// or trino://")
    allowed = _TRINO_JDBC if jdbc else {"http_scheme", "verify", "source"}
    props = _props(_query_pairs(parts.query), allowed, "trino")
    u, p = _credentials(parts, props, user, password)
    if not u:
        _fail("trino: the user is missing (in the connection string or the User field)")
    if jdbc:
        https = not ("ssl" in props and _false(props["ssl"]))
    else:
        https = props.get("http_scheme", "https").lower() != "http"
    if p and not https:
        _fail("trino: a password needs HTTPS (SSL=true)")
    host = _check_host(parts.hostname or "", "trino")
    port = _check_port(parts.port, "trino")
    path = [unquote(x) for x in parts.path.strip("/").split("/") if x]
    if not path:
        _fail("trino: the catalog is missing (trino://host:port/catalog)")
    login = quote(u, safe="") + (f":{quote(p, safe='')}" if p else "")
    query = f"http_scheme={'https' if https else 'http'}"
    if props.get("verify"):
        query += f"&verify={quote(props['verify'], safe='')}"
    uri = f"trino://{login}@{host}:{port}/{quote(path[0], safe='')}?{query}"
    return DataSource(
        "trino",
        uri=uri,
        host=host,
        database=path[0],
        user=u,
        schema=path[1] if len(path) > 1 else "",
    )


_PARSERS = {
    "postgres": _parse_postgres,
    "sqlserver": _parse_sqlserver,
    "mysql": _parse_mysql,
    "oracle": _parse_oracle,
    "snowflake": _parse_snowflake,
    "databricks": _parse_databricks,
    "trino": _parse_trino,
}


# --------------------------------------------------------------------------- public API


def parse_connection_string(
    kind: str, text: str, *, user: str | None = None, password: str | None = None
) -> DataSource:
    """A JDBC URL, an ADO.NET string (sqlserver) or a native URI -> a data source.

    ``user`` and ``password``, when given, win over the ones in the string: JDBC URLs often leave
    them out.
    """
    if kind not in _PARSERS:
        _fail(f"the database type must be one of {', '.join(SUPPORTED_TYPES)}")
    text = (text or "").strip()
    if not text:
        _fail(f"{kind}: the connection string is empty")
    if any(c in text for c in "\r\n\t") or len(text) > 4096:
        _fail(f"{kind}: the connection string holds a line break or is longer than 4096 characters")
    return _PARSERS[kind](text, user or None, password or None)


def from_fields(
    kind: str,
    *,
    host: str,
    port: str = "",
    database: str,
    user: str,
    password: str,
    schema: str = "",
) -> DataSource:
    """The wizard's host, port, database, user and password -> a data source."""
    if kind not in FIELD_TYPES:
        _fail(f"{kind}: connect with a connection string; fields are for {', '.join(FIELD_TYPES)}")
    host = _check_host(host, kind)
    p = _check_port(port, kind)
    database = _check_database(database, kind, "service" if kind == "oracle" else "database")
    _need_login(kind, user, password)
    if schema and not re.match(r"^[A-Za-z_][A-Za-z0-9_$]{0,127}$", schema):
        _fail(
            f"{kind}: the schema must be letters, digits, underscores and $, not starting with a digit"
        )
    if kind == "postgres":
        return _postgres(host, p, database, user, password, schema=schema)
    if kind == "sqlserver":
        return _sqlserver(host, p, database, user, password, schema=schema)
    if kind == "mysql":
        return _mysql(host, p, database, user, password)
    source = _oracle(f"{host}:{p}/{database}", user, password, host, database)
    source.schema = schema
    return source
