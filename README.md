<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/WiliamRosa/cosmos-semantic-platform/main/marketing/brand/cosmos-semantic-horizontal-dark.svg">
    <img src="https://raw.githubusercontent.com/WiliamRosa/cosmos-semantic-platform/main/marketing/brand/cosmos-semantic-horizontal-light.svg" alt="Cosmos Semantic" height="64">
  </picture>
</h1>

[![PyPI](https://img.shields.io/pypi/v/cosmos-semantic)](https://pypi.org/project/cosmos-semantic/)
[![Python](https://img.shields.io/pypi/pyversions/cosmos-semantic)](https://pypi.org/project/cosmos-semantic/)
[![CI](https://github.com/WiliamRosa/cosmos-semantic-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/WiliamRosa/cosmos-semantic-platform/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-BSL%201.1-blue)](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/LICENSE)
[![Good first issues](https://img.shields.io/github/issues/WiliamRosa/cosmos-semantic-platform/good%20first%20issue)](https://github.com/WiliamRosa/cosmos-semantic-platform/labels/good%20first%20issue)

**A source-available semantic layer with an ontology at its core, so AI agents and apps get the same number on every database, with the proof in every answer.**

<!-- mcp-name: io.github.WiliamRosa/cosmos-semantic -->

**[Live demo of the console](https://wiliamrosa.github.io/cosmos-semantic-platform/)** · [Quickstart](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/quickstart.md) · [Website](https://cosmosdata.ai) · [Docs](https://github.com/WiliamRosa/cosmos-semantic-platform/tree/main/docs) · [Article](https://dev.to/wiliamrosa/cosmos-semantic-an-open-source-semantic-layer-that-makes-ai-agents-get-the-number-right-and-prove-1c06) ([em português](https://wiliamrosa.github.io/articles/cosmos-semantic-camada-semantica-numeros-verificaveis/))

[![The read-only console: metric health, a business process as a graph colored by health, and a metric that diverges from a legacy report](https://raw.githubusercontent.com/WiliamRosa/cosmos-semantic-platform/main/docs/assets/console-tour.gif)](https://wiliamrosa.github.io/cosmos-semantic-platform/)

AI agents that write SQL over raw tables return numbers that look right and that nobody can explain: "revenue" has three definitions, "active customer" means 60 days to one team and 90 to another. Cosmos Semantic defines metrics, business rules and concepts once, serves them to agents over MCP instead of letting them guess SQL, and attaches evidence to every answer.

| | |
| --- | --- |
| **Multi-database** | One model, the same number on Databricks, Snowflake, BigQuery, Oracle, SQL Server, Postgres, MySQL, MariaDB and DuckDB, checked by the test suite on every change; Trino (Starburst) in preview |
| **Ontology** | A bilingual business glossary (SKOS), versioned business rules with owners and tests, and a knowledge graph of teams, systems and processes |
| **Built for AI agents** | A native MCP server: agents find the concept, ask for a governed metric and get deterministic SQL; personal data never reaches them |
| **Verifiable numbers** | Every answer carries the expanded formula, rules, row filters, reference date and hashes; `cosmos replay` tells whether a number changed and why |
| **Reconciliation** | Compares a governed metric with the legacy SQL a team already uses and names the likely cause of each divergence |
| **Open, no lock-in** | Source-available (BSL 1.1), its own engine, and import from dbt, Power BI, Cube and [Apache Ossie](https://github.com/open-semantic-interchange/OSI) |

The YAML format uses the [dbt Semantic Layer](https://docs.getdbt.com/docs/use-dbt-semantic-layer/dbt-sl) vocabulary and ships a JSON Schema; [Cube](https://github.com/cube-js/cube) and dbt are import sources and export targets, not dependencies. The code is source-available under the Business Source License 1.1 ([ADR 0020](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/decisions/0020-business-source-license.md)).

**Status:** phases 0 to 3 are implemented: the engine, the ontology (glossary and business rules), the REST API, the MCP server, OIDC identity, verifiable numbers (evidence, replay, reconciliation, impact, bootstrap), business context (rule versions, usage and cost, knowledge graph, Power BI import, AI-assisted discovery, the retail pack, SKOS export) and the read-only console. See the [roadmap](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/roadmap.md).

## Quickstart

```bash
pip install "cosmos-semantic[duckdb,testdata]"
cosmos init demo && cd demo
cosmos demo-data
cosmos query revenue average_order_value --by orders.status --evidence
cosmos explain rule:active_customer
```

That is a governed metric with its evidence (formula, rules, policies, `as_of` and hashes) in about
a minute, on a local DuckDB file. To start on the TPC-H schema instead, use `cosmos init demo --demo tpch`
and `cosmos demo-data --demo tpch`; its verified questions (TPC-H Q1 and Q14) pass `cosmos check --run-questions`. The [quickstart](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/quickstart.md) continues with business
rules, row filters, personal data and connecting an AI agent over MCP. Extras: `duckdb`,
`postgres`, `sqlserver`, `mysql` (MySQL and MariaDB), `oracle`, `databricks`, `snowflake`, `bigquery`, `trino` (Trino and Starburst), `server` (REST and MCP), `ai` (`cosmos suggest`), `testdata`.

## Console

`cosmos serve` also serves a read-only [console](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/console.md) at `/console`, in English or Portuguese, for people who decide rather than build. To try it on demo data in one command, `pip install "cosmos-semantic[duckdb,testdata,server]"` and run `cosmos serve --demo ecommerce` (or `tpch`): it creates (or reuses) `./cosmos-demo` and serves it on `127.0.0.1` only, without credentials; see the [quickstart](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/quickstart.md#the-console-in-one-command) for what it refuses. The console shows:

- metric health and ownership;
- business processes as graphs colored by health;
- the catalog in business words;
- every audited answer, with a button to reproduce it;
- usage and cost per agent.

`cosmos check` records rule tests and reconciliations against legacy reports, so the console shows health over time. It also evaluates threshold alerts on metrics, such as "daily revenue below X for 3 days", and can send the ones that fire to a webhook; alerts notify and never act. With `--github`, `cosmos validate` and `cosmos check` report each problem as an annotation on its line of a pull request, and `cosmos diff` shows what a model change does to metrics, SQL and owners; see [CI](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/ci.md).

## Development

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/). From a clone of this repository:

```bash
uv sync --all-extras

# Generate synthetic e-commerce data into a local DuckDB (data/ecommerce.duckdb)
uv run cosmos demo-data -c examples/ecommerce/connections.yml   # --locale pt_BR for Brazilian data with CPF

# Validate the example model
uv run cosmos validate -m examples/ecommerce/semantic

# Revenue and average order value by status
uv run cosmos query revenue average_order_value --by orders.status \
  -m examples/ecommerce/semantic -c examples/ecommerce/connections.yml

# Same query as CSV (raw values, header + one row per result row) for spreadsheets and scripts
uv run cosmos query revenue average_order_value --by orders.status --csv \
  -m examples/ecommerce/semantic -c examples/ecommerce/connections.yml

# Metrics from different models, with the user's row filter; --show-sql prints the generated SQL
uv run cosmos query revenue paid_value customer_count --by customers.region -u region=Midwest --show-sql \
  -m examples/ecommerce/semantic -c examples/ecommerce/connections.yml

# Only the states whose revenue passes a threshold: --metric-filter applies after aggregation,
# after the row filters; --order and --limit apply to the rows kept
uv run cosmos query revenue order_count --by customers.state -u region=Northeast \
  --metric-filter "{revenue} > 1600000" --order -revenue --limit 3 \
  -m examples/ecommerce/semantic -c examples/ecommerce/connections.yml

# Business rules as a filter and as a grouping; --as-of pins "today"
uv run cosmos query customer_count --where "{rule.active_customer}" --by customers.segment \
  -u region=Northeast --as-of 2026-10-22 -m examples/ecommerce/semantic -c examples/ecommerce/connections.yml

# Evidence envelope: formulas, rules, policies, as_of and hashes; then replay the audited query
export COSMOS_AUDIT_LOG=data/audit.jsonl
uv run cosmos query average_order_value --by customers.segment --where "{rule.active_customer}"   -u region=Northeast --evidence -m examples/ecommerce/semantic -c examples/ecommerce/connections.yml
uv run cosmos replay <query_id> -m examples/ecommerce/semantic -c examples/ecommerce/connections.yml

# Why revenue changed between two months, split by status and ranked by contribution
# (the same answer as the MCP tool explain_change; --json or --csv for scripts)
uv run cosmos explain-change revenue --before 2026-10-01..2026-10-31 --after 2026-11-01..2026-11-30 \
  --by orders.status -m examples/ecommerce/semantic -c examples/ecommerce/connections.yml

# Reconcile a governed metric with legacy SQL, another model or a report's exported numbers (CSV),
# and explain the divergence
uv run cosmos reconcile revenue --by orders.status --sql legacy_revenue.sql   -m examples/ecommerce/semantic -c examples/ecommerce/connections.yml
uv run cosmos reconcile revenue --by orders.status --expected report.csv   -m examples/ecommerce/semantic -c examples/ecommerce/connections.yml
uv run cosmos reconcile --cases examples/ecommerce/divergence_zoo.yml   -m examples/ecommerce/semantic -c examples/ecommerce/connections.yml

# What a change affects, and who queried it (also: --changes-from <previous model>)
uv run cosmos impact rule:active_customer -m examples/ecommerce/semantic --audit data/audit.jsonl

# What a model change does: members before and after, requests whose SQL changes, owners affected
uv run cosmos diff --base origin/main -m examples/ecommerce/semantic --cases reference/queries.yml

# Past numbers under the rule in effect then, or under today's rule
uv run cosmos query customer_count -w "{rule.active_customer}" --as-of 2026-06-30 --rules-as-of 2026-10-23   -u region=Midwest -m examples/ecommerce/semantic -c examples/ecommerce/connections.yml

# Usage and estimated cost per metric, user, agent and data source (rates: `cost` in connections.yml)
uv run cosmos usage --audit data/audit.jsonl -m examples/ecommerce/semantic -c examples/ecommerce/connections.yml

# The business knowledge graph: owners, source systems and processes (Mermaid, DOT or JSON)
uv run cosmos graph --focus process:order_to_cash -m examples/ecommerce/semantic
uv run cosmos impact system:payment_gateway -m examples/ecommerce/semantic

# AI-assisted discovery: concepts, rules, metrics and descriptions, validated by the engine, for review
# (repeat --source to require that each suggestion runs on every database the model serves)
uv run cosmos suggest --source local -m examples/ecommerce/semantic -c examples/ecommerce/connections.yml -o suggestions.yml

# Industry pack mapped onto your tables by name (draft + report for review)
uv run cosmos pack list
uv run cosmos pack apply retail --source local --schema public -c examples/ecommerce/connections.yml -o semantic/retail.yml

# The business glossary as SKOS/RDF for data catalogs (turtle, jsonld or ntriples)
uv run cosmos export skos -m examples/ecommerce/semantic -o glossary.ttl --base https://data.example.com/glossary/

# The model as Apache Ossie (yaml or json); what is not exported yet is listed on stderr.
# Row filters, sensitivity and the glossary go too, so the example needs no --allow-policy-loss
uv run cosmos export ossie -m examples/ecommerce/semantic -o ecommerce.ossie.yaml

# The model as Cube static YAML, which `cosmos import cube` reads back with the same numbers.
# Row filters and sensitivity become a Cube access_policy (personal data is hidden from every
# Cube user; Cube's checkAuth must reject a security context without the attributes the policy
# reads; not verified against Cube's runtime, see docs/interoperability.md). A running maximum,
# a rolling window over a distinct count and the windows in months are not exported yet, so the
# example needs --allow-metric-loss
uv run cosmos export cube -m examples/ecommerce/semantic -o model/cubes/ecommerce.yml --allow-metric-loss

# The model as dbt Semantic Layer (MetricFlow) YAML, which `cosmos import dbt` reads back with the
# same numbers. Row filters, sensitivity and cumulative metrics are not exported yet, so the example needs both flags
uv run cosmos export dbt -m examples/ecommerce/semantic -o models/semantic_models.yml --allow-policy-loss --allow-metric-loss

# The model as Databricks metric view YAML, one view per model with measures. Row filters and
# sensitivity stay in Cosmos, and cumulative metrics, offsets and cross-model metrics are not
# exported yet, so the example needs both flags
uv run cosmos export databricks -m examples/ecommerce/semantic --catalog main -o metric_views.yml --allow-policy-loss --allow-metric-loss

# Draft a model from the database catalog (keys, joins, measures, LGPD suggestions), then review it
uv run cosmos bootstrap -c examples/ecommerce/connections.yml -o semantic/draft.yml

# Business rule examples (on DuckDB, without touching the data sources) and reference queries
uv run cosmos test -m examples/ecommerce/semantic
uv run cosmos reference

# Import models from other tools
uv run cosmos import cube path/to/model -o semantic/imported.yml
uv run cosmos import dbt path/to/dbt/models --schema analytics -o semantic/dbt.yml
uv run cosmos import ossie model.yaml -o semantic/ossie.yml
uv run cosmos import powerbi model.bim -o semantic/powerbi.yml   # or a TMDL folder
uv run cosmos import databricks metric_views.yml -o semantic/databricks.yml   # metric view YAML
```

### REST API and MCP

`cosmos serve` starts the REST API at `/v1` and the MCP server at `/mcp` in the same process; interactive docs are at `/docs`.

```bash
# Production: tokens from the OIDC provider (Cosmos only validates, never issues)
export COSMOS_OIDC_ISSUER=https://login.microsoftonline.com/<tenant>/v2.0
export COSMOS_OIDC_AUDIENCE=api://cosmos-semantic
# Development: API keys bound to a fixed context (a file with `keys: {<key>: {subject, user}}`)
export COSMOS_DEV_API_KEYS=dev-keys.yml

uv run cosmos serve -m examples/ecommerce/semantic -c examples/ecommerce/connections.yml
curl -X POST localhost:8080/v1/query -H "X-API-Key: <key>" -H "content-type: application/json" \
  -d '{"metrics": ["revenue"], "dimensions": ["customers.segment"]}'
```

A request (`POST /v1/query`, `POST /v1/sql`, the MCP tool `query` and `cosmos query`) takes `metrics`, `dimensions`, `filters` (conditions on dimensions, applied to the facts), `metric_filters` (conditions on metric values, such as `{revenue} > 1000`, applied after aggregation; `--metric-filter` in the CLI), `order_by`, `limit`, `as_of`, `rules_as_of` and `fill_periods` (every day, week or month between the bounds of the date filter, periods with no facts included; `--fill-periods` in the CLI). A filter is an expression string (`"{orders.status} = 'completed'"`) or an object `{"dimension": "orders.status", "op": "in", "value": ["completed", "pending"]}`, whose value the server writes as a literal of the data source's dialect, so clients never quote or escape values. See [structured filters](docs/semantic-model.md#structured-filters) [filters on metric values](docs/semantic-model.md#filters-on-metric-values) and [periods with no facts](docs/semantic-model.md#periods-with-no-facts).

With `Accept: text/csv`, `POST /v1/query` returns the same answer as CSV for Excel and Power Query (UTF-8 with a BOM, RFC 4180, formula-guarded text cells, as the console's download), with the evidence in the `X-Cosmos-Query-Id`, `X-Cosmos-Sql-Hash` and `X-Cosmos-Result-Hash` headers; see [the quickstart](docs/quickstart.md#excel-and-power-query) (DEC-113).

`GET /v1/impact/{kind:name}` (and the MCP tool `impact`) tells what a change to a member affects, grouped by owner, source systems and processes; who queried the affected members, from the audit log, is returned only to the subjects in `COSMOS_CONSOLE_ADMINS`.

`GET /v1/dimensions/{model.dimension}/values` (and the MCP tool `dimension_values`) lists the distinct values of a categorical or boolean dimension with the number of rows of its model carrying each one, most frequent first, so an agent filters by `BR` instead of guessing `Brazil`. The caller's row filters apply, personal and sensitive dimensions are refused, at most 100 values are returned (`limit` asks for fewer), and every call is audited. Ties in count are ordered by value in the engine, not by each database's collation, so every database returns the same values. A dimension with more than 10,000 distinct values is marked `truncated`, and ties at that far cut-off may differ between databases. For a time dimension (`orders.ordered_at`) the same call returns its date range instead: `min` and `max`, the first and last day with rows the caller can see (ISO dates, in the model's `timezone`), and `distinct_days`; `null`, `null` and 0 when no row is visible. An agent checks it before answering "last month" or "since launch". `POST` to the same path with `{"limit": ..., "filters": [...]}` (the MCP tool's `filters` argument) counts only the rows the filters keep, such as the states of one region.

`POST /v1/reconcile/{case}` (and the MCP tool `reconcile`) runs a reconciliation case the operator declared, so an agent can ask whether a number is still reconciled instead of only reading `last_reconciled_at` (DEC-45). Point `COSMOS_CHECK_CASES` at the same cases file `cosmos check --cases` reads, since health matches cases by id (each run records the file's sha256 as `cases_hash`); `GET /v1/reconcile` (the MCP tool without `case`) lists its cases by id and title only. The call compares the governed metric with the case's legacy SQL now and returns the `outcome` (`pass` or `fail`), the row counts and totals, the row diff (every row that does not match, at most 200, `max_rows` asks for fewer), the likely causes, the metric's updated `health` and the evidence (hashes of both SQL statements, never the legacy SQL itself). The evidence carries a `reconcile_id`, not a `query_id`: a reconciliation is not replayable; run the case again instead. It appends a partial check run to `COSMOS_RUNS_LOG`, so health updates for that case while the other cases keep the latest `cosmos check` result. It never takes SQL from the caller, runs with the caller's identity and is audited like a query (event `reconcile`). Row filters cannot be applied to hand-written SQL, so a case is refused (403) when a row filter applies to its governed side, or when its SQL reads anything other than tables of models without row filters (another table, a view, a table function, or a CTE named like a table). An unknown case is a 404 that does not repeat the id. A case runs at most once a minute (`COSMOS_RECONCILE_MIN_INTERVAL`, in seconds); a call sooner is a 429 and records no run. A case that cannot run is recorded with its error type only. The console's Checks page opens a case's latest result and kept row diff, and admins can run it again from there (`GET /v1/console/reconciliations/{case}`, DEC-65, see [the console guide](docs/console.md#open-a-reconciliation-case)).

`POST /v1/explain-change` (and the MCP tool `explain_change` and `cosmos explain-change`) answers "why did this number change?" (DEC-63): it takes a `metric`, two periods (`before` and `after`, each `{"start": "2026-10-01", "end": "2026-10-31"}`, days included) and one or more `dimensions`, and returns the change split by each dimension's values, largest contribution first, at most `limit` values (20 by default) with the rest summed into `other`. The numbers are four ordinary queries with the same filters, row filters, `as_of` and evidence: per period, one grouped by the dimensions and one ungrouped. The ungrouped one gives the period's value exactly as `query` returns it. The response's evidence carries the four `query_id`s and the check `contributions_sum_to_total`, which compares each split with the change of those totals and reports a mismatch with a caveat. Simple metrics over `sum` and `count` measures are explained, so each split adds up to the total change. Ratios of those and averages are explained from their numerator and denominator: each value's contribution is split into a rate effect (its own ratio moved) and a mix effect (its share of the denominator moved), which add up to it (DEC-84). Distinct counts and other metrics are refused with the reason. See [contribution analysis](docs/architecture.md#contribution-analysis).

`GET /v1/freshness` (and the MCP tool `data_freshness`) tells whether the data of each model that declares `freshness` was current at the latest `cosmos check` with a data source (DEC-129), the same judgment as the console's Fresh badge: per model `yes`, `no`, `warn` or `unknown` with the reason, `checked_at`, `data_through` and `age_days`, and an overall `status` that is `unknown` when no check has run. It reads the check runs log only and runs no query. The evidence of an answer that reads such a model carries the same judgment for the models it reads in `check_freshness` (DEC-178), with the same withholding under row filters that need a user attribute. See [data freshness for agents](docs/architecture.md#data-freshness-for-agents).

To connect Claude, VS Code with GitHub Copilot, Azure AI Foundry or a REST client to a running server, see [Connect agents](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/connect-agents.md); the console's Get started page shows the same settings with the server's addresses filled in.

Remote MCP clients use `/mcp` as an OAuth protected resource: requests without a valid token get HTTP 401 with a `WWW-Authenticate` header pointing to `/.well-known/oauth-protected-resource`, which names the identity provider (set `COSMOS_PUBLIC_URL` behind a proxy).

For local MCP clients (Claude Desktop, Claude Code), use the stdio transport: `cosmos mcp -m ... -c ...` with `COSMOS_API_KEY` set. The tools are `search_concepts`, `explain`, `list_members`, `query`, `show_sql`, `replay`, `impact`, `dimension_values`, `reconcile`, `explain_change`, `verified_questions` and `data_freshness`. `explain` also tells whether a metric, measure, rule or process is checked: its `health` (`healthy`, `attention`, `failing` or `unchecked`) with the reasons (rule tests, last reconciliation) and when it was last reconciled, the same as in the console. Every call runs as the user who owns the token; personal data never reaches agents.

### Data sources

Local Postgres: `docker compose -p cosmos-semantic -f deploy/docker-compose.yml up -d`, then `cosmos demo-data --target postgres` and `cosmos reference --source postgres`. To also run the tests on Postgres, set `COSMOS_PG_URI=postgresql://cosmos:cosmos@localhost:15432/cosmos`.

Local SQL Server: `docker compose -p cosmos-semantic -f deploy/docker-compose.yml --profile sqlserver up -d` and `COSMOS_MSSQL_URI='mssql+pymssql://sa:Cosmos!Passw0rd@localhost:14330/master'`. Every data source accepts a `schema_map` in `connections.yml` (for example `public: dbo`) to use the same model with different schemas.

Local MySQL, MariaDB and Oracle Database Free: `docker compose -p cosmos-semantic -f deploy/docker-compose.yml --profile mysql --profile mariadb --profile oracle up -d`, then `COSMOS_MYSQL_URI=mysql+pymysql://root:cosmos@127.0.0.1:13306/`, `COSMOS_MARIADB_URI=mysql+pymysql://root:cosmos@127.0.0.1:13307/`, `COSMOS_ORACLE_DSN=127.0.0.1:11521/FREEPDB1` and `COSMOS_ORACLE_PASSWORD=cosmos`. Once the Oracle container is healthy, run [deploy/oracle-setup.sql](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/deploy/oracle-setup.sql) as `SYSTEM` (the command is in the file). In Oracle a schema is a user, so an Oracle source maps the model's `public` to its owner (`schema_map: { public: cosmos }`).

Databricks: set `DATABRICKS_HTTP_PATH` (SQL warehouse) and `DATABRICKS_TOKEN` with `DATABRICKS_SERVER_HOSTNAME`, or `DATABRICKS_CONFIG_PROFILE` with a Databricks CLI profile (`databricks auth login --profile <name>`). The tests load the example data into the catalog in `DATABRICKS_CATALOG` (default `cosmos_demo`, which must exist). On Git Bash for Windows, also set `MSYS_NO_PATHCONV=1`, or the shell rewrites `/sql/1.0/...` into a Windows path and the warehouse answers 404.

Snowflake: set `SNOWFLAKE_ACCOUNT` (`<org>-<account>`), `SNOWFLAKE_USER` and `SNOWFLAKE_PRIVATE_KEY_FILE` (key-pair login), or `SNOWFLAKE_CONNECTION_NAME` with a connection from `~/.snowflake/connections.toml`; plus `SNOWFLAKE_ROLE` and `SNOWFLAKE_WAREHOUSE`. The tests load the example data into `SNOWFLAKE_DATABASE` (default `COSMOS_DEMO`). [deploy/snowflake-setup.sql](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/deploy/snowflake-setup.sql) creates the warehouse, database, role and service user they need.

BigQuery: `type: bigquery` with the `bigquery` extra and `options.project`. It logs in with Application Default Credentials (`gcloud auth application-default login`) or a service account key in `options.credentials_file`, and `options.maximum_bytes_billed` stops a query that would scan more (`cosmos check` warns about a source without it). Prefer Application Default Credentials or workload identity to a downloaded key. `options.api_endpoint` is only for the local emulator, which takes no credentials, so a source that sets it with `credentials_file` is refused. The model's schemas are datasets (`schema_map: {public: cosmos_demo}`). The tests read `COSMOS_BIGQUERY_PROJECT` and `COSMOS_BIGQUERY_DATASET` (default `cosmos_demo`); [deploy/bigquery-setup.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/deploy/bigquery-setup.md) sets up a free sandbox project.

Trino and Starburst (preview): `type: trino` with the `trino` extra and a `uri` such as `trino://user@host:443/catalog?http_scheme=https`; the password goes in `options.password` from an environment variable (`${COSMOS_TRINO_PASSWORD}`), or a JWT in `options.access_token`. The model's schemas are schemas of the catalog (`schema_map: { public: sales }`), and a query stops after the source's `timeout_seconds`. Locally, `docker compose -p cosmos-semantic -f deploy/docker-compose.yml --profile trino up -d` starts Trino on `localhost:18080` with an in-memory catalog; set `COSMOS_TRINO_URI=trino://cosmos@localhost:18080/memory` to run the tests on it. Trino does not compare a timestamp with text: a date in a filter on a time dimension with a grain (`{orders.ordered_at__day} <= '2026-10-31'`) is written as a typed literal for you, while a filter on the time column itself needs `DATE '2026-10-01'`.

CSV and Parquet files, with no database: a `duckdb` source with `files:` (`files: {public.orders: data/orders.parquet, public.customers: data/customers.csv}`) creates a view per file, named as the table the model reads. Paths are local, relative to the connections file's folder and must stay inside it; URLs and globs are refused, and the connection reads only the listed files. CSV decimals are read as `DOUBLE` and ambiguous dates day-first, so use Parquet for exact amounts; a view re-reads its file on every query ([quickstart](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/quickstart.md#query-your-own-csv-or-parquet-files)).

Every data source takes `max_rows` (default 10,000) and `timeout_seconds` (default 30) in `connections.yml`; a query that runs longer is stopped and refused. Each database enforces the timeout its own way: Postgres with `statement_timeout`, MySQL with `max_execution_time`, MariaDB with `max_statement_time`, Oracle with the connection's call timeout, Snowflake with `STATEMENT_TIMEOUT_IN_SECONDS`, BigQuery with the job timeout, Trino with `query_max_run_time`, SQL Server with the driver's query timeout (pymssql, or pyodbc), and DuckDB by interrupting the connection when the time is up. Databricks does not enforce it yet. Two of these assume one query at a time: the DuckDB interrupt stops whatever the connection is running, so it expects one query at a time per DuckDB connection; and pymssql keeps the query timeout in FreeTDS for the whole process, so it expects one SQL Server query at a time per process (or the same `timeout_seconds` on every SQL Server source). pyodbc keeps the timeout per connection.

Editors validate and autocomplete model files through the JSON Schema in [schema/](https://github.com/WiliamRosa/cosmos-semantic-platform/tree/main/schema/), referenced on the first line of each file (`# yaml-language-server: $schema=...`). After changing `spec.py`, regenerate it with `uv run cosmos schema -o schema/cosmos-semantic.v1.schema.json`.

## Principles

1. **The engine is ours.** The semantic model, metric planner and SQL generation are the core of the product.
2. **Compatible, not dependent.** Cube, dbt and Ossie are import and export formats.
3. **Query the source directly.** No intermediate infrastructure in the MVP; caching comes later.
4. **Same number everywhere.** The same request returns the same result on every supported database.
5. **One differentiator per phase.** Scope only grows after it is validated.
6. **Source-available.** All the code is public under the Business Source License 1.1: free to read, change, evaluate and use for non-commercial purposes; commercial production use needs a license.

## Documentation

| Document | Contents |
| --- | --- |
| [Quickstart](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/quickstart.md) | From `pip install` to a governed metric, business rules, policies and an AI agent over MCP |
| [Console](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/console.md) | The read-only web console: views, `cosmos check`, access and development |
| [CI](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/ci.md) | Checking a model in its repository's CI: `cosmos validate --json`, `--github` annotations, `cosmos diff` and a workflow to copy |
| [Product vision](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/product-vision.md) | Problem, audience, positioning, free and paid editions |
| [Architecture](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/architecture.md) | Components, query planner, cross-database guarantees, security, deployment |
| [Semantic model](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/semantic-model.md) | The authoring format, the generated SQL and the exports |
| [Interoperability](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/interoperability.md) | Mapping to Apache Ossie, dbt and Cube (import and export), Power BI import, and Databricks metric views (export, and import of plain measures) |
| [Roadmap](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/roadmap.md) | Phases, MVP scope and exit criteria |
| [Changelog](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md) | What changed in each release |
| [Architecture decisions](https://github.com/WiliamRosa/cosmos-semantic-platform/tree/main/docs/decisions/) | Decision records (ADRs); 0004 supersedes 0001, 0005 sets the name and license, 0006 puts the ontology in the MVP, 0007 sets connectors, data sources, identity and import, 0008 makes verifiable numbers the phase 2 differentiator, 0009 makes business context the phase 3 differentiator and pauses connected BI and the managed product, 0010 adds Snowflake as a data source, 0011 adds MySQL, MariaDB and Oracle, 0012 adds the read-only console, 0013 sets up the supervised agent team, 0014 adds the social media agent, 0016 adds BigQuery, 0017 lets agent pull requests merge automatically, 0018 plans guided onboarding in the console |

## Repository layout

```text
src/cosmos_semantic/
  spec.py            v1 authoring format (Pydantic); source of the JSON Schema
  loader.py          reading YAML files
  compiler.py        validation and semantic graph, with joins inferred from entities
  expressions.py     {member} and $user references, and protection of caller filters
  planner.py         query plan and per-dialect SQL (SQLGlot)
  connectors.py      DuckDB, Postgres (ADBC), Databricks, Snowflake, BigQuery, Trino, Oracle, SQL Server and MySQL/MariaDB, always Arrow
  dialects.py        per-dialect rewrites SQLGlot does not cover (MySQL, Oracle, BigQuery, Trino)
  engine.py          model + connections -> executed queries
  ontology.py        business rules (virtual dimensions and tests) and SKOS glossary
  catalog.py         members, concept search and explanations
  auth.py            OIDC token validation and development keys
  evidence.py        evidence envelope: formulas, rules, policies, hashes
  reconcile.py       reconciliation with legacy SQL, another model or a report's CSV, and divergence probes
  impact.py          impact analysis over the model graph and the audit log
  bootstrap.py       draft model from the database catalog
  service.py         querying with evidence, auditing and replay, shared by REST, MCP and CLI
  api.py             REST API (FastAPI) and the console at /console
  csv_export.py      answers as CSV (BOM, RFC 4180, formula guard) for `Accept: text/csv`
  console.py         read-only console views: health, process graphs, catalog, answers
  checks.py          `cosmos check` runs (rule tests, reconciliations) and their log
  alerts.py          threshold alerts on metrics in `cosmos check`, and their webhook
  mcp_server.py      MCP server
  interchange/       dbt, Ossie and Cube import; Ossie and SKOS export
  demo_data.py       synthetic data (en_US default, pt_BR optional)
  reference.py       running the reference queries
  cli.py             the `cosmos` command
schema/              JSON Schema of the format
examples/ecommerce/  example model, connections, the divergence zoo and reconciliation cases
reference/           reference queries (basic and advanced)
tests/fixtures/      example models in dbt, Ossie and Cube
console/             the console's web app (Next.js, React, Tailwind CSS)
deploy/              local docker compose
docs/                documentation and ADRs
```

## License and contributing

Cosmos Semantic is **source-available** under the [Business Source License 1.1](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/LICENSE), not open source ([ADR 0020](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/decisions/0020-business-source-license.md)). You can read, modify and use it for evaluation and other non-production purposes, and in production for non-commercial purposes (personal, academic, non-profit). Production use by a company requires a commercial license: subscribe to the Cosmos Semantic offer on the Azure Marketplace, or open an issue. Each version converts to Apache 2.0 four years after its release; versions 0.1.0 to 0.6.0 remain under Apache 2.0. Contributions are welcome under the Developer Certificate of Origin; see [CONTRIBUTING.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CONTRIBUTING.md). Report vulnerabilities privately as described in [SECURITY.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/SECURITY.md).
