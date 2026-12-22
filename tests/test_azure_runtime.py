"""``azure_runtime``: several customer databases at start-up of the Azure Marketplace container."""

from __future__ import annotations

import json
import os

import pytest

from cosmos_semantic import azure_runtime
from cosmos_semantic.azure_runtime import StartupError, build
from cosmos_semantic.connectors import load_connections

PASSWORD = "p@ss:w/rd#?%&12345"
ENTRA = {
    "COSMOS_OIDC_ISSUER": "https://login.microsoftonline.com/tenant/v2.0",
    "COSMOS_OIDC_AUDIENCE": "api://cosmos-semantic",
}


def env_for(items: list[dict], secrets: dict[int, str], **extra: str) -> dict[str, str]:
    env = {**ENTRA, "COSMOS_DATA_SOURCES": json.dumps(items), **extra}
    for i, value in secrets.items():
        env[f"COSMOS_DS_SECRET_{i}"] = value
    return env


THREE = [
    {
        "name": "sales",
        "type": "postgres",
        "mode": "fields",
        "host": "pg.local",
        "port": "",
        "database": "sales",
        "user": "reader",
        "schema": "",
    },
    {
        "name": "erp",
        "type": "sqlserver",
        "mode": "connectionString",
        "user": "",
        "host": "",
        "port": "",
        "database": "",
        "schema": "",
    },
    {
        "name": "finance",
        "type": "oracle",
        "mode": "connectionString",
        "user": "fin_reader",
        "host": "",
        "port": "",
        "database": "",
        "schema": "",
    },
]
THREE_SECRETS = {
    0: PASSWORD,
    1: "Server=tcp:erp.database.windows.net,1433;Initial Catalog=erp;User ID=r;Password=Erp-Pass-123;Encrypt=True;",
    2: "jdbc:oracle:thin:@//ora.local:1521/FREEPDB1",
}


def test_three_databases():
    env = env_for(THREE, THREE_SECRETS, COSMOS_DS_PASSWORD_2="Ora-Pass-123")
    connections, secrets, lines = build(env)
    assert connections["default"] == "sales"
    assert list(connections["data_sources"]) == ["sales", "erp", "finance"]
    sales, erp, finance = connections["data_sources"].values()
    assert sales == {"type": "postgres", "uri": "${COSMOS_DS_0_URI}"}
    assert erp == {"type": "sqlserver", "uri": "${COSMOS_DS_1_URI}"}
    assert finance == {
        "type": "oracle",
        "options": {
            "user": "fin_reader",
            "password": "${COSMOS_DS_2_PASSWORD}",
            "dsn": "ora.local:1521/FREEPDB1",
        },
    }
    assert secrets["COSMOS_DS_2_PASSWORD"] == "Ora-Pass-123"
    assert "erp.database.windows.net:1433/erp" in secrets["COSMOS_DS_1_URI"]
    text = "\n".join(lines)
    for secret in (PASSWORD, "Erp-Pass-123", "Ora-Pass-123"):
        assert secret not in text
    assert "Data source sales (default): postgres database sales on pg.local, as reader." in lines
    assert "--source sales --schema public" in lines[-1]


def test_connection_string_only_types_ignore_the_mode():
    items = [{"name": "lake", "type": "databricks", "mode": "fields"}]
    secret = "jdbc:databricks://adb-1.azuredatabricks.net:443/default;AuthMech=3;httpPath=/sql/1.0/warehouses/x;UID=token;PWD=dapiX"
    connections, secrets, _ = build(env_for(items, {0: secret}))
    options = connections["data_sources"]["lake"]["options"]
    assert options["access_token"] == "${COSMOS_DS_0_TOKEN}"
    assert secrets["COSMOS_DS_0_TOKEN"] == "dapiX"


@pytest.mark.parametrize("missing", ["COSMOS_OIDC_ISSUER", "COSMOS_OIDC_AUDIENCE"])
def test_entra_id_is_required(missing):
    env = env_for(THREE, THREE_SECRETS)
    del env[missing]
    with pytest.raises(StartupError, match="Microsoft Entra ID"):
        build(env)


@pytest.mark.parametrize(
    ("items", "message"),
    [
        ([], "at least one"),
        ([{"name": "Bad-Name", "type": "postgres"}], "lowercase"),
        ([THREE[0], {**THREE[0]}], "used twice"),
        ([{**THREE[0], "type": "cassandra"}], "type must be"),
        ([{**THREE[0], "mode": "magic"}], "mode must be"),
        ([{**THREE[0], "host": ""}], "host"),
        ([{"name": f"db{i}", "type": "postgres"} for i in range(11)], "more than 10"),
    ],
)
def test_bad_settings_fail_clearly(items, message):
    with pytest.raises(StartupError, match=message):
        build(env_for(items, {0: PASSWORD}))


def test_errors_name_the_database_never_its_secret():
    env = env_for(
        [THREE[1]], {0: "jdbc:sqlserver://h:1433;databaseName=x;user=u;password=Leak-Me-123;evil=1"}
    )
    with pytest.raises(StartupError) as info:
        build(env)
    assert "database 1 (erp)" in str(info.value)
    assert "Leak-Me-123" not in str(info.value)


def test_main_writes_files_and_hands_secrets_only_through_the_environment(tmp_path, monkeypatch):
    env = env_for(
        THREE, THREE_SECRETS, COSMOS_DS_PASSWORD_2="Ora-Pass-123", COSMOS_RUNTIME_DIR=str(tmp_path)
    )
    monkeypatch.setattr(os, "environ", env)
    seen = {}

    def fake_exec(file, args, child_env):
        seen.update(file=file, args=args, env=child_env)

    monkeypatch.setattr(os, "execvpe", fake_exec)
    assert azure_runtime.main() == 0
    text = (tmp_path / "connections.yml").read_text(encoding="utf-8")
    for secret in (PASSWORD, "Erp-Pass-123", "Ora-Pass-123"):
        assert secret not in text
    assert (tmp_path / "semantic" / "starter.yml").exists()
    assert seen["args"][:2] == ["cosmos", "serve"]
    assert "--allow-anonymous" not in seen["args"]
    child = seen["env"]
    assert not [k for k in child if k.startswith(("COSMOS_DS_SECRET_", "COSMOS_DS_PASSWORD_"))]
    assert child["COSMOS_DS_2_PASSWORD"] == "Ora-Pass-123"
    # The engine expands the file with the child's environment into real connections.
    monkeypatch.setattr(os, "environ", child)
    conns = load_connections(tmp_path / "connections.yml")
    assert conns.default == "sales"
    assert conns.data_sources["finance"].options["password"] == "Ora-Pass-123"
    assert "Erp-Pass-123" in conns.data_sources["erp"].uri
