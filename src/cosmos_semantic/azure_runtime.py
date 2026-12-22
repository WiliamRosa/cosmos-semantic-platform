"""Start-up of the Azure Marketplace container with the customer's own databases (several of them).

``deploy/azure/entrypoint.sh`` runs ``python3 -m cosmos_semantic.azure_runtime`` when the
deployment passes ``COSMOS_DATA_SOURCES``:

- ``COSMOS_DATA_SOURCES``: a JSON list of the non-secret settings of each database, in the order
  of the wizard: ``name``, ``type``, ``mode`` (``fields`` or ``connectionString``), ``host``,
  ``port``, ``database``, ``user``, ``schema``. The first one is the default source.
- ``COSMOS_DS_SECRET_<i>``: the password (fields) or the connection string of item ``i``, a Key
  Vault reference.
- ``COSMOS_DS_PASSWORD_<i>``: optional, the password that goes with a connection string that has
  none.

It writes ``connections.yml`` and an empty starter model to ``COSMOS_RUNTIME_DIR``. Every secret
stays in the environment: ``connections.yml`` names it as ``${COSMOS_DS_<i>_URI}`` (or
``_PASSWORD`` / ``_TOKEN``), and the raw ``COSMOS_DS_SECRET_*`` variables are removed before
``cosmos serve`` starts. Nothing secret is printed. Microsoft Entra ID is required, since the
ingress is public.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import yaml

from .connection_strings import (
    DEFAULT_SCHEMAS,
    FIELD_TYPES,
    SUPPORTED_TYPES,
    ConnectionStringError,
    from_fields,
    parse_connection_string,
)

MAX_SOURCES = 10
NAME = re.compile(r"^[a-z][a-z0-9_]{0,30}$")

STARTER = """\
# An empty model: the bundled e-commerce model does not match your tables.
# Draft yours with `cosmos bootstrap` against one of your databases, review it,
# and serve it in place of this file (see deploy/azure/README.md).
version: 1
"""


class StartupError(Exception):
    """A setting that stops the container from starting; the message is safe to print."""


def build(env: dict[str, str]) -> tuple[dict, dict[str, str], list[str]]:
    """The connections file, the secret environment variables it names, and lines to print."""
    if not env.get("COSMOS_OIDC_ISSUER") or not env.get("COSMOS_OIDC_AUDIENCE"):
        raise StartupError(
            "Your own databases require Microsoft Entra ID sign-in: set COSMOS_OIDC_ISSUER and "
            "COSMOS_OIDC_AUDIENCE (the Identity step of the deployment). The instance never serves "
            "a customer database anonymously."
        )
    try:
        items = json.loads(env.get("COSMOS_DATA_SOURCES", ""))
    except json.JSONDecodeError:
        raise StartupError("COSMOS_DATA_SOURCES is not valid JSON") from None
    if not isinstance(items, list) or not items:
        raise StartupError("COSMOS_DATA_SOURCES must list at least one database")
    if len(items) > MAX_SOURCES:
        raise StartupError(f"COSMOS_DATA_SOURCES lists more than {MAX_SOURCES} databases")

    sources: dict[str, dict] = {}
    secrets: dict[str, str] = {}
    lines: list[str] = []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise StartupError(f"database {i + 1}: not an object")
        name = str(item.get("name") or "").strip()
        where = f"database {i + 1} ({name or 'no name'})"
        if not NAME.match(name):
            raise StartupError(
                f"{where}: the name must start with a lowercase letter and hold only lowercase "
                "letters, digits and underscores (up to 31)"
            )
        if name in sources:
            raise StartupError(f"{where}: the name {name!r} is used twice")
        kind = str(item.get("type") or "")
        if kind not in SUPPORTED_TYPES:
            raise StartupError(f"{where}: the type must be one of {', '.join(SUPPORTED_TYPES)}")
        mode = str(item.get("mode") or "fields")
        if kind not in FIELD_TYPES:
            mode = "connectionString"
        secret = env.get(f"COSMOS_DS_SECRET_{i}", "")
        try:
            if mode == "connectionString":
                source = parse_connection_string(
                    kind,
                    secret,
                    user=str(item.get("user") or "") or None,
                    password=env.get(f"COSMOS_DS_PASSWORD_{i}") or None,
                )
            elif mode == "fields":
                source = from_fields(
                    kind,
                    host=str(item.get("host") or ""),
                    port=str(item.get("port") or ""),
                    database=str(item.get("database") or ""),
                    user=str(item.get("user") or ""),
                    password=secret,
                    schema=str(item.get("schema") or ""),
                )
            else:
                raise StartupError(f"{where}: mode must be fields or connectionString")
        except ConnectionStringError as e:
            raise StartupError(f"{where}: {e}") from None

        config: dict = {"type": source.type}
        if source.uri:
            var = f"COSMOS_DS_{i}_URI"
            secrets[var] = source.uri
            config["uri"] = f"${{{var}}}"
        if source.options:
            options = dict(source.options)
            for key, suffix in (("password", "PASSWORD"), ("access_token", "TOKEN")):
                if options.get(key):
                    var = f"COSMOS_DS_{i}_{suffix}"
                    secrets[var] = options[key]
                    options[key] = f"${{{var}}}"
            config["options"] = options
        sources[name] = config
        default = " (default)" if i == 0 else ""
        lines.append(f"Data source {name}{default}: {source.describe()}.")
        if i == 0:
            schema = source.schema or DEFAULT_SCHEMAS.get(kind, "")
            hint = (
                "The model is empty. Next step: cosmos bootstrap --connections connections.yml "
                f"--source {name}{f' --schema {schema}' if schema else ''} "
                "--output semantic/model.yml (see deploy/azure/README.md)."
            )
    lines.append(hint)
    return {"default": next(iter(sources)), "data_sources": sources}, secrets, lines


def main() -> int:
    env = dict(os.environ)
    try:
        connections, secrets, lines = build(env)
    except StartupError as e:
        print(str(e), file=sys.stderr)
        return 1
    runtime = Path(env.get("COSMOS_RUNTIME_DIR") or "/tmp/cosmos-semantic")
    os.umask(0o077)
    model = runtime / "semantic"
    model.mkdir(parents=True, exist_ok=True)
    path = runtime / "connections.yml"
    header = (
        "# Written at start-up from COSMOS_DATA_SOURCES. Passwords, tokens and connection\n"
        "# strings come from the environment; they are never stored here.\n"
    )
    path.write_text(header + yaml.safe_dump(connections, sort_keys=False), encoding="utf-8")
    if not (model / "starter.yml").exists():
        (model / "starter.yml").write_text(STARTER, encoding="utf-8")
    for line in lines:
        print(line)
    for key in list(env):
        if key.startswith(("COSMOS_DS_SECRET_", "COSMOS_DS_PASSWORD_")):
            del env[key]
    env.update(secrets)
    args = [
        "cosmos",
        "serve",
        "--host",
        "0.0.0.0",
        "--port",
        "8080",
        "--model",
        str(model),
        "--connections",
        str(path),
    ]
    sys.stdout.flush()  # exec replaces the process: unflushed output would be lost
    os.execvpe("cosmos", args, env)
    return 0  # not reached


if __name__ == "__main__":
    sys.exit(main())
