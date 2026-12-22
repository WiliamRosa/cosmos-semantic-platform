"""``connection_strings``: JDBC URLs, ADO.NET strings and native URIs -> a data source config."""

from __future__ import annotations

from urllib.parse import unquote, urlsplit

import pytest

from cosmos_semantic.connection_strings import (
    CA_BUNDLE,
    ConnectionStringError,
    from_fields,
    parse_connection_string,
)
from cosmos_semantic.connectors import DataSourceConfig

PASSWORD = "p@ss:w/rd#?%&;12345"


def _uri_login(uri: str) -> tuple[str, str]:
    parts = urlsplit(uri)
    return unquote(parts.username or ""), unquote(parts.password or "")


def _valid(source) -> None:
    """What the parser returns is accepted by connections.yml as is."""
    DataSourceConfig(type=source.type, uri=source.uri, options=source.options)


# --------------------------------------------------------------------------- postgres


def test_postgres_jdbc():
    s = parse_connection_string(
        "postgres",
        "jdbc:postgresql://pg.example.com:6432/sales?user=reader&ssl=true&currentSchema=finance",
        password=PASSWORD,
    )
    assert s.type == "postgres"
    assert s.uri.startswith("postgresql://reader:")
    assert "@pg.example.com:6432/sales?sslmode=require" in s.uri
    assert _uri_login(s.uri) == ("reader", PASSWORD)
    assert s.schema == "finance"
    _valid(s)


def test_postgres_native_uri_keeps_an_explicit_sslmode():
    s = parse_connection_string(
        "postgres", "postgresql://u:secret123456@db.local/app?sslmode=verify-full"
    )
    assert s.uri.endswith("@db.local:5432/app?sslmode=verify-full")


def test_postgres_defaults_to_tls():
    s = parse_connection_string("postgres", "jdbc:postgresql://db.local/app?user=u&password=x")
    assert s.uri.endswith("?sslmode=require")


@pytest.mark.parametrize("prop", ["socketFactory", "sslfactory", "loggerFile"])
def test_postgres_refuses_java_only_properties(prop):
    with pytest.raises(ConnectionStringError, match=prop):
        parse_connection_string(
            "postgres", f"jdbc:postgresql://db.local/app?user=u&password=x&{prop}=evil"
        )


# --------------------------------------------------------------------------- sql server


def test_sqlserver_jdbc():
    s = parse_connection_string(
        "sqlserver",
        "jdbc:sqlserver://sql.example.com:1433;databaseName=sales;user=reader;"
        "encrypt=true;trustServerCertificate=false;loginTimeout=30;",
        password=PASSWORD,
    )
    assert s.uri.startswith("mssql+pymssql://reader:")
    assert s.uri.endswith("@sql.example.com:1433/sales?encryption=require")
    assert _uri_login(s.uri) == ("reader", PASSWORD)
    _valid(s)


def test_sqlserver_ado_net_from_the_azure_portal():
    s = parse_connection_string(
        "sqlserver",
        "Server=tcp:myserver.database.windows.net,1433;Initial Catalog=sales;"
        "Persist Security Info=False;User ID=reader;Password=Secret-Pass-123;"
        "MultipleActiveResultSets=False;Encrypt=True;TrustServerCertificate=False;"
        "Connection Timeout=30;",
    )
    assert s.uri.endswith("@myserver.database.windows.net:1433/sales?encryption=require")
    assert _uri_login(s.uri) == ("reader", "Secret-Pass-123")


def test_sqlserver_refuses_a_named_instance():
    with pytest.raises(ConnectionStringError, match="named instance"):
        parse_connection_string(
            "sqlserver", "jdbc:sqlserver://host\\SQLEXPRESS;databaseName=x;user=u;password=p"
        )


def test_sqlserver_refuses_unknown_properties():
    with pytest.raises(ConnectionStringError, match="integratedSecurity"):
        parse_connection_string(
            "sqlserver",
            "jdbc:sqlserver://h:1433;databaseName=x;user=u;password=p;integratedSecurity=true",
        )


# --------------------------------------------------------------------------- mysql


def test_mysql_jdbc_verifies_tls_by_default():
    s = parse_connection_string(
        "mysql", "jdbc:mysql://my.example.com:3306/shop?user=reader", password=PASSWORD
    )
    assert s.uri.startswith("mysql+pymysql://reader:")
    assert s.uri.endswith(f"@my.example.com:3306/shop?ssl_ca={CA_BUNDLE}")
    _valid(s)


def test_mysql_required_mode_skips_the_hostname_check():
    s = parse_connection_string("mysql", "jdbc:mysql://h/shop?user=u&password=p&sslMode=REQUIRED")
    assert s.uri.endswith(f"?ssl_ca={CA_BUNDLE}&ssl_check_hostname=false")


def test_mariadb_jdbc():
    s = parse_connection_string("mysql", "jdbc:mariadb://h:3307/shop?user=u&password=p")
    assert s.type == "mariadb"


@pytest.mark.parametrize(
    "prop", ["allowLoadLocalInfile", "allowUrlInLocalInfile", "autoDeserialize"]
)
def test_mysql_refuses_dangerous_properties(prop):
    with pytest.raises(ConnectionStringError, match=prop):
        parse_connection_string("mysql", f"jdbc:mysql://h/shop?user=u&password=p&{prop}=true")


# --------------------------------------------------------------------------- oracle


def test_oracle_jdbc_service_name():
    s = parse_connection_string(
        "oracle",
        "jdbc:oracle:thin:@//ora.example.com:1521/FREEPDB1",
        user="reader",
        password=PASSWORD,
    )
    assert s.options == {
        "user": "reader",
        "password": PASSWORD,
        "dsn": "ora.example.com:1521/FREEPDB1",
    }
    _valid(s)


def test_oracle_jdbc_with_credentials_and_tcps():
    s = parse_connection_string(
        "oracle", "jdbc:oracle:thin:reader/Secret-123@tcps://ora.example.com:2484/sales"
    )
    assert s.options["user"] == "reader"
    assert s.options["password"] == "Secret-123"
    assert s.options["dsn"] == "tcps://ora.example.com:2484/sales"


def test_oracle_jdbc_sid():
    s = parse_connection_string(
        "oracle", "jdbc:oracle:thin:@ora.local:1521:ORCL", user="u", password="p"
    )
    assert "(SID=ORCL)" in s.options["dsn"]
    assert "(HOST=ora.local)(PORT=1521)" in s.options["dsn"]


def test_oracle_needs_a_login():
    with pytest.raises(ConnectionStringError, match="user is missing"):
        parse_connection_string("oracle", "jdbc:oracle:thin:@//h:1521/svc")


# --------------------------------------------------------------------------- snowflake


def test_snowflake_jdbc():
    s = parse_connection_string(
        "snowflake",
        "jdbc:snowflake://xy12345.east-us-2.azure.snowflakecomputing.com/"
        "?user=reader&db=SALES&schema=PUBLIC&warehouse=WH&role=ANALYST",
        password=PASSWORD,
    )
    assert s.options == {
        "account": "xy12345.east-us-2.azure",
        "user": "reader",
        "password": PASSWORD,
        "database": "SALES",
        "schema": "PUBLIC",
        "warehouse": "WH",
        "role": "ANALYST",
    }
    _valid(s)


def test_snowflake_refuses_other_authenticators():
    with pytest.raises(ConnectionStringError, match="authenticator"):
        parse_connection_string(
            "snowflake",
            "jdbc:snowflake://a.snowflakecomputing.com/?user=u&password=p&authenticator=externalbrowser",
        )


# --------------------------------------------------------------------------- databricks


def test_databricks_jdbc():
    s = parse_connection_string(
        "databricks",
        "jdbc:databricks://adb-123.4.azuredatabricks.net:443/default;transportMode=http;ssl=1;"
        "AuthMech=3;httpPath=/sql/1.0/warehouses/abc123;UID=token;PWD=dapiSECRET;"
        "ConnCatalog=main;ConnSchema=sales",
    )
    assert s.options == {
        "server_hostname": "adb-123.4.azuredatabricks.net",
        "http_path": "/sql/1.0/warehouses/abc123",
        "access_token": "dapiSECRET",
        "catalog": "main",
        "schema": "sales",
    }
    _valid(s)


def test_databricks_only_takes_a_token():
    with pytest.raises(ConnectionStringError, match="AuthMech=3"):
        parse_connection_string(
            "databricks",
            "jdbc:databricks://h:443/default;AuthMech=11;httpPath=/sql/1.0/warehouses/x",
        )


# --------------------------------------------------------------------------- trino


def test_trino_jdbc():
    s = parse_connection_string(
        "trino",
        "jdbc:trino://trino.example.com:443/hive/sales?user=reader&SSL=true",
        password=PASSWORD,
    )
    assert s.uri.startswith("trino://reader:")
    assert s.uri.endswith("@trino.example.com:443/hive?http_scheme=https")
    assert s.schema == "sales"
    _valid(s)


def test_trino_password_needs_https():
    with pytest.raises(ConnectionStringError, match="HTTPS"):
        parse_connection_string("trino", "jdbc:trino://h:8080/hive?user=u&password=p&SSL=false")


# --------------------------------------------------------------------------- shared rules


def test_errors_never_quote_the_string():
    secret = "jdbc:postgresql://db.local/app?user=u&password=TopSecret-999&weird=1"
    with pytest.raises(ConnectionStringError) as info:
        parse_connection_string("postgres", secret)
    assert "TopSecret" not in str(info.value)


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        ("postgres", "jdbc:mysql://h/db?user=u&password=p"),
        ("sqlserver", "jdbc:postgresql://h/db"),
        ("oracle", "oracle-thin-something"),
        ("postgres", ""),
        ("postgres", "postgresql://u:p@h/db\nsslmode=disable"),
        ("cassandra", "cassandra://h"),
    ],
)
def test_wrong_or_malformed_strings_are_refused(kind, text):
    with pytest.raises(ConnectionStringError):
        parse_connection_string(kind, text)


def test_the_fields_win_over_the_string():
    s = parse_connection_string(
        "postgres", "postgresql://old:oldpass@h/db", user="new", password="newpass"
    )
    assert _uri_login(s.uri) == ("new", "newpass")


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("postgres", "@db.local:5432/sales?sslmode=require"),
        ("sqlserver", "@db.local:1433/sales?encryption=require"),
        ("mysql", f"@db.local:3306/sales?ssl_ca={CA_BUNDLE}"),
    ],
)
def test_from_fields(kind, expected):
    s = from_fields(kind, host="db.local", database="sales", user="reader", password=PASSWORD)
    assert s.uri.endswith(expected)
    assert _uri_login(s.uri) == ("reader", PASSWORD)
    _valid(s)


def test_from_fields_oracle():
    s = from_fields("oracle", host="ora.local", database="FREEPDB1", user="u", password="p")
    assert s.options["dsn"] == "ora.local:1521/FREEPDB1"


def test_from_fields_refuses_connection_string_only_types():
    with pytest.raises(ConnectionStringError, match="connection string"):
        from_fields("snowflake", host="h", database="d", user="u", password="p")


def test_from_fields_checks_the_host():
    with pytest.raises(ConnectionStringError, match="host"):
        from_fields("postgres", host="db.local;rm -rf", database="d", user="u", password="p")
