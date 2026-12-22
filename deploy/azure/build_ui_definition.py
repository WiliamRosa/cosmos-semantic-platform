"""Generates the Data source step and the outputs of createUiDefinition.json.

The step repeats the same section for up to MAX_DATABASES databases, which is long and easy to get
wrong by hand. Edit this script, then run it from the repository root:

    python deploy/azure/build_ui_definition.py

tests/test_azure_package.py fails when createUiDefinition.json and this script disagree.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PATH = Path(__file__).with_name("createUiDefinition.json")
MAX_DATABASES = 5

TYPES = [
    ("PostgreSQL (including Azure Database for PostgreSQL)", "postgres"),
    ("Azure SQL Database or SQL Server", "sqlserver"),
    ("MySQL or MariaDB (including Azure Database for MySQL)", "mysql"),
    ("Oracle Database", "oracle"),
    ("Snowflake", "snowflake"),
    ("Databricks SQL warehouse", "databricks"),
    ("Trino", "trino"),
]
FIELD_TYPES = ("postgres", "sqlserver", "mysql", "oracle")

STEP = "steps('dataSource')"
MODE = f"{STEP}.dataSourceMode"
ENTRA = (
    "[and(not(empty(steps('identity').oidcIssuer)), not(empty(steps('identity').oidcAudience)))]"
)

INFO = (
    "Choose the data Cosmos Semantic answers from. The demo serves a bundled e-commerce sample, "
    "with no database to set up. My databases connects up to five of your own databases, of any "
    "supported type, in the same deployment; the first one is the default source. Each one "
    "connects either with a host and a login, or with a connection string you already have: a "
    "JDBC URL (jdbc:postgresql://, jdbc:sqlserver://, jdbc:mysql://, jdbc:oracle:thin:@, "
    "jdbc:snowflake://, jdbc:databricks://, jdbc:trino://), an ADO.NET string from the Azure "
    "portal, or the native URI. Your own databases require Microsoft Entra ID sign-in: fill in "
    "the issuer URL and audience on the Identity step first, since the instance never serves "
    "your data anonymously. Connections are encrypted, and every password, token and connection "
    "string is stored as a secret in this deployment's Key Vault and read by the app's managed "
    "identity; none is ever a plain setting. The app then starts with an empty model: the next "
    "step is to draft one with cosmos bootstrap against your database."
)


def _db(i: int) -> str:
    return f"{STEP}.database{i}"


def _is_field_type(i: int) -> str:
    return "or(" + ", ".join(f"equals({_db(i)}.type, '{t}')" for t in FIELD_TYPES) + ")"


def _textbox(name, label, tooltip, regex, message, *, required, visible=None, default="", extra=()):
    element = {
        "name": name,
        "type": "Microsoft.Common.TextBox",
        "label": label,
        "toolTip": tooltip,
        "defaultValue": default,
        "constraints": {
            "required": required,
            "validations": [{"regex": regex, "message": message}, *extra],
        },
    }
    if visible:
        element["visible"] = visible
    return element


def _password(name, label, tooltip, regex, message, *, required, visible):
    """arm-ttk (CreateUIDefinition_Credential Confirmation Should Not Be Hidden), enforced by
    Marketplace certification, requires every PasswordBox to ask for confirmation."""
    return {
        "name": name,
        "type": "Microsoft.Common.PasswordBox",
        "label": {"password": label, "confirmPassword": f"Confirm {label[0].lower()}{label[1:]}"},
        "toolTip": tooltip,
        "constraints": {"required": required, "regex": regex, "validationMessage": message},
        "options": {"hideConfirmation": False},
        "visible": visible,
    }


def database_section(i: int) -> dict:
    fields = f"[and({_is_field_type(i)}, equals({_db(i)}.mode, 'fields'))]"
    by_string = f"[or(not({_is_field_type(i)}), equals({_db(i)}.mode, 'connectionString'))]"
    name_rules = []
    if i == 1:
        name_rules.append(
            {
                "isValid": ENTRA,
                "message": "Your own databases require Microsoft Entra ID sign-in. Go back to the "
                "Identity step and fill in the issuer URL and the application (client) ID or "
                "audience.",
            }
        )
    for j in range(1, i):
        name_rules.append(
            {
                "isValid": f"[not(equals({_db(i)}.name, {_db(j)}.name))]",
                "message": f"Database {j} already uses this name; each database needs its own.",
            }
        )
    elements = [
        _textbox(
            "name",
            "Name",
            "How models and agents refer to this database, such as sales or erp. Lowercase "
            "letters, digits and underscores."
            + (" The first database is the default." if i == 1 else ""),
            "^[a-z][a-z0-9_]{0,30}$",
            "Start with a lowercase letter; then lowercase letters, digits and underscores, up to 31 characters.",
            required=True,
            default="main" if i == 1 else f"db{i}",
            extra=name_rules,
        ),
        {
            "name": "type",
            "type": "Microsoft.Common.DropDown",
            "label": "Database type",
            "defaultValue": TYPES[0][0],
            "toolTip": "Snowflake, Databricks and Trino connect with a connection string.",
            "constraints": {
                "allowedValues": [{"label": label, "value": value} for label, value in TYPES],
                "required": True,
            },
        },
        {
            "name": "mode",
            "type": "Microsoft.Common.OptionsGroup",
            "label": "Connect with",
            "defaultValue": "Host and login",
            "toolTip": "A connection string can be a JDBC URL, an ADO.NET string or the native URI.",
            "constraints": {
                "allowedValues": [
                    {"label": "Host and login", "value": "fields"},
                    {"label": "Connection string", "value": "connectionString"},
                ],
                "required": True,
            },
            "visible": f"[{_is_field_type(i)}]",
        },
        _textbox(
            "host",
            "Host",
            "Server host name or IP address, such as myserver.postgres.database.azure.com or "
            "myserver.database.windows.net. The container must be able to reach it over the network.",
            "^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$",
            "A host name or IPv4 address: letters, digits, dots and hyphens, starting and ending with a letter or digit.",
            required=True,
            visible=fields,
        ),
        _textbox(
            "port",
            "Port (optional)",
            "Leave empty for the default: 5432 PostgreSQL, 1433 SQL Server, 3306 MySQL, 1521 Oracle.",
            "^$|^[0-9]{1,5}$",
            "Must be empty, or a port number.",
            required=False,
            visible=fields,
        ),
        _textbox(
            "database",
            "Database (service name for Oracle)",
            "The name of the database to read; for Oracle, the service name, such as FREEPDB1.",
            "^[^\\s/?#;]{1,128}$",
            "1 to 128 characters, without spaces, '/', '?', '#' or ';'.",
            required=True,
            visible=fields,
        ),
        _textbox(
            "user",
            "User",
            "A login that can read the tables to model. Cosmos Semantic only runs read-only "
            "queries; a dedicated read-only login is still recommended.",
            "^[^\\s]{1,128}$",
            "1 to 128 characters, without spaces.",
            required=True,
            visible=fields,
        ),
        _password(
            "password",
            "Password",
            "Stored only as a secret in this deployment's Key Vault. At least 12 characters: if "
            "the login's password is shorter, create a dedicated read-only login for Cosmos Semantic.",
            "^.{12,128}$",
            "The password must be 12 to 128 characters long.",
            required=True,
            visible=fields,
        ),
        _textbox(
            "schema",
            "Schema (optional)",
            "The schema whose tables to model. Leave empty for the default: public for "
            "PostgreSQL, dbo for SQL Server.",
            "^$|^[A-Za-z_][A-Za-z0-9_$]{0,127}$",
            "Must be empty, or a schema name: letters, digits, underscores and $, not starting with a digit.",
            required=False,
            visible=fields,
        ),
        _password(
            "connectionString",
            "Connection string",
            "A JDBC URL such as jdbc:postgresql://host:5432/db?user=reader, an ADO.NET string "
            "from the Azure portal, or the native URI. Stored only as a secret in this "
            "deployment's Key Vault. Driver properties outside the documented list are refused.",
            "^[^\\r\\n]{12,4096}$",
            "12 to 4096 characters, on one line.",
            required=True,
            visible=by_string,
        ),
        _textbox(
            "csUser",
            "User (if not in the connection string)",
            "Fills in or replaces the user of the connection string. Leave empty when the string has one.",
            "^$|^[^\\s]{1,128}$",
            "Must be empty, or 1 to 128 characters without spaces.",
            required=False,
            visible=by_string,
        ),
        _password(
            "csPassword",
            "Password (if not in the connection string)",
            "Fills in or replaces the password, or the Databricks token, of the connection "
            "string. Stored only as a secret in this deployment's Key Vault.",
            "^$|^.{12,512}$",
            "Must be empty, or 12 to 512 characters.",
            required=False,
            visible=by_string,
        ),
    ]
    visible = f"[and(equals({MODE}, 'databases'), greaterOrEquals(int({STEP}.databaseCount), {i}))]"
    return {
        "name": f"database{i}",
        "type": "Microsoft.Common.Section",
        "label": f"Database {i}" + (" (default)" if i == 1 else ""),
        "elements": elements,
        "visible": visible,
    }


def data_source_step() -> dict:
    return {
        "name": "dataSource",
        "label": "Data source",
        "elements": [
            {
                "name": "dataSourceInfo",
                "type": "Microsoft.Common.TextBlock",
                "options": {"text": INFO},
            },
            {
                "name": "dataSourceMode",
                "type": "Microsoft.Common.OptionsGroup",
                "label": "Data",
                "defaultValue": "Demo data (e-commerce sample)",
                "toolTip": "Demo data needs no database. My databases connects your own.",
                "constraints": {
                    "allowedValues": [
                        {"label": "Demo data (e-commerce sample)", "value": "demo"},
                        {"label": "My databases", "value": "databases"},
                    ],
                    "required": True,
                },
            },
            {
                "name": "databaseCount",
                "type": "Microsoft.Common.DropDown",
                "label": "Number of databases",
                "defaultValue": "1",
                "toolTip": f"Up to {MAX_DATABASES}. Each one gets its own section below.",
                "constraints": {
                    "allowedValues": [
                        {"label": str(n), "value": str(n)} for n in range(1, MAX_DATABASES + 1)
                    ],
                    "required": True,
                },
                "visible": f"[equals({MODE}, 'databases')]",
            },
            *(database_section(i) for i in range(1, MAX_DATABASES + 1)),
        ],
    }


ITEM_FIELDS = (
    "name",
    "type",
    "mode",
    "host",
    "port",
    "database",
    "user",
    "password",
    "schema",
    "connectionString",
    "csUser",
    "csPassword",
)


def data_sources_output() -> dict:
    """One secure object, {items}: the portal evaluates each expression of the literal.

    A section cannot be referenced as a whole (steps('dataSource').database1 fails), so every
    field is named. main.bicep reads it only when dataSourceMode is databases. The count goes
    in its own output, dataSourceCount: arm-ttk ("Allowed Values Should Actually Be Allowed",
    enforced by certification) checks a dropdown against the parameter it feeds, and the
    dataSources default {} is not one of databaseCount's values.
    """
    return {
        "items": [
            {key: f"[{_db(i)}.{key}]" for key in ITEM_FIELDS} for i in range(1, MAX_DATABASES + 1)
        ],
    }


def build(ui: dict) -> dict:
    steps = ui["parameters"]["steps"]
    index = next(n for n, s in enumerate(steps) if s["name"] == "dataSource")
    steps[index] = data_source_step()
    outputs = ui["parameters"]["outputs"]
    for key in [k for k in outputs if k.startswith("dataSource")]:
        del outputs[key]
    outputs["dataSourceMode"] = f"[{MODE}]"
    outputs["dataSourceCount"] = f"[{STEP}.databaseCount]"
    outputs["dataSources"] = data_sources_output()
    return ui


def render(ui: dict) -> str:
    return json.dumps(ui, indent=2, ensure_ascii=False) + "\n"


def main() -> int:
    ui = json.loads(PATH.read_text(encoding="utf-8"))
    text = render(build(ui))
    if "--check" in sys.argv:
        return 0 if PATH.read_text(encoding="utf-8") == text else 1
    PATH.write_bytes(text.encode("utf-8"))
    print(f"wrote {PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
