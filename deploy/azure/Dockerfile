# Demo image for the Azure Marketplace Managed Application offer (ADR 0010).
# Bakes in the e-commerce example model and a DuckDB demo dataset, so the
# Managed Application deploys into a working `cosmos serve` with no external
# database. With the deployment wizard's "My databases", entrypoint.sh writes a
# connections.yml for the customer's own databases at start-up instead
# (PostgreSQL, SQL Server, MySQL/MariaDB, Oracle, Snowflake, Databricks, Trino),
# which is why those drivers are installed too; see deploy/azure/README.md.
#
# Builds from this repository checkout rather than the published PyPI package:
# the example model under examples/ecommerce follows the engine's current
# (sometimes unreleased) authoring format, so the two must stay in lockstep.
# Once a PyPI release matches the example model in use, this can switch to
# `pip install "cosmos-semantic[...]==X.Y.Z"` instead.

# The console (ADR 0012) is a static Next.js export. Its build output is git-ignored, so it is
# built here rather than taken from whatever the build machine has in src/ (image 0.8.0 first
# shipped without it: /console answered "The console is not built in this installation").
FROM node:22-slim AS console
WORKDIR /build/console
COPY console/package.json console/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY console ./
RUN mkdir -p /build/src/cosmos_semantic     && npm run build     && test -f /build/src/cosmos_semantic/console_dist/index.html

FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 cosmos
WORKDIR /app

COPY pyproject.toml README.md LICENSE NOTICE ./
COPY src ./src
COPY --from=console /build/src/cosmos_semantic/console_dist ./src/cosmos_semantic/console_dist

RUN pip install --no-cache-dir ".[server,duckdb,postgres,sqlserver,mysql,oracle,snowflake,databricks,trino,testdata]"
RUN python -c "import cosmos_semantic, pathlib, sys; sys.exit(0 if (pathlib.Path(cosmos_semantic.__file__).parent / 'console_dist' / 'index.html').exists() else 'console missing from the image')"

COPY examples/ecommerce/semantic ./semantic
COPY examples/ecommerce/connections.yml ./connections.yml
COPY deploy/azure/entrypoint.sh ./entrypoint.sh

RUN chmod +x ./entrypoint.sh \
    && cosmos demo-data -c connections.yml \
    && chown -R cosmos:cosmos /app

USER cosmos

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8080/healthz || exit 1

ENTRYPOINT ["./entrypoint.sh"]
