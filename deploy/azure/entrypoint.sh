#!/bin/sh
# Starts `cosmos serve`. Falls back to --allow-anonymous when neither OIDC
# (COSMOS_OIDC_ISSUER) nor development API keys (COSMOS_DEV_API_KEYS) are
# configured, so the demo image boots with no identity wiring. Production
# deployments set COSMOS_OIDC_ISSUER/COSMOS_OIDC_AUDIENCE (Microsoft Entra ID)
# and drop the anonymous fallback.
#
# Data source: without COSMOS_DATA_SOURCE_TYPE, the baked-in e-commerce demo
# (semantic/ and connections.yml in /app). With it, the customer's own database
# (main.bicep, dataSourceMode 'customer'): a connections.yml and an empty
# starter model are written to COSMOS_RUNTIME_DIR, never over the demo files.
# The password arrives as COSMOS_DATA_SOURCE_PASSWORD (a Key Vault reference);
# the connection URI is built in memory and exported as COSMOS_DATA_SOURCE_URI,
# which connections.yml names as ${COSMOS_DATA_SOURCE_URI}. Neither is written
# to disk or printed.
set -eu

model=semantic
connections=connections.yml

if [ -n "${COSMOS_DATA_SOURCE_TYPE:-}" ]; then
    case "$COSMOS_DATA_SOURCE_TYPE" in
        postgres) default_schema=public ;;
        sqlserver) default_schema=dbo ;;
        *)
            echo "COSMOS_DATA_SOURCE_TYPE must be postgres or sqlserver" >&2
            exit 1
            ;;
    esac
    for var in COSMOS_DATA_SOURCE_HOST COSMOS_DATA_SOURCE_DATABASE \
        COSMOS_DATA_SOURCE_USER COSMOS_DATA_SOURCE_PASSWORD; do
        eval "value=\${$var:-}"
        if [ -z "$value" ]; then
            echo "$var is not set; it is required with COSMOS_DATA_SOURCE_TYPE" >&2
            exit 1
        fi
    done
    unset value

    # Python quotes every part of the URI, so a password with @, : or / works.
    COSMOS_DATA_SOURCE_URI=$(python3 -c '
import os
from urllib.parse import quote

env = os.environ
kind = env["COSMOS_DATA_SOURCE_TYPE"]
scheme = {"postgres": "postgresql", "sqlserver": "mssql+pymssql"}[kind]
port = env.get("COSMOS_DATA_SOURCE_PORT") or {"postgres": "5432", "sqlserver": "1433"}[kind]
user = quote(env["COSMOS_DATA_SOURCE_USER"], safe="")
password = quote(env["COSMOS_DATA_SOURCE_PASSWORD"], safe="")
database = quote(env["COSMOS_DATA_SOURCE_DATABASE"], safe="")
host = env["COSMOS_DATA_SOURCE_HOST"]
print(f"{scheme}://{user}:{password}@{host}:{port}/{database}")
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
    echo "Data source: $COSMOS_DATA_SOURCE_TYPE database ${COSMOS_DATA_SOURCE_DATABASE} on ${COSMOS_DATA_SOURCE_HOST}, as ${COSMOS_DATA_SOURCE_USER}."
    echo "The model is empty. Next step: cosmos bootstrap --connections connections.yml --schema $schema --output semantic/model.yml (see deploy/azure/README.md)."
fi

set -- serve --host 0.0.0.0 --port 8080 --model "$model" --connections "$connections"

if [ -z "${COSMOS_OIDC_ISSUER:-}" ] && [ -z "${COSMOS_DEV_API_KEYS:-}" ]; then
    set -- "$@" --allow-anonymous
fi

exec cosmos "$@"
