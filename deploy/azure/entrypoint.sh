#!/bin/sh
# Starts `cosmos serve`. With the demo, falls back to --allow-anonymous when
# neither OIDC (COSMOS_OIDC_ISSUER) nor development API keys
# (COSMOS_DEV_API_KEYS) are configured, so the demo image boots with no
# identity wiring. Production deployments set
# COSMOS_OIDC_ISSUER/COSMOS_OIDC_AUDIENCE (Microsoft Entra ID) and drop the
# anonymous fallback.
#
# Data source: without COSMOS_DATA_SOURCES or COSMOS_DATA_SOURCE_TYPE, the baked-in e-commerce demo
# (semantic/ and connections.yml in /app). With it, the customer's own database
# (main.bicep, dataSourceMode 'customer', the single database of package 1.1.0):
# - Microsoft Entra ID is required (COSMOS_OIDC_ISSUER and COSMOS_OIDC_AUDIENCE)
#   and --allow-anonymous is never passed, since the ingress is public;
# - the connection is encrypted: sslmode=require for postgres
#   (COSMOS_DATA_SOURCE_SSLMODE), encryption=require for sqlserver
#   (COSMOS_DATA_SOURCE_ENCRYPTION);
# - a connections.yml and an empty starter model are written to
#   COSMOS_RUNTIME_DIR, never over the demo files.
# The password arrives as COSMOS_DATA_SOURCE_PASSWORD (a Key Vault reference);
# the connection URI is built in memory and exported as COSMOS_DATA_SOURCE_URI,
# which connections.yml names as ${COSMOS_DATA_SOURCE_URI}. Neither is written
# to disk or printed.
set -eu

# Several databases (the wizard of package 1.2.0 and later): COSMOS_DATA_SOURCES lists them
# and COSMOS_DS_SECRET_<i> holds each password or connection string (Key Vault references).
# cosmos_semantic.azure_runtime validates them, writes connections.yml with every secret left in
# the environment, and execs `cosmos serve` itself; see its docstring.
if [ -n "${COSMOS_DATA_SOURCES:-}" ]; then
    exec python3 -m cosmos_semantic.azure_runtime
fi

fail() {
    printf '%s\n' "$1" >&2
    exit 1
}

model=semantic
connections=connections.yml
customer=false

if [ -n "${COSMOS_DATA_SOURCE_TYPE:-}" ]; then
    customer=true
    case "$COSMOS_DATA_SOURCE_TYPE" in
        postgres) default_schema=public ;;
        sqlserver) default_schema=dbo ;;
        *) fail "COSMOS_DATA_SOURCE_TYPE must be postgres or sqlserver" ;;
    esac
    if [ -z "${COSMOS_OIDC_ISSUER:-}" ] || [ -z "${COSMOS_OIDC_AUDIENCE:-}" ]; then
        fail "Your own database requires Microsoft Entra ID sign-in: set COSMOS_OIDC_ISSUER and COSMOS_OIDC_AUDIENCE (the Identity step of the deployment). The instance never serves a customer database anonymously."
    fi
    for var in COSMOS_DATA_SOURCE_HOST COSMOS_DATA_SOURCE_DATABASE \
        COSMOS_DATA_SOURCE_USER COSMOS_DATA_SOURCE_PASSWORD; do
        eval "value=\${$var:-}"
        if [ -z "$value" ]; then
            fail "$var is not set; it is required with COSMOS_DATA_SOURCE_TYPE"
        fi
    done
    unset value

    # The same rules as the deployment wizard. Each `case` rejects any
    # character outside the allowed set, newlines included.
    case "$COSMOS_DATA_SOURCE_HOST" in
        *[!A-Za-z0-9.-]*) fail "COSMOS_DATA_SOURCE_HOST may only hold letters, digits, dots and hyphens" ;;
    esac
    case "${COSMOS_DATA_SOURCE_PORT:-}" in
        *[!0-9]*) fail "COSMOS_DATA_SOURCE_PORT must be a number" ;;
        ??????*) fail "COSMOS_DATA_SOURCE_PORT must be a number" ;;
    esac
    case "${COSMOS_DATA_SOURCE_SCHEMA:-}" in
        "") ;;
        [!A-Za-z_]* | *[!A-Za-z0-9_\$]*)
            fail "COSMOS_DATA_SOURCE_SCHEMA must be letters, digits, underscores and \$, not starting with a digit"
            ;;
    esac
    case "${COSMOS_DATA_SOURCE_SSLMODE:=require}" in
        disable | allow | prefer | require | verify-ca | verify-full) ;;
        *) fail "COSMOS_DATA_SOURCE_SSLMODE must be disable, allow, prefer, require, verify-ca or verify-full" ;;
    esac
    case "${COSMOS_DATA_SOURCE_ENCRYPTION:=require}" in
        off | request | require) ;;
        *) fail "COSMOS_DATA_SOURCE_ENCRYPTION must be off, request or require" ;;
    esac
    export COSMOS_DATA_SOURCE_SSLMODE COSMOS_DATA_SOURCE_ENCRYPTION

    # Python quotes every part of the URI, so a password with @, : or / works.
    COSMOS_DATA_SOURCE_URI=$(python3 -c '
import os
from urllib.parse import quote

env = os.environ
kind = env["COSMOS_DATA_SOURCE_TYPE"]
user = quote(env["COSMOS_DATA_SOURCE_USER"], safe="")
password = quote(env["COSMOS_DATA_SOURCE_PASSWORD"], safe="")
database = quote(env["COSMOS_DATA_SOURCE_DATABASE"], safe="")
host = env["COSMOS_DATA_SOURCE_HOST"]
if kind == "postgres":
    port = env.get("COSMOS_DATA_SOURCE_PORT") or "5432"
    tls = "sslmode=" + env["COSMOS_DATA_SOURCE_SSLMODE"]
    scheme = "postgresql"
else:
    port = env.get("COSMOS_DATA_SOURCE_PORT") or "1433"
    tls = "encryption=" + env["COSMOS_DATA_SOURCE_ENCRYPTION"]
    scheme = "mssql+pymssql"
print(f"{scheme}://{user}:{password}@{host}:{port}/{database}?{tls}")
')
    export COSMOS_DATA_SOURCE_URI
    unset COSMOS_DATA_SOURCE_PASSWORD

    runtime="${COSMOS_RUNTIME_DIR:-/tmp/cosmos-semantic}"
    umask 077
    mkdir -p "$runtime/semantic"
    connections="$runtime/connections.yml"
    model="$runtime/semantic"

    cat > "$connections" <<EOF
# Written by entrypoint.sh at start-up from the COSMOS_DATA_SOURCE_* settings.
# The URI, password included, comes from the environment; it is never stored here.
default: database

data_sources:
  database:
    type: $COSMOS_DATA_SOURCE_TYPE
    uri: \${COSMOS_DATA_SOURCE_URI}
EOF

    if [ ! -e "$model/starter.yml" ]; then
        cat > "$model/starter.yml" <<'EOF'
# An empty model: the bundled e-commerce model does not match your tables.
# Draft yours with `cosmos bootstrap` against this database, review it, and
# serve it in place of this file (see deploy/azure/README.md).
version: 1
EOF
    fi

    schema="${COSMOS_DATA_SOURCE_SCHEMA:-$default_schema}"
    printf 'Data source: %s database %s on %s, as %s.\n' "$COSMOS_DATA_SOURCE_TYPE" \
        "$COSMOS_DATA_SOURCE_DATABASE" "$COSMOS_DATA_SOURCE_HOST" "$COSMOS_DATA_SOURCE_USER"
    printf '%s\n' "The model is empty. Next step: cosmos bootstrap --connections connections.yml --schema $schema --output semantic/model.yml (see deploy/azure/README.md)."
fi

set -- serve --host 0.0.0.0 --port 8080 --model "$model" --connections "$connections"

if [ "$customer" = false ] && [ -z "${COSMOS_OIDC_ISSUER:-}" ] && [ -z "${COSMOS_DEV_API_KEYS:-}" ]; then
    set -- "$@" --allow-anonymous
fi

exec cosmos "$@"
