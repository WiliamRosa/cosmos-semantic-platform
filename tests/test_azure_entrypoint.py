"""``deploy/azure/entrypoint.sh``: the demo by default, the customer's database when the
Managed Application passes ``COSMOS_DATA_SOURCE_*`` settings.

Each test runs the real script with ``sh`` and a fake ``cosmos`` on ``PATH`` that records
its arguments and environment, so nothing is served and no database is needed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cosmos_semantic.connectors import load_connections
from cosmos_semantic.loader import load_project

ENTRYPOINT = Path(__file__).resolve().parents[1] / "deploy" / "azure" / "entrypoint.sh"

pytestmark = pytest.mark.skipif(
    os.name == "nt" or shutil.which("sh") is None, reason="needs a POSIX shell"
)

# Characters that would break a URI written without quoting.
PASSWORD = "p@ss:w/rd#?%&12345"

FAKE_COSMOS = """#!/bin/sh
printf '%s\\n' "$@" > "$FAKE_OUT/args"
env > "$FAKE_OUT/env"
"""


def run(tmp_path: Path, **env: str) -> tuple[subprocess.CompletedProcess, list[str], dict]:
    """Run the entrypoint in an empty working directory; return what `cosmos` received."""
    bin_dir, out, work = tmp_path / "bin", tmp_path / "out", tmp_path / "work"
    for d in (bin_dir, out, work):
        d.mkdir(exist_ok=True)
    cosmos = bin_dir / "cosmos"
    cosmos.write_text(FAKE_COSMOS, encoding="utf-8")
    cosmos.chmod(0o755)
    # A wrapper, not a symlink: a symlinked interpreter loses its virtual environment, and
    # with it cosmos_semantic, which the several-databases path imports.
    python3 = bin_dir / "python3"
    python3.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    python3.chmod(0o755)
    base = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "FAKE_OUT": str(out),
        "COSMOS_RUNTIME_DIR": str(tmp_path / "runtime"),
    }
    proc = subprocess.run(
        ["sh", str(ENTRYPOINT)],
        cwd=work,
        env={**base, **env},
        capture_output=True,
        text=True,
        timeout=60,
    )
    args, seen = [], {}
    if (out / "args").exists():
        args = (out / "args").read_text(encoding="utf-8").splitlines()
        for line in (out / "env").read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            seen[name] = value
    return proc, args, seen


def customer(**overrides: str) -> dict[str, str]:
    return {
        "COSMOS_DATA_SOURCE_TYPE": "postgres",
        "COSMOS_DATA_SOURCE_HOST": "db.example.com",
        "COSMOS_DATA_SOURCE_PORT": "",
        "COSMOS_DATA_SOURCE_DATABASE": "sales",
        "COSMOS_DATA_SOURCE_USER": "cosmos_reader",
        "COSMOS_DATA_SOURCE_SCHEMA": "",
        "COSMOS_DATA_SOURCE_PASSWORD": PASSWORD,
        "COSMOS_OIDC_ISSUER": "https://login.microsoftonline.com/tenant/v2.0",
        "COSMOS_OIDC_AUDIENCE": "api://cosmos-semantic",
        **overrides,
    }


def test_demo_is_unchanged(tmp_path):
    proc, args, _ = run(tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert args == [
        "serve",
        "--host",
        "0.0.0.0",
        "--port",
        "8080",
        "--model",
        "semantic",
        "--connections",
        "connections.yml",
        "--allow-anonymous",
    ]
    assert not (tmp_path / "runtime").exists()


def test_identity_drops_anonymous(tmp_path):
    _, args, _ = run(tmp_path, COSMOS_OIDC_ISSUER="https://login.microsoftonline.com/t/v2.0")
    assert "--allow-anonymous" not in args


def test_customer_database_postgres(tmp_path):
    proc, args, seen = run(tmp_path, **customer())
    assert proc.returncode == 0, proc.stderr
    runtime = tmp_path / "runtime"
    connections, model = runtime / "connections.yml", runtime / "semantic"
    assert args[args.index("--connections") + 1] == str(connections)
    assert args[args.index("--model") + 1] == str(model)
    assert "--allow-anonymous" not in args

    # The password is nowhere on disk, in the output, or as its own variable.
    for path in runtime.rglob("*"):
        if path.is_file():
            assert "p@ss" not in path.read_text(encoding="utf-8"), path
    assert "p@ss" not in proc.stdout + proc.stderr
    assert "COSMOS_DATA_SOURCE_PASSWORD" not in seen

    # The URI lives in the environment only, with every part quoted.
    uri = seen["COSMOS_DATA_SOURCE_URI"]
    assert (
        uri
        == "postgresql://cosmos_reader:p%40ss%3Aw%2Frd%23%3F%25%2612345@db.example.com:5432/sales"
        "?sslmode=require"
    )
    assert "${COSMOS_DATA_SOURCE_URI}" in connections.read_text(encoding="utf-8")
    os.environ["COSMOS_DATA_SOURCE_URI"] = uri
    try:
        conns = load_connections(connections)
    finally:
        del os.environ["COSMOS_DATA_SOURCE_URI"]
    assert conns.default == "database"
    assert conns.data_sources["database"].type == "postgres"
    assert conns.data_sources["database"].uri == uri

    # An empty starter model, which `cosmos serve` accepts.
    project = load_project(model)
    assert project.semantic_models == [] and project.metrics == []
    assert "cosmos bootstrap" in proc.stdout and "--schema public" in proc.stdout


def test_customer_database_sqlserver(tmp_path):
    env = customer(
        COSMOS_DATA_SOURCE_TYPE="sqlserver",
        COSMOS_DATA_SOURCE_HOST="srv.database.windows.net",
        COSMOS_DATA_SOURCE_SCHEMA="sales",
    )
    proc, _, seen = run(tmp_path, **env)
    assert proc.returncode == 0, proc.stderr
    assert seen["COSMOS_DATA_SOURCE_URI"].startswith("mssql+pymssql://cosmos_reader:")
    assert seen["COSMOS_DATA_SOURCE_URI"].endswith(
        "@srv.database.windows.net:1433/sales?encryption=require"
    )
    text = (tmp_path / "runtime" / "connections.yml").read_text(encoding="utf-8")
    assert "type: sqlserver" in text
    assert "--schema sales" in proc.stdout


def test_explicit_port(tmp_path):
    _, _, seen = run(tmp_path, **customer(COSMOS_DATA_SOURCE_PORT="6432"))
    assert "@db.example.com:6432/sales?" in seen["COSMOS_DATA_SOURCE_URI"]


def test_postgres_tls_mode_is_explicit(tmp_path):
    _, _, seen = run(tmp_path, **customer(COSMOS_DATA_SOURCE_SSLMODE="verify-full"))
    assert seen["COSMOS_DATA_SOURCE_URI"].endswith("?sslmode=verify-full")


def test_sqlserver_encryption_is_explicit(tmp_path):
    env = customer(COSMOS_DATA_SOURCE_TYPE="sqlserver", COSMOS_DATA_SOURCE_ENCRYPTION="off")
    _, _, seen = run(tmp_path, **env)
    assert seen["COSMOS_DATA_SOURCE_URI"].endswith("?encryption=off")


@pytest.mark.parametrize(
    "missing",
    [
        {"COSMOS_OIDC_ISSUER": "", "COSMOS_OIDC_AUDIENCE": ""},
        {"COSMOS_OIDC_AUDIENCE": ""},
        {"COSMOS_OIDC_ISSUER": ""},
        # Development API keys are not enough for a customer's database either.
        {"COSMOS_OIDC_ISSUER": "", "COSMOS_OIDC_AUDIENCE": "", "COSMOS_DEV_API_KEYS": "k:alice"},
    ],
)
def test_customer_database_requires_entra_id(tmp_path, missing):
    proc, args, _ = run(tmp_path, **customer(**missing))
    assert proc.returncode != 0
    assert "requires Microsoft Entra ID" in proc.stderr
    assert args == []


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"COSMOS_DATA_SOURCE_PASSWORD": ""}, "COSMOS_DATA_SOURCE_PASSWORD is not set"),
        ({"COSMOS_DATA_SOURCE_HOST": ""}, "COSMOS_DATA_SOURCE_HOST is not set"),
        ({"COSMOS_DATA_SOURCE_TYPE": "oracle"}, "must be postgres or sqlserver"),
        ({"COSMOS_DATA_SOURCE_HOST": "db.example.com/x?y"}, "COSMOS_DATA_SOURCE_HOST may only"),
        ({"COSMOS_DATA_SOURCE_HOST": "db\nexample"}, "COSMOS_DATA_SOURCE_HOST may only"),
        ({"COSMOS_DATA_SOURCE_PORT": "54a"}, "COSMOS_DATA_SOURCE_PORT must be a number"),
        ({"COSMOS_DATA_SOURCE_PORT": "123456"}, "COSMOS_DATA_SOURCE_PORT must be a number"),
        ({"COSMOS_DATA_SOURCE_SCHEMA": "9sales"}, "COSMOS_DATA_SOURCE_SCHEMA must be"),
        ({"COSMOS_DATA_SOURCE_SCHEMA": "sales; drop"}, "COSMOS_DATA_SOURCE_SCHEMA must be"),
        ({"COSMOS_DATA_SOURCE_SSLMODE": "bogus"}, "COSMOS_DATA_SOURCE_SSLMODE must be"),
        ({"COSMOS_DATA_SOURCE_ENCRYPTION": "maybe"}, "COSMOS_DATA_SOURCE_ENCRYPTION must be"),
    ],
)
def test_incomplete_settings_fail_clearly(tmp_path, overrides, message):
    proc, args, _ = run(tmp_path, **customer(**overrides))
    assert proc.returncode != 0
    assert message in proc.stderr
    assert args == []


def test_several_databases_go_through_azure_runtime(tmp_path):
    """COSMOS_DATA_SOURCES (package 1.2.0) hands over to cosmos_semantic.azure_runtime."""
    import json

    items = [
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
    ]
    proc, args, seen = run(
        tmp_path,
        COSMOS_OIDC_ISSUER="https://login.microsoftonline.com/tenant/v2.0",
        COSMOS_OIDC_AUDIENCE="api://cosmos-semantic",
        COSMOS_DATA_SOURCES=json.dumps(items),
        COSMOS_DS_SECRET_0=PASSWORD,
        COSMOS_DS_SECRET_1="jdbc:sqlserver://erp.local:1433;databaseName=erp;user=r;password=Erp-Pass-123",
    )
    assert proc.returncode == 0, proc.stderr
    assert args[:1] == ["serve"]
    assert "--allow-anonymous" not in args
    assert "COSMOS_DS_SECRET_0" not in seen and "COSMOS_DS_SECRET_1" not in seen
    assert "erp.local:1433/erp" in seen["COSMOS_DS_1_URI"]
    assert PASSWORD not in proc.stdout + proc.stderr
    assert "Erp-Pass-123" not in proc.stdout + proc.stderr
    connections = tmp_path / "runtime" / "connections.yml"
    assert "Erp-Pass-123" not in connections.read_text(encoding="utf-8")
    os.environ.update({k: v for k, v in seen.items() if k.startswith("COSMOS_DS_")})
    try:
        conns = load_connections(connections)
    finally:
        for k in [k for k in os.environ if k.startswith("COSMOS_DS_")]:
            del os.environ[k]
    assert conns.default == "sales"
    assert set(conns.data_sources) == {"sales", "erp"}


def test_several_databases_require_entra_id(tmp_path):
    proc, args, _ = run(tmp_path, COSMOS_DATA_SOURCES='[{"name": "a", "type": "postgres"}]')
    assert proc.returncode == 1
    assert args == []
    assert "Microsoft Entra ID" in proc.stderr
