# Contributing to Cosmos Semantic

Thank you for helping. Cosmos Semantic is source-available under the Business Source License 1.1 ([ADR 0020](docs/decisions/0020-business-source-license.md)). You contribute under the Developer Certificate of Origin, and your contribution is licensed to the project under the Apache License 2.0, which lets it ship as part of the BSL work; your notices are kept.

## Where to start

- Issues labelled [`good first issue`](https://github.com/WiliamRosa/cosmos-semantic-platform/labels/good%20first%20issue) are small and self-contained, and each one says which files to touch and how to test it. Comment on the issue before you start, so two people do not work on the same one.
- Trying Cosmos Semantic on a real model and reporting where the numbers or the import disagree with your current tool is one of the most useful contributions. The [bug report](https://github.com/WiliamRosa/cosmos-semantic-platform/issues/new?template=bug_report.yml) form asks for what is needed to reproduce it.
- A change to the authoring format, the planner or a public interface starts with an issue to agree on the design before the code.

## Developer Certificate of Origin

Contributions use the [Developer Certificate of Origin](https://developercertificate.org/) (DCO), not a copyright assignment. Sign off every commit to certify that you wrote the change or have the right to submit it under the project's license:

```bash
git commit -s -m "feat: describe the change"
```

This adds a `Signed-off-by: Your Name <you@example.com>` line. The `dco` check on every pull request fails when a commit lacks it; `git rebase --signoff main` adds the line to every commit of a branch, then force-push the branch.

## Development setup

Requires Python 3.11+, [uv](https://docs.astral.sh/uv/) and Docker (for Postgres and SQL Server).

```bash
uv sync --all-extras
docker compose -p cosmos-semantic -f deploy/docker-compose.yml \
  --profile sqlserver --profile mysql --profile mariadb --profile oracle up -d
# once the Oracle container is healthy:
docker exec -i cosmos-semantic-oracle-1 sqlplus -s system/cosmos@FREEPDB1 < deploy/oracle-setup.sql

export COSMOS_PG_URI=postgresql://cosmos:cosmos@localhost:15432/cosmos
export COSMOS_MSSQL_URI='mssql+pymssql://sa:Cosmos!Passw0rd@localhost:14330/master'
export COSMOS_MYSQL_URI=mysql+pymysql://root:cosmos@127.0.0.1:13306/
export COSMOS_MARIADB_URI=mysql+pymysql://root:cosmos@127.0.0.1:13307/
export COSMOS_ORACLE_DSN=127.0.0.1:11521/FREEPDB1 COSMOS_ORACLE_PASSWORD=cosmos
uv run pytest
```

Without these variables, the database-specific tests are skipped and only DuckDB runs; CI runs Postgres, SQL Server, MySQL, MariaDB and Oracle on every pull request. The Docker credentials are for local tests only, and the containers listen on `127.0.0.1` only.

Databricks is optional and needs a SQL warehouse: set `DATABRICKS_HTTP_PATH`, plus `DATABRICKS_CONFIG_PROFILE` (after `databricks auth login --profile <name>`) or `DATABRICKS_TOKEN` with `DATABRICKS_SERVER_HOSTNAME`. The tests load the example data into the catalog in `DATABRICKS_CATALOG` (default `cosmos_demo`, which must exist). On Git Bash for Windows, also set `MSYS_NO_PATHCONV=1`.

Snowflake is optional too: run [deploy/snowflake-setup.sql](deploy/snowflake-setup.sql) once with your public key, then set `SNOWFLAKE_ACCOUNT`, `SNOWFLAKE_USER`, `SNOWFLAKE_PRIVATE_KEY_FILE`, `SNOWFLAKE_ROLE` and `SNOWFLAKE_WAREHOUSE` (or `SNOWFLAKE_CONNECTION_NAME`). The tests load the example data into `SNOWFLAKE_DATABASE` (default `COSMOS_DEMO`).

BigQuery is optional ([ADR 0016](docs/decisions/0016-bigquery-as-a-data-source.md)). Follow [deploy/bigquery-setup.md](deploy/bigquery-setup.md) for a free sandbox project. Then set `COSMOS_BIGQUERY_PROJECT` and `COSMOS_BIGQUERY_DATASET` (default `cosmos_demo`), log in with `gcloud auth application-default login` or set `COSMOS_BIGQUERY_CREDENTIALS_FILE`, and run `uv run pytest -m bigquery`. Without a project, the local emulator (`--profile bigquery`, `COSMOS_BIGQUERY_ENDPOINT=http://localhost:19050`) checks the SQL against BigQuery's analyzer. A change to the BigQuery dialect still needs the live run before merge.

To see which live tests fail, set `COSMOS_LIVE_SUMMARY` to a file path (DEC-186). At the end of the session pytest writes there the failure and error counts per backend (Databricks, BigQuery, Snowflake or other), then the first 10 failing or erroring test ids, the phase that failed (`ERROR at setup` means the test never ran, often because the connector could not reach the warehouse) and the first line of each error. Before writing, the summary removes secrets and account identifiers on a best-effort basis (patterns cannot recognise every secret): the values of credential-like environment variables (`*TOKEN*`, `*SECRET*`, `*PASSWORD*`, `*PASSPHRASE*`, `*KEY*`, `*CREDENTIAL*`, `*_PWD`, `*_PAT`, `*_URI`, `*_DSN`, and the password inside a URI) and of `DATABRICKS_SERVER_HOSTNAME`, `DATABRICKS_HOST`, `SNOWFLAKE_ACCOUNT`, `SNOWFLAKE_USER` and `COSMOS_BIGQUERY_PROJECT`; access tokens, API keys, JWTs, private keys and `key=value` credentials; URL query strings (signed URLs) and URI user information; email addresses; Databricks and Snowflake hosts; and home directories. A module that fails to import is listed as `ERROR at collect`. The error lines sit in a code block, so nothing in them renders as a mention or a link. The file is removed when a session starts, so a crashed run never leaves an old one. The local runner can attach the file to its `live` comment.

A live backend whose connector cannot be set up stops at once (DEC-199): the first test that needs it errors with one line naming the backend and the reason, such as `databricks: authentication failed: <reason>` (`setup failed` when the error does not read as a credential problem), redacted as above, and every other test of that backend is skipped with the same reason. The session still fails, so a red run stays red. With `COSMOS_LIVE_SUMMARY` set, the stopped backends and their reasons come first in the summary. Fix the login (an expired token, a missing `gcloud auth application-default login`) and run again.

Trino (and Starburst) is optional and in preview (DEC-43). Start the local server with `docker compose -p cosmos-semantic -f deploy/docker-compose.yml --profile trino up -d` (Trino with an in-memory catalog, on localhost only), wait until it is healthy, then set `COSMOS_TRINO_URI=trino://cosmos@localhost:18080/memory` and run `uv run pytest`; `uv run pytest -m trino` runs only the reference queries. The tests load the example data into the schema in `COSMOS_TRINO_SCHEMA` (default `cosmos`). For a Starburst cluster, use `trino://user@host:443/catalog?http_scheme=https` with a catalog that accepts `CREATE TABLE` and set `COSMOS_TRINO_PASSWORD`; never put the password in the URI. CI does not run Trino yet: it covers Trino once the maintainer adds a Trino service to the workflow, so run it locally whenever SQL generation, dialects or connectors change.

## What every change needs

- **Same number everywhere.** Any change to the planner, connectors or SQL generation must keep the reference queries (`reference/`), the divergence zoo and the randomized cross-database test passing on DuckDB, Postgres, SQL Server, MySQL, MariaDB and Oracle. A new feature that computes numbers needs a reference case with hand-written SQL.
- **Tests that outlive today.** A test that writes a fixed timestamp (a check run's `at`, say) and also reads "today" (`local_today`, `date.today()`, `datetime.now()`) requests the `frozen_today` fixture from `tests/conftest.py`, which stops the clock the freshness, trust and health judgments read at 2026-12-24 12:00 UTC (DEC-189). `tests/test_frozen_today_guard.py` fails a test that mixes the two without it. Otherwise, write dates relative to the clock.
- **Formatting and lint:** `uv run ruff format src tests` and `uv run ruff check src tests`.
- **Schema:** after changing `src/cosmos_semantic/spec.py`, regenerate `schema/cosmos-semantic.v1.schema.json` with `uv run cosmos schema -o schema/cosmos-semantic.v1.schema.json`.
- **English** in code, comments, messages, tests and docs. Portuguese stays only where it is data (sample values, `pt` glossary labels).
- **Decisions:** a change to architecture or scope gets an ADR in `docs/decisions/`.

## Reporting security issues

Do not open a public issue for vulnerabilities; see [SECURITY.md](SECURITY.md).
