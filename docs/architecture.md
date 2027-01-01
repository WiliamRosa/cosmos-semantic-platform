# Architecture

The semantic engine is our own: it reads the model, plans each metric query, generates SQL in the data source's dialect and runs it there. Cube, dbt and Ossie are import and export formats. See [ADR 0004](decisions/0004-own-semantic-engine.md) and [ADR 0007](decisions/0007-connectors-sources-identity-and-import.md).

## Overview

```mermaid
flowchart LR
    subgraph Authoring
        A[Authoring format<br/>semantic/*.yml] --> V[Compiler and validator]
        OI[Ossie, dbt YAML,<br/>static Cube YAML] -->|import| V
    end

    V --> G[Semantic graph<br/>models, entities, joins, metrics]

    subgraph Engine["Semantic engine (our own)"]
        G --> P[Query planner]
        POL[Policies<br/>row filters, LGPD] --> P
        P --> SQL[SQL generator<br/>per dialect, via SQLGlot]
    end

    SQL --> CON[Connectors<br/>ADBC or SQLAlchemy, Arrow results] --> SRC[(MVP data sources<br/>Postgres, Databricks, SQL Server)]
    IDP[OIDC provider<br/>Entra ID] -.token.-> API
    IDP -.token.-> MCP

    API[REST API] --> P
    MCP[MCP server] --> P
    AG[AI agents] --> MCP
    APP[Applications] --> API

    G --> EXP[Exporters]
    EXP --> O2[Ossie]
    EXP --> CU[Cube YAML]
    EXP --> DBT[dbt YAML]
```

## Components

| Component | Responsibility | Technology |
| --- | --- | --- |
| Authoring format | Where users model entities, dimensions, measures and metrics | YAML in git, versioned (`version: 1`), with the dbt vocabulary; see [semantic model](semantic-model.md) |
| Compiler and validator | Reads and validates the model, infers joins from entities and builds the semantic graph | Python, Pydantic; the format's JSON Schema is generated from the Pydantic models |
| Ontology | SKOS glossary (concepts, synonyms, hierarchy) and business rules bound to models | Part of the semantic graph; see [ADR 0006](decisions/0006-ontology-in-the-mvp.md) |
| Rule tests | Run each business rule's examples in CI, without touching the data source | SQLGlot translating to DuckDB |
| Query planner | Turns a request (metrics, dimensions, filters, time grain) into a logical plan | Python; MetricFlow as a design reference |
| SQL generator | Turns the plan into SQL in each source's dialect | [SQLGlot](https://github.com/tobymao/sqlglot) (MIT) |
| Connectors | Run read-only SQL and always return Arrow results | Our own `Connector` interface; ADBC by default, SQLAlchemy as the fallback for sources without a mature ADBC driver |
| Policies | Row filters from the user context and LGPD rules for sensitive columns | Part of the semantic model |
| REST API | Queries from applications | FastAPI |
| MCP server | Metadata and queries for AI agents | Official MCP SDK, HTTP transport |
| Interchange | Import dbt (latest and legacy), Ossie and Cube (static YAML); export Ossie, Cube and dbt | Python; see [interoperability](interoperability.md) |

## Query planner

The planner is the most delicate part of the product, because it is where a number can come out wrong.

**Input:** a request such as "revenue and average order value by customer region, by month, in 2026".

**Steps:**

1. **Resolve names:** each metric, dimension and filter in the request becomes a member of the semantic graph. Business terms go through the glossary: a synonym leads to the concept, and the concept leads to the member or business rule that defines it.
2. **Find the join path:** starting from the model that owns each measure, follow entities to the models of the requested dimensions, across several hops if needed. An ambiguous path is an error, never a silent choice.
3. **Avoid row multiplication (fan-out):** when measures from different models appear together, each one is aggregated at its own grain, in a subquery, before the results are joined on the shared dimensions. This is the same strategy as MetricFlow.
4. **Apply policies:** row filters from the user context enter the plan; columns marked as sensitive can only appear aggregated.
5. **Filter on metric values:** `metric_filters` (such as `{revenue} > 1000`), parsed strictly into comparisons of requested metrics with numbers, keep the rows of the aggregated result that meet them, in an outer `WHERE`; ordering and the limit come after ([filters on metric values](semantic-model.md#filters-on-metric-values)). With `fill_periods`, the aggregates are joined to a series of every period between the bounds of the date filter instead, so periods with no facts are rows too ([periods with no facts](semantic-model.md#periods-with-no-facts)).
6. **Generate SQL:** SQLGlot turns the plan into the source's dialect, including date truncation per grain.
7. **Run and cap:** the connector runs the query with configurable row and time limits.

## Engine behaviors the model must take into account

- **A row filter applies where its model participates.** The `customers` filter only applies when `customers` is part of the query. To restrict orders by the customer's region even without grouping by customer, declare the filter on `orders` referencing `{customers.region}`; the engine adds the needed join. Until then, a user restricted to the Midwest who asks for revenue alone gets every region's revenue: the evidence of that answer lists the filter in `policies.row_filters_not_applied` with a `row_filter_not_applied:` caveat, and `cosmos validate` warns about every model with measures that joins a model with row filters while no row filter of its own reaches it (DEC-83). The warning names the filter to declare, such as `filter: "{customers.region} = $user.region"` on `orders`. The same holds per fact in one answer: in `smb_revenue` (filtered on `customers.segment`, so `orders` joins `customers`) with `paid_value`, the `customers` filter restricts the SMB revenue and not the paid value, and the evidence lists it in `policies.row_filters_partially_applied` with a `row_filter_partially_applied:` caveat naming `paid_value` (DEC-100).
- **Dimensions on the "many" side are attributed, never multiplied.** Each measure starts at its model and reaches "one"-side dimensions through many-to-one joins. A dimension on the "many" side (for example, product category for order revenue) goes through a **bridge**: distinct pairs of the measure's key and that dimension, built from a model that reaches both (here `order_items`). Each order counts once in every category it contains, so totals across categories can exceed the overall total; the evidence envelope says so. A filter on the "many" side (`{products.category} = 'Home'`) means "orders containing a Home item". When no model links the two sides, or several do, the request is refused with an explanation. For per-item amounts, use the measure of the detailed model (`item_revenue` on `order_items`). On Oracle the aggregate that reads a bridge groups by the bridge's time column truncated again (the same value), since Oracle 23ai otherwise rejected a rolling window by a bridged time dimension with ORA-00979 (DEC-67, DEC-78).
- **Joining through a dimension spine.** Measures from different models are aggregated in separate CTEs and joined through the union of their dimension combinations, with null-safe equality. Derived metrics follow SQL semantics: if one of the measures has no value for a combination, the result is null.
- **Business rules inherit the LGPD classification** of the columns they use; a rule over sensitive data is also denied to agents.
- **One query at a time per process** in the API and MCP; for more throughput, run more replicas in Container Apps.
- **Same model, different schemas:** `schema_map` on the connection renames table schemas per source (for example `public: dbo` on SQL Server).

## Same number on every data source

The advanced reference suite and a randomized cross-database test (80 random requests compared across DuckDB, Postgres and SQL Server) pin down these guarantees:

| Guarantee | Why it is needed |
| --- | --- |
| Division in derived metrics is real and safe against zero | Postgres and SQL Server do integer division between integers and fail on zero |
| `AVG` is a real average | SQL Server truncates the average of an integer column; Postgres returns `NUMERIC` |
| Weeks start on Monday (ISO) | SQL Server weeks depend on `DATEFIRST` |
| Nulls sort last, ascending or descending | Each database has a different default |
| Booleans work as values and as conditions | SQL Server has no boolean values: predicates become `CASE` when selected |
| `CURRENT_DATE` is the business date | Each server has its own clock and time zone; the engine writes the reference date (model `timezone`, or the request's `as_of`) into the SQL, which also makes queries reproducible |
| Postgres `NUMERIC` arrives as an exact decimal | The ADBC driver returns it as text |
| SQL Server identifiers are bracketed and grouping uses expressions | `public` is a reserved word and `GROUP BY 1` is not accepted |

## Performance baseline

`examples/tpch` models the TPC-H schema (line items, orders, customers, nations, regions and parts) with measures such as revenue (`l_extendedprice * (1 - l_discount)`), a ratio across two grains and the promotional revenue share of TPC-H Q14. Its `queries.yml` holds eight requests with hand-written SQL in the format of `reference/`, so the model is a second reference case: `tests/test_tpch.py` checks them in the default run on DuckDB at scale factor 0.01. The requests borrow the shapes of TPC-H queries (joins, grains, filters); only one of them is exactly a TPC-H query (Q14). One of them, T08, is a rolling window (`revenue_rolling_7_days` by market segment and order day over two years), so the baseline measures the range self-join the planner writes for `window: N days`; its scale-factor-1 time is pending the next baseline run. The values change with the scale factor; the engine must equal the hand-written SQL at every one.

The baseline times the same requests on DuckDB's TPC-H data at scale factor 1: for each one, the time to compile the request, to run the engine's SQL and to run the hand-written SQL (the best of three runs), and it fails if the two results differ. It is opt-in, behind the `perf` marker, and prints a table at the end:

```bash
uv run pytest -m perf tests/perf            # scale factor 1
COSMOS_TPCH_SF=0.1 uv run pytest -m perf tests/perf
```

The default run excludes it through `addopts = ["-m", "not perf"]` in `pyproject.toml`. A `-m` given on the command line replaces that filter instead of adding to it, so combine them explicitly when selecting other markers, for example `uv run pytest -m "not perf and not snowflake"`.

The data comes from `CALL dbgen(sf=...)` in DuckDB's `tpch` extension, which DuckDB downloads once; without network access the TPC-H tests are skipped. Set `COSMOS_REQUIRE_TPCH=1` to make them fail instead, in a run that must not lose them silently. The reference cases also run on Postgres, SQL Server, MySQL, MariaDB and Oracle when their variables are set (as in CI): the same scale-factor-0.01 data is copied from DuckDB into each one (the six tables of the model without their comment columns, about 79,000 rows, with DECIMAL(15,2) and DATE kept), and each case must equal the hand-written SQL there and the engine's result on DuckDB. The copy lives apart from the e-commerce demo, whose `orders` would collide: in the schema `tpch` on Postgres (put first on the search path) and Oracle (the session's current schema; `deploy/oracle-setup.sql` creates the user), and in a database `tpch` on SQL Server, MySQL and MariaDB. T-SQL spells three cases its own way (`sql_by_dialect`: `DATETRUNC`, `DATEADD`, no `GROUP BY` position). Databricks, Snowflake, BigQuery and Trino do not run them yet; the timed baseline stays on DuckDB.

## REST API

`cosmos serve` answers at `/v1` (interactive docs at `/docs`); every route takes a bearer token or, in development, an `X-API-Key`. Answers are JSON, and errors are JSON with the status of their kind: 400 for a bad request, 401 and 403 for identity and policy, 404, 429, 502 for the data source.

**CSV answers (DEC-113).** `POST /v1/query` with `Accept: text/csv` returns the answer as CSV, for Excel, Power Query and other tools that read a table over HTTP. JSON stays the default: no `Accept`, `*/*`, `text/*` or `application/json` answer in JSON, and so does an `Accept` that names `application/json` with a higher quality than `text/csv`. The CSV is written from the same `service.query` call as the JSON answer, so the row filters, the personal-data rules and the audit record are the same; only the format changes. The rules are those of the console's **Download CSV** (DEC-94), kept in `src/cosmos_semantic/csv_export.py` on the server and `console/lib/download.ts` in the browser:

- UTF-8 with a byte order mark; a header row of member names (`orders.status`, `revenue`); one line per row, CRLF-terminated;
- RFC 4180: a field holding a comma, a quote, CR or LF is quoted, its quotes doubled;
- the formula guard: a text cell, the header included, that starts with `=`, `+`, `-`, `@`, a tab, a carriage return or a line feed gets a leading `'`, unless it is a plain number such as `-12.5`;
- numbers as JavaScript writes them (`1234`, not `1234.0`), `true`/`false`, null as an empty field, lists and objects as compact JSON.

`tests/test_csv_export.py` runs both implementations on the same rows (when Node 22.6 or later is installed) and fails if they differ; the only deliberate difference is that the server writes an integer exactly, where the browser holds it as a double.

A CSV body cannot carry the evidence envelope, so its key fields move to response headers: `X-Cosmos-Query-Id` (the audited query, for `cosmos replay` and the console's answers), `X-Cosmos-Sql-Hash` and `X-Cosmos-Result-Hash` (the same hashes as `evidence.sql.hash` and `evidence.result.hash` of the JSON answer), and `X-Cosmos-Truncated: true` when the row limit cut the answer (absent otherwise). With `COSMOS_CORS_ORIGINS` set, these headers are exposed to browser clients. Errors stay JSON, whatever the `Accept`. The full envelope, and a signature, are only in the JSON answer: ask for JSON when the answer must be verified with `cosmos verify`.

**Same value, different text.** The CSV and the JSON answer can write the same value differently. A whole-number float, such as a `DECIMAL` total (the answer holds decimals as floats), is `1234.0` in the JSON and `1234` in the CSV, which writes numbers as JavaScript does. The values are equal, and so are the hashes: `X-Cosmos-Result-Hash` is the `evidence.result.hash` of the JSON answer, computed on the server from the values, not from the text of either format. Compare the two answers as numbers, not as text.

## Evidence envelope

Every answer (REST, MCP and `cosmos query --evidence`) carries an `evidence` envelope ([ADR 0008](decisions/0008-verifiable-numbers-as-phase-2-differentiator.md)):

| Field | Contents |
| --- | --- |
| `query_id` | Identifier of the audited query |
| `model_hash`, `engine_version` | Exact version of the semantic model and of the engine |
| `as_of`, `timezone` | The business date used for `CURRENT_DATE` |
| `data_source`, `principal` | Where the query ran, and who asked through which channel, with the user context |
| `metrics` | Each metric expanded down to aggregations over model columns, its measures and glossary concepts; for cumulative and offset metrics, a `time` block (below) |
| `rules` | Business rules used (as filter or value), with owner, effective date, logic and test status |
| `metric_filters` | Conditions on metric values the request applied after aggregation (`{revenue} > 1000`), each with its metric, operator and value |
| `filled_periods` | With `fill_periods` only: the time dimension, the grain and the filters whose bounds chose the periods returned |
| `policies` | Row filters applied, the user context values they used and the CTEs they applied to; `row_filters_not_applied` (DEC-83): the row filters the caller's claims activate that the query does not touch, because their model takes no part in it, each as `model`, `name` and `user_fields` (the caller's own values), with a caveat. A filter is activated when it reads at least one `$user` field and the caller has a value for each, so the list never names a filter on a claim the caller does not carry, a filter without `$user` fields, or a filter's text. Empty when every such filter applied. `row_filters_partially_applied` (DEC-100): the row filters the query applies to the facts of some requested metrics and not to others, decided per aggregation CTE (an earlier period, a look-back, a period start or the facts of a distinct window is a CTE of its own, with its own joins) from the trace's `applied_in` and the CTEs each metric reads in the compiled SQL, each as `model`, `name`, `user_fields` (as in `row_filters`), `metrics_not_restricted` (the requested metrics that read at least one aggregation CTE built without the filter, so a derived metric over `orders` and `payments` is listed when the filter reaches only `orders`) and `models_not_restricted` (the models of those CTEs), with a caveat. A filter applied only in a bridge does not count, as the bridge is left-joined to the facts; a metric whose CTEs cannot be identified is listed. With `metric_filters` in the request, the outer query reads the metrics from `cosmos_result` by name, so each metric's own CTEs cannot be identified and every aggregation CTE of its models counts: the list over-reports, and names a metric the filter does restrict when another CTE of its model is built without the filter (`smb_revenue` next to `revenue_prev_month`). A filter that reaches no fact is in `row_filters_not_applied` instead. Empty when each applied filter reaches every fact; SQL and `sql_hash` do not change |
| `lineage` | Models and joins involved |
| `sql`, `result` | Generated SQL and its hash; row count and an order-independent result hash |
| `caveats` | What the evidence does not prove, such as untested rules or the reproducibility limit |
| `freshness`, `warnings` | Only when a model the answer reads declares `freshness` (DEC-64): per such model, `data_through` and whether it is `stale`; a `stale_data` warning per stale model (below) |
| `check_freshness` | Only when a model the answer reads declares `freshness` (DEC-178): the latest `cosmos check`'s judgment of those models, the answer of [`data_freshness`](#data-freshness-for-agents) restricted to them (`status`, `reason`, `today`, `checked_at`, `models`, `undeclared`), with the same withholding when a model's row filters need a user attribute; `status: unknown` with `reason: freshness_not_checked` when no check has run (below) |
| `signature` | Only when the server has a signing key (DEC-101): an Ed25519 signature of the rest of the envelope, checked offline with `cosmos verify` ([below](#signed-evidence)) |

**Data freshness (DEC-64).** A time dimension with `freshness: {max_age: 1 day}` makes every answer that reads its model run one more query: the latest local day with rows of that model (the `dimension_values` time range of the dimension, so in the model's time zone), under the model's own row filters for the caller (and those of models its own filters need). Row filters that reach the model only through joins from other models do not apply: a caller restricted by a `customers` row filter sees the latest order day across all customers, which `dimension_values` on `orders.ordered_at` already shows them. When the answer applies such a filter (revenue grouped by `customers.region`), the model's entry lists it in `row_filters_not_applied` (same shape as in `policies`) and a caveat says its `data_through` is checked under its own row filters only (DEC-91). It runs at the answer's `as_of` and `rules_as_of` (its "today" and its rule versions) and reads no day after `as_of`, so an answer at a past `as_of` is judged on the data it could read then. The request's `filters` do not apply to it: a question about a past period is not stale because it filters out recent days. Each `freshness` entry has `model`, `time_dimension`, `max_age`, `data_through` (ISO date), `age_days` (days from `data_through` to `as_of`), `stale` (`age_days` above `max_age`) and the `sql` that ran with its hash. When no row of the model passes those filters, `data_through`, `age_days` and `stale` are null. A stale model adds `{"code": "stale_data", "model", "data_through", "age_days", "max_age"}` to `warnings` and a `stale_data:` caveat; the numbers are returned as usual. When the freshness query fails, or its latest day cannot be read as a date, the answer is still returned, with the error in the entry and a caveat. Without `freshness` nothing changes: no extra query, the same SQL, `sql_hash`, envelope and model hash. `explain_change` lists the warnings of its four queries once.

The `time` block of a metric (DEC-37) states its time semantics as fields, next to the `formula` text; it is null for simple, ratio and derived metrics without an offset, and for measures:

| Field | Contents |
| --- | --- |
| `kind` | `grain_to_date` (a running total or extreme within each period), `window` (a rolling window) or `offset` (inputs read at an earlier period) |
| `period` | For `grain_to_date`: `day`, `week`, `month`, `quarter` or `year`; null for a running total over all time |
| `window`, `days`, `months` | For `window`: the window as written (`7 days`) and its number of days; for a window in months (DEC-59, `3 months`), `days` is null and `months` (present only then) is its number of months |
| `from_facts` | For `window`, present (`true`) only when the window is recomputed from the facts of each window instead of combined from daily values: a window over a `count_distinct` measure (DEC-49) or an `avg` measure (DEC-60) |
| `shifts` | For `offset`: each input read at an earlier period, with the metric that reads it and the `offset` (`1 month`, `7 days`), through nested metrics too |
| `time_dimension`, `query_grain` | The request's time dimension, spelled as in the request (`orders.ordered_at__month`), and its grain; `query_grain` is null when the time dimension is requested without a grain |
| `filters_applied` | When the filters on the rows (the request's `filters`, the row filters and a metric's own `filter`) restrict them. `before` the running total: a filter on the time dimension therefore also leaves out the earlier periods a running total over all time would read. `time_after` for a rolling window (DEC-34): the request's filters on its time dimension choose the output days, and each day's window still reads the N − 1 days before them, while the other filters restrict the facts first; for a `grain_to_date` metric (DEC-48): those filters choose the output rows, and each row still reads its period from the start; and for an offset (DEC-54): those filters choose the output rows, and each input read at an earlier period still reads the whole earlier period. Each is `before` when the request has a filter on its time dimension whose shape cannot be split ([semantic model](semantic-model.md#rolling-windows), [period to date](semantic-model.md#period-to-date), [offsets](semantic-model.md#period-over-period)). It does not cover `metric_filters` |
| `metric_filters_applied` | Present only when the request has `metric_filters`: `after` (DEC-58). They remove output rows once the running total, window or shift is computed, so a row they remove still counts in the window or as the earlier period of the rows returned |

The block adds fields only: the generated SQL, the numbers and the hashes are unchanged.

With `COSMOS_AUDIT_LOG` pointing to a `.jsonl` file, every query is recorded with its hashes, and `cosmos replay <query_id>` (or `POST /v1/replay/{query_id}` and the MCP tool `replay`, only for the user who ran it) re-runs it with the same request, user context and `as_of`. The verdict is `identical`, `data_changed` (same model and SQL, different result), `model_changed` or `engine_changed`. Replaying only returns the same number if the source data has not changed; the envelope says so instead of promising more.

The result hash is the same on DuckDB, Postgres and SQL Server for the same request, which the tests check.

### Signed evidence

With `COSMOS_EVIDENCE_SIGNING_KEY` set to an unencrypted Ed25519 private key in PEM (`openssl genpkey -algorithm ed25519 -out key.pem`; the whole file, or its lines joined with `\n` escapes), every `query` answer (REST, MCP, the console and `cosmos query`) carries `evidence.signature` (DEC-101), so an exported answer can be checked offline by anyone holding the public key:

| Field | Contents |
| --- | --- |
| `alg` | `Ed25519` |
| `key_id` | `COSMOS_EVIDENCE_KEY_ID` when set; otherwise derived from the public key: `ed25519:` and the first 16 hex digits of the SHA-256 of the raw 32-byte public key |
| `value` | The signature, base64 (standard alphabet, padded) |

The signature covers the canonical JSON of the envelope without its top-level `signature`: keys sorted, no whitespace (`,` and `:` separators), non-ASCII characters as UTF-8 rather than escaped, and floats that are whole numbers below 2^53 written as integers (`1.0` as `1`, as JavaScript writes them, so a file the console saved verifies too). The envelope includes `result.hash`, so the signature also binds the rows. Answers of `explain_change` carry the signed envelopes of their four queries under `queries`; the `explain_change` envelope itself, and those of `dimension_values` and `reconcile`, are not signed yet.

The key is read from the environment only. It is never logged, returned or quoted in an error: an unreadable key, an encrypted one or one of another algorithm stops `cosmos serve` (and `cosmos mcp`, `cosmos query`) at startup with a message naming the variable, not its value. Signing needs the `cryptography` package, which the `server` extra installs. Without the variable nothing changes: no signature, and the same envelope byte for byte.

`cosmos verify answer.json --public-key key.pub` (`openssl pkey -in key.pem -pubout -out key.pub` gives the public key) needs no data source. It accepts an answer (the JSON of `POST /v1/query`, of the MCP tool `query` or of `cosmos query --json`) or the envelope alone (the console's **Download evidence** file). With `--evidence`, it reads a CSV answer instead ([below](#verifying-a-csv)). It checks the signature, then recomputes `result_hash` from the rows the same way the server does, reading ISO dates and timestamps in the rows as timestamps. Each row must have exactly the signed `result.columns`: a row with an extra or a missing field does not match. Values read from the file, such as `key_id` and `query_id`, are printed with control characters replaced by `?`.

**Duplicate keys.** `cosmos verify` refuses a JSON file in which any object, at any depth, repeats a key (DEC-193), and exits `1` with `evidence JSON has a duplicate key: "<key>"` before it checks the signature. JSON parsers disagree on which of two repeated keys wins (Python and JavaScript keep the last, others the first or fail), so such a file could read one way to `verify` and another way to whoever reads it next. This applies to the answer, the envelope alone and the `--evidence` file of a CSV. The server, MCP and the console never write a repeated key.

**Values that are not JSON, and deep nesting.** `cosmos verify` also refuses, with exit `1` and before it checks the signature, a file that holds the literal `NaN`, `Infinity` or `-Infinity` or a number too large for a float, such as `1e400` (`evidence JSON has a non-finite number: <literal>`), and one whose arrays or objects are nested more than 200 levels deep (`evidence JSON is nested too deeply`) (DEC-201). Python's `json` reads the three literals, but they are not JSON, so other parsers fail on them or read them another way; the server, MCP and the console write a NaN or an infinity as `null` (see **NaN and infinity** below). An overflowing number would read as infinity, which the canonical JSON writes as `null`, so refusing it closes a signature bypass: an envelope signed with a `null`, such as `"as_of": null`, would otherwise still verify with `1e400` in its place. Large finite numbers such as `1e308` are read as before. Evidence is a few levels deep, and a file nested past the parser's limit would otherwise end in a traceback. The message is one line, as for a repeated key, and it applies to the same files.

| Exit code | Meaning |
| --- | --- |
| `0` | The signature is valid and the rows match the signed `result_hash` |
| `1` | The evidence is unsigned, the signature does not match (the envelope was changed, or another key signed it), the evidence JSON repeats a key in an object, holds `NaN`, `Infinity`, `-Infinity` or an overflowing number such as `1e400`, or is nested too deeply, or the rows do not match |
| `2` | The file or the public key cannot be read, or `cryptography` is not installed |
| `3` | The signature is valid but the rows are NOT verified: the file has no rows (the envelope alone, such as the console's evidence download) or not all of them (an MCP answer cut at 200 rows, `truncated`, or a CSV with fewer rows than the signed `row_count`); or they do not match while the file may have lost what the server hashed (below), so such a mismatch cannot be told from a change |

**NaN and infinity.** The server hashes a NaN or an infinity as it is (NaN as `"NaN"`), but JSON cannot carry them: the API, MCP and `cosmos query --json` write them as `null`, at any depth (inside a list-valued dimension too), and the console's CSV as an empty cell. The rows of such an answer never match `result_hash`, so `cosmos verify` exits `3` (not verified) rather than `1` whenever rows that do not match contain nulls (at any depth) (empty cells in a numeric column of a CSV): a null may be one of those values, and the hash cannot tell.

#### Verifying a CSV

`cosmos verify answer.csv --evidence answer-evidence.json --public-key key.pub` (DEC-115) checks a CSV against its evidence: the console's **Download CSV** with its **Download evidence** file (the whole JSON answer is accepted as `--evidence` too). It checks the signature as above, then reads the CSV back to the values the server hashed and recomputes `result_hash`. A `.csv` file without `--evidence` is refused (exit `2`), as is a `.json` file with it, and a file that is not UTF-8 or not a valid RFC 4180 CSV.

The CSV is read as the console writes it: an optional byte order mark; a header naming each column by its member (`orders.status`) or its column name (`orders__status`), in any order, which must be exactly the signed `result.columns`; one line per row, in any order; an empty cell for null; `true` and `false` (lowercase) for booleans; numbers as JavaScript's `String()` writes them (`1.0` as `1`, `-0` as `0`, `1e-7`, `1.5e+21`; not `+3`, `03`, `1E3`, `nan` or `Infinity`), as the server's CSV (DEC-113) writes them too; and a single quote before any text that starts with `=`, `+`, `-`, `@`, a tab, CR or LF and is not a plain number (the formula guard), which `verify` takes off again. A CSV carries no types, and the evidence records only each dimension's `type` (a metric is a number), so each column is read in the ways its cells allow, its declared type first: whole numbers as integers or as floats (a `DECIMAL` is hashed as a float), ISO dates and timestamps as timestamps, `true`/`false` as booleans, the rest as text; a `0` in a float column also as -0.0. `verify` hashes the values read back from the CSV's own cells against the signed `result.hash`; it never compares the CSV with the text of a JSON answer, so a cell `1234` where the JSON said `1234.0` is not a difference (the cell is tried as the integer and as the float, which the hash tells apart). A cell longer than 64 characters is read as text only. Combinations are tried with the most likely readings first (the declared types), and a match on any of them counts. The work is bounded: at most 1,024 combinations, and at most 20 million cells hashed over all of them (so fewer combinations for a large CSV); the readings left untried make a mismatch exit `3`, not `1`.

- **Exit `1`:** the header does not name the signed columns, a line has another number of fields, the CSV has more rows than the signed `row_count`, or no reading matches and nothing below explains it: a cell was changed.
- **Exit `3`:** the CSV has fewer rows than the signed `row_count` (an answer cut at the explorer's row limit, or rows removed); or no reading matches while the CSV may have lost what the server hashed, and the message names the column and the reason: empty cells in a numeric column (a NaN or an infinity); two or more empty cells in a text column (each may be null or empty text, which the CSV writes alike); two or more cells that start with `'` and `=`, `+`, `-` or `@` (a text that itself started with a quote cannot be told from a guarded one); two or more cells `0` in a float column (each may be a -0.0, which JavaScript writes as `0`); numbers of 2^53 or more (the browser's JSON reader rounds integers that large before the console writes them); or more readings than were tried.

So a CSV verifies when it is exactly what the console wrote. **Exit `3` can hide an edit:** when any column has one of these losses, a change anywhere in the CSV, in that column or another, is reported as not verified (exit `3`), not as a change (exit `1`). Treat both as a failure.

What a successful check does not say:

- **That the CSV is safe to open.** `verify` does not require the formula guard: a CSV whose text cells start with `=`, `+`, `-` or `@` without the leading quote (written by another tool, or with the quotes removed) verifies just the same, and a spreadsheet would run those cells as formulas. Open a CSV from someone else with care.
- **What the hash does not keep.** `result_hash` is computed from canonical values (`_canonical`, unchanged by DEC-115): a timestamp's time zone offset is dropped (`10:00+02:00` and `10:00Z` hash alike), floats and decimals keep 10 significant digits, and the order of the rows does not count. A CSV that differs from the answer only in those respects verifies, as the JSON answer does.

**Get the public key out of band.** `cosmos verify` trusts the public key it is given: obtain it from the server's operator through a channel you trust, not from the file being checked or from whoever sent it. It does not compare the key's fingerprint with `key_id`, which is only a label (and may be set freely with `COSMOS_EVIDENCE_KEY_ID`); a valid signature means the envelope was signed by the private key matching the key you supplied.

A valid signature proves that the holder of that private key produced the envelope and the rows unchanged; like the rest of the envelope, it does not prove that the number is right.

## Reconciliation

`cosmos reconcile` compares a governed metric with an existing definition and explains why the numbers differ ([ADR 0008](decisions/0008-verifiable-numbers-as-phase-2-differentiator.md)):

- **Metric versus SQL** (`--sql legacy.sql`): the legacy query returns the request's dimensions and one value column, matched by name or by position.
- **Model versus model** (`--other-model path`): the same request on another semantic model, such as an imported dbt or Cube model.
- **Metric versus a report's numbers** (`--expected report.csv`, DEC-38): the numbers a report shows, exported as CSV from Excel, Power BI or a finance close, when the SQL behind them is not at hand. See [the expected CSV](#the-expected-csv) below.

The report gives matched and differing rows, keys found on one side only, totals with the difference in percent, examples with the difference on each row, the governed formula and `as_of`, and the `tolerance` that decided which rows agree: the default (equal up to float noise) or the one the metric declares, such as `reconciliation: {abs_tolerance: 0.01}` for a report rounded to cents ([reconciliation tolerance](semantic-model.md#reconciliation-tolerance)). Rows that agree only within a declared tolerance are counted in `rows.within_tolerance` and listed in `tolerated`. When the numbers differ, the engine runs **probes**: variants of the governed query, each reproducing a classic mistake. A probe that matches the other side on every row is reported as a likely cause:

| Cause | What the legacy definition does |
| --- | --- |
| `filter_difference` | Includes or excludes categories (for example, counts canceled orders, or ignores the metric's filter) |
| `fan_out` | Joins a one-to-many table before aggregating, so parent rows count once per child row |
| `inner_join_drop` | Only counts rows that have a match in another table (INNER JOIN) |
| `count_not_distinct` | Counts rows instead of distinct values |
| `time_shift` | Buckets dates shifted by some hours, such as a UTC conversion |
| `truncation` | Integer division, or an average over an integer column |
| `rounding` | Rounds the values |
| `null_group_dropped` | Drops rows whose dimension is null (no match in a join, or an IS NOT NULL filter) |
| `different_metric` | Computes another metric of the model (for example, net instead of gross revenue) |

Probes are evidence, not proof: when two causes produce the same numbers, both are listed. The [divergence zoo](../examples/ecommerce/divergence_zoo.yml) plants each mistake in legacy SQL and is diagnosed on DuckDB, Postgres and SQL Server in the tests (`cosmos reconcile --cases examples/ecommerce/divergence_zoo.yml` runs it as a demo).

Legacy SQL can read anything the database user can, bypassing row filters, so arbitrary reconciliation is an operator tool in the CLI. The REST API (`POST /v1/reconcile/{case}`) and the MCP tool `reconcile` run only the cases the operator declared in `COSMOS_CHECK_CASES` (DEC-45; point it at the same file as `cosmos check --cases`, since health matches cases by id, and every run records the file's sha256 as `cases_hash`), never SQL from the caller, as the caller, audited like a query (event `reconcile`) and recorded as a partial check run. Row filters cannot be applied to hand-written SQL, so a case is refused when a row filter applies to its governed side or when its SQL reads anything other than the tables of models without row filters: a view, another table, a table function or SQL that does not parse is refused. CTE references are resolved by scope, and a CTE named like a model's table or like any table the SQL reads is refused, so shadowing cannot hide a table. Against models with row filters, names match leniently (an unqualified or differently quoted `customers` counts as `public.customers`); against models without them, strictly (quoting respected, schema and catalog compared when both sides carry them). The row diff lists at most 200 rows. The evidence carries a `reconcile_id`, which is not a `query_id`: a reconciliation is not replayable, and the console does not count it as a query. Diagnosis probes run as the caller, so a cause can depend on the caller's row filters; probes never return rows. The console's latest check and check history use full runs only; partial runs are marked `partial` in the runs list. A case runs at most once per `COSMOS_RECONCILE_MIN_INTERVAL` seconds (60 by default; a call sooner is a 429 and records no run), and a reconciliation holds the connection lock one statement at a time, so queries run between its statements. A case that cannot run is recorded in the runs log with its error type only, since a database message may quote its SQL. The governed side uses the database server's date as `as_of`, so both sides agree on "today"; against a report, pass the report's date with `--as-of` when it is not today's.

### The expected CSV

```bash
cosmos reconcile net_revenue --by orders.status --expected finance_close.csv
```

```csv
orders.status,net_revenue
completed,3619000
pending,376000
canceled,561000
```

- **Columns.** One column per `--by` dimension and one for the metric, in any order. A dimension column is named as the request names it (`orders.status`, `orders.ordered_at__month`) or as the query output names it (`orders__status`), so the output of `cosmos query --csv` is accepted as is. Each row is one combination of the dimensions.
- **Values.** The metric column holds plain numbers with a dot for decimals (`1820000.5`, `-3`, `1.2e6`); thousands separators are refused, since `1,820` could mean either 1820 or 1.82. A time dimension takes ISO dates or date-times (`2026-04-01`), or `YYYY-MM` for a month; a boolean takes `true`/`false`, `1`/`0` or `yes`/`no`; a number dimension takes a number. An empty cell is null: in a dimension, the null group; in the metric column, a report that shows no value.
- **Categorical values.** They are compared as written, without stripping spaces, so `completed ` (with a trailing space) is not `completed`. An empty cell is the null group, so an empty-string category and NULL are the same key. When the database returns numbers for a categorical dimension (one over an integer column, such as `customer_id`), a cell matches the value whose text it is exactly: `7` is the customer 7, while `07` or `7.0` stays on the report's side only.
- **File.** UTF-8, comma-separated, with or without the byte order mark Excel writes.
- **Errors.** An unknown column, a missing dimension or metric column, a column given twice, a value that is not a number (or not a date, for a time dimension), a line with the wrong number of fields and a row repeated are refused with the file, line and column; nothing is compared.
- **Report.** The same report as against SQL, with the same tolerance and probes: rows that agree, agree within the metric's tolerance, differ, or are found on one side only (`only_in_cosmos`, `only_in_legacy`, where "legacy" is the report). `legacy` is `{"kind": "csv", "file", "file_hash", "rows"}`, with the SHA-256 of the file.

## Impact analysis

`cosmos impact <kind:name>` lists what a change affects, following the compiled graph: metrics built on a measure (directly or through other metrics), metrics whose filters use a dimension, rules bound to a column, row filters, glossary concepts, and the models that join to an affected model. Models that join to a changed model are listed but not expanded: a change to `customers` does not change order revenue unless a query groups or filters by customer attributes, which the consumers section shows.

With `--audit` (or `COSMOS_AUDIT_LOG`), the report adds the **consumers**: who queried any affected member, through which channel, how many times and when last. With `--changes-from <previous model>`, the command first finds the members whose definition changed (metrics, measures, dimensions, rules, glossary concepts and models, including removals) and reports their combined impact, which is what a reviewer needs on a pull request.

`GET /v1/impact/{kind:name}` and the MCP tool `impact` return the same report for one target. The consumers are personal data, so they are returned only to the subjects in `COSMOS_CONSOLE_ADMINS` (and to `--allow-anonymous` in local development); for everyone else the `consumers` key is absent and `consumers_visible` is `false`.

## Business knowledge graph

Teams, systems and processes declared in the model (see [the semantic model](semantic-model.md#business-context)) extend the dependency graph: systems feed models, processes run on systems and use metrics and rules, and teams own all of them. `cosmos impact` follows these links too, so the impact of `system:payment_gateway` reaches the `payments` model, the `collection_gap` metric, the `order_to_cash` process and the `controllership` team. `explain` (REST, MCP and CLI) answers who owns a member, which systems its data comes from and which processes rely on it. `cosmos graph` exports the whole graph or a focused part as Mermaid, Graphviz DOT or JSON.

## Usage and cost

`cosmos usage` reads the audit log and reports queries, errors, policy denials, rows, duration and an estimated cost per metric, business rule, user, channel (AI agents appear as `mcp`) and data source, plus the slowest queries and the metrics nobody queried in the period (`--since`, `--until`). Rates are set per data source in `connections.yml`:

```yaml
data_sources:
  warehouse:
    type: databricks
    cost: { per_query: 0.0, per_second: 0.002, per_1k_rows: 0.0, currency: USD }
```

The cost is an estimate, not billing data: a query costs `per_query + per_second × duration + per_1k_rows × rows / 1000`, split evenly across the metrics it requested; queries denied or rejected before reaching a data source cost nothing. All data sources must use the same currency ([ADR 0009](decisions/0009-business-context-as-phase-3-differentiator.md)).

## AI-assisted discovery

`cosmos suggest` asks Claude (`claude-opus-5-5` by default, `--llm` to change it) for glossary concepts with English and Portuguese labels, business rules, metrics and descriptions that the model is missing ([ADR 0009](decisions/0009-business-context-as-phase-3-differentiator.md)). It complements `cosmos bootstrap`: bootstrap drafts the structure from the catalog without AI; discovery adds business meaning on top.

- **What the model sees:** model, dimension, measure, metric, rule and concept names, types and descriptions. Sample values (up to 10 distinct values per column) only with `--samples`, and never for columns classified as personal or sensitive.
- **Strict answer:** the request uses structured outputs with a strict JSON Schema, so the answer always parses; refusals use Anthropic's default fallback model, and a refusal or a truncated answer is reported as an error.
- **Validated by the engine:** each suggestion is compiled into a copy of the model. With `--source`, a query using it is planned and run on the data source: metrics as metrics, predicate rules as filters, and classification and derived rules as dimensions of their model. Repeat `--source` for every database the model serves (`--source postgres --source sqlserver`). SQL that one database accepts can fail on another, and a suggestion is accepted only if it runs on all of them. Suggestions that reference unknown members, break validation, fail on a source or collide with existing names are rejected with the reason.
- **Never applied:** accepted concepts, rules and metrics go to a separate YAML file (`-o suggestions.yml`) with a header asking for review, owners and tests; descriptions and rejections go to `suggestions.report.json`. Moving the file into the model directory is a person's decision, normally in a pull request.

It needs the optional `anthropic` package (`uv sync --extra ai`) and Claude API credentials (`ANTHROPIC_API_KEY` or an `ant auth login` profile). Tests use a fake model and need neither.

## Industry packs

A pack is a ready semantic model for one industry, written over logical tables and columns ([ADR 0009](decisions/0009-business-context-as-phase-3-differentiator.md)). The first one, `retail`, is seeded from the e-commerce example: orders, items, payments, customers, products and sellers, the revenue metrics, the `active_customer` (with its history) and `order_size_band` rules, the bilingual glossary, the regional row filter and the personal data classification. A test keeps the pack and the example identical.

`cosmos pack apply retail --source <data source> --schema <schema> -o semantic/retail.yml` reads the database catalog and maps every logical table and column by name:

| Match | Example |
| --- | --- |
| Same name, singular or plural, common prefixes removed (`tbl_`, `tb_`, `dim_`, `fact_`, `stg_`...) | `orders` -> `tbl_sales_orders` through the synonym `sales_orders` |
| The table's own key as `id` | `order_id` -> `id` |
| `<entity>_<column>` | `segment` -> `customer_segment` |
| Synonyms in English and Portuguese from the pack's `pack.yml` | `last_order_at` -> `last_purchase_date`, `amount` -> `valor_total` |
| Explicit `--map table=physical` or `--map table.column=physical` | for anything ambiguous |

Expressions are rewritten to the physical columns. What the database lacks is dropped together with everything that depended on it (a missing `sellers` table drops the `sellers` model and the seller entity; a missing column drops its dimension, and a rule bound to it), repeating until the model validates. Then every metric runs once on the data source and the rule tests run; the report (`.report.json`) lists every mapping, rename, missing item and removal. The output is a draft for review: owners, teams and row filters are the organization's to set.

The test maps the pack onto the same data stored with another naming convention (other table names, `id` keys, prefixes, synonyms, no sellers and no health plan column) and checks that it answers with the same numbers as the hand-written model on DuckDB, Postgres and SQL Server.

## Model bootstrap

`cosmos bootstrap -o draft.yml` drafts a semantic model from the database catalog (`information_schema`, available on DuckDB, Postgres and SQL Server), without AI:

| Inference | How |
| --- | --- |
| Primary keys | Declared keys; otherwise a column named `id` or `<singular>_id`, confirmed unique and not null in the data |
| Joins | A `<name>_id` column matching another table's key becomes a foreign entity; the report gives its coverage (rows without a match) |
| Dimensions | Text, boolean and date columns; integer columns with few distinct values are also kept as dimensions, flagged for review |
| Measures | Numeric columns as `sum` (`avg` for prices, rates and percentages), plus a row count per table |
| LGPD | Suggested `sensitivity` for columns such as CPF, e-mail, phone, health plan, and names in tables of people |

Every inference goes into the report (`--report report.json`); the draft is a starting point for review, never a published model. On the example database the draft finds the same keys and joins as the hand-written model and answers with the same numbers, including two-hop joins, and the whole path from raw database to the first governed query takes about 3 seconds. Real databases with less regular naming will need more review.

## MCP server tools

| Tool | What it returns |
| --- | --- |
| `search_concepts` | Glossary concepts matching the question's terms, including synonyms, with the member or rule behind each one |
| `explain` | The definition of a metric, concept or rule in natural language: owner, effective date and logic, plus `health` (`healthy`, `attention`, `failing` or `unchecked`, with reasons), as the console shows it |
| `list_members` | Available metrics, dimensions and rules |
| `query` | The result of a metrics request, with policies already applied |
| `show_sql` | The SQL the engine generated for a request |
| `replay` | Whether the model, the SQL or the data changed since one of the user's audited queries |
| `impact` | What a change to a member affects, by owner, source systems and processes |
| `dimension_values` | The distinct values of a categorical or boolean dimension with their row counts, or the date range of a time dimension (first and last day with rows, distinct days, in the model's time zone), after the user's row filters and the request's `filters` (also `GET` and `POST /v1/dimensions/{name}/values`) |
| `reconcile` | Runs a declared reconciliation case (`COSMOS_CHECK_CASES`) as the caller: outcome, row diff (at most 200 rows), likely causes, the metric's updated health and the evidence; records a partial check run. Without `case`, the declared cases (id and title). Refused for cases under row filters; at most once a minute per case (also `GET /v1/reconcile` and `POST /v1/reconcile/{case}`) |
| `explain_change` | Why a number changed: a metric in two periods, the change split by the values of each requested dimension and ranked by contribution, with the evidence of its four queries (also `POST /v1/explain-change`; [below](#contribution-analysis)) |
| `data_freshness` | Whether the data of each model that declares `freshness` was current at the latest `cosmos check` with a data source, judged as the console's Fresh badge judges it, without running a query (also `GET /v1/freshness`; [below](#data-freshness-for-agents)) |

### Data freshness for agents

`data_freshness` (MCP) and `GET /v1/freshness` (DEC-129) tell an agent whether the data behind an answer is current before it quotes a number. They read the freshness that the latest `cosmos check` with a data source recorded in `COSMOS_RUNS_LOG` (DEC-90) and judge it as the console's Fresh trust badge does (DEC-116, `cosmos_semantic.trust.judge_freshness`): no data source is queried and nothing is recorded. They need the same credentials as every other route (an API key or an OIDC token; 401 without one).

The answer has `status`, the worst model's (`no`, then `warn`, then `unknown`, then `yes`), `today` (the date in the project's time zone the records are judged on), `checked_at` (the newest check that measured a model), `models` and `undeclared` (models without `freshness`, which do not count). Each entry of `models` has `model`, `time_dimension`, `max_age`, `status`, `reason` (the badge's reason code, such as `fresh_through`, `stale_at_check`, `freshness_record_old` or `freshness_not_checked`), `checked_at`, `checked_on` (the check's `as_of`), `data_through` and `age_days` (days from `data_through` to `today`). When no model declares freshness, no check has measured one or the runs log cannot be read, `status` is `unknown` and the top-level `reason` says which (`freshness_not_declared`, `freshness_not_checked`, `runs_log_unreadable`). The runs log is unreadable when the file cannot be opened or when any line of it is not valid JSON, not an object, or a check record of the wrong shape (DEC-175); one bad line makes the whole log unreadable rather than being skipped, since skipping it could present an older check as the latest. The answer never contains the file's path or contents, and the server log names only the error type.

The check runs with no user context, so the answer is the same for everyone except where the Checks page differs: when a model's row filters now need a user attribute, its `data_through` and `age_days` are null and `withheld` is `row_filters`. A failed check's error detail is never returned. Answers keep their own per-caller `freshness` evidence (DEC-64), measured at query time under the caller's row filters.

**In the evidence (DEC-178).** Every answer that reads a model declaring `freshness` also carries `check_freshness`: this same answer restricted to the models the answer reads, so the overall `status` is the worst of theirs and `undeclared` lists the models it reads without `freshness`. An agent sees in the answer itself whether the number comes from data that was current at the latest check, without a second call. The day and age of a model whose row filters need a user attribute are withheld (`withheld: row_filters`) exactly as above; when no check has run, `status` is `unknown` with `reason: freshness_not_checked`, and an unreadable runs log gives `reason: runs_log_unreadable` without failing the answer. It is judged on `today`, not on the answer's `as_of`. It reads the check runs log only: no extra query, and the SQL, `sql_hash`, numbers and model hash do not change. Without a model that declares `freshness` the envelope has no `check_freshness`.

### Contribution analysis

`explain_change` (MCP) and `POST /v1/explain-change` (DEC-63) answer "why did this number change?". The request names a `metric`, two periods (`before` and `after`, each `{"start", "end"}`, ISO days, both included, in the model's time zone), one to five `dimensions`, and optionally `time_dimension` (default: the only time dimension of the metric's model), `filters`, `limit`, `as_of` and `rules_as_of`.

The numbers are four ordinary queries through the same path as `query`, each with the same request `filters` plus `{time_dimension}__day >= start` and `<= end`, the caller's row filters, personal-data policy, audit record and evidence envelope. Per period, one query groups the metric by all the dimensions (the grid) and one asks for the metric alone (the total). When `as_of` is omitted it is resolved once and pinned in all four queries, so they read the same "today". `before.value` and `after.value` come from the totals, so they equal what `query` returns to the last digit, and so does `change`. Each dimension's split is summed from the grid rows in exact arithmetic (floats as their exact binary value), and each number is rounded to a float once, when returned. A value present in one period only counts as zero in the other (`present_in` lists the periods that have it). A group whose metric is NULL, or whose count is 0, is not present: that happens when the metric's own filter keeps no row of it. Values are ranked by the absolute change, largest first, ties by value; at most `limit` per dimension are returned (20 by default, at most 100) and the rest are summed into `other`. `share_of_change` is a value's change over the total change (null when the total change is zero), and `relative_change` the total change over the `before` value.

Simple metrics over `sum` and `count` measures, and such measures, are explained as above, since their values add up across a dimension. Ratios and averages are explained through their numerator and denominator (below). Distinct counts, minimums, maximums, derived and cumulative metrics are refused with the reason. A split that counts one row in several values (a dimension reached through a one-to-many join) is refused before any query runs, and so are time dimensions as splits (the periods never share their values) and grids of more than 10,000 combinations of values per period.

The response's `evidence` carries `query_ids` (`before`, `after`, `before_total` and `after_total`, each replayable with `replay`), the shared `model_hash`, `as_of`, `data_source`, metric definition, rules and policies (of the `before` grid), the four full envelopes under `queries`, and the checks. `checks.contributions_sum_to_total` tells whether, for every dimension, the sum of all its values' contributions equals the change of the independent totals: exactly for integers, and for floats within a relative tolerance of 1e-9 of the larger period value. `checks.contributions` records `total_change`, the `relative_tolerance` used (0 for integers), and per dimension its `sum` and whether it `passed`. A mismatch is not refused: the check is `false` and a caveat names the dimensions whose split does not explain the total. It happens when the split brings in a model the total does not use and that model has a row filter: grouping revenue by `customers.region` joins `customers` and applies its row filter, while revenue alone reads every order. A filter on that model (`{"dimension": "customers.region", "op": "is not null"}`) brings it into the totals too; note that such a filter also leaves out the rows without a match or with a null value, so it changes the totals, not only the joins.

**The share a row filter does not reach (DEC-119).** When the caller's row filters restrict the grid queries and not the totals, as in that example, each split gets a `row_filter_gap` line after `other`: `before`, `after` and `change` are each total minus the sum of the split's values (with `other`), and `share_of_change` its share of the change, so the split and that line add up to the totals and the change. It is the part of the totals outside the split's rows: the orders of other regions, and those with no customer, which the totals read and the caller's grid does not. `checks.contributions.row_filter_gap` records the line's change and a `row_filter_gap:` caveat says why, naming the caller's own row filters by `model.name` (as `policies.row_filters` shows them), never a filter's text; the `row_filter_not_applied:` caveat of the totals (DEC-83) is still listed. `contributions_sum_to_total` and `by_dimension` are unchanged: they check the split's values alone, so they stay `false`, with their caveat. For a ratio or an average the line is the totals' value minus the split's numerator over its denominator; it is not split into rate and mix effects, since its rows are not in the grid. Without such a filter, or when the split covers the totals (exactly for integers, within the float tolerance otherwise), there is no line, no check entry and no caveat, and the answer is as before. The numbers, the SQL and `sql_hash` of the four queries are unchanged. `cosmos explain-change` prints the line as a `row_filter_gap` row of each table and CSV (with empty rate and mix effects) and in the summary line; the console does not show it as a row yet, and lists the caveat.

**Ratios and averages: rate and mix (DEC-84).** A ratio metric whose numerator and denominator are `sum` or `count` measures (or simple metrics over them) of one model, and an `avg` measure (or a simple metric over one, without a filter) whose model also declares a `sum` measure and a `count` measure of the same expression (`expr`, whitespace aside; `COUNT(expr)` skips nulls as `AVG` does), are split too. The grid queries ask for the metric, its numerator and its denominator; the totals ask for the metric alone, so `before.value` and `after.value` are still what `query` returns. The response adds `decomposition` (`kind` `ratio` or `average`, `method` `midpoint_shift_share`, and the `numerator` and `denominator` read). With `D` a period's whole denominator (summed from the grid) and, for one value, `n` its numerator and `d` its denominator, the value's part of the metric is `n / D`, its share `s = d / D` and its rate `r = n / d`, so `n / D = s × r` and the parts add up to the period's value. A value's `before` and `after` are its parts, and its `change` (its contribution) is `s1 × r1 − s0 × r0`. `effects` splits it with the midpoint (symmetric) shift-share: `rate = (s0 + s1) / 2 × (r1 − r0)` (its own ratio moved) and `mix = (r0 + r1) / 2 × (s1 − s0)` (its share of the denominator moved), which add up to the contribution exactly; `effects` also gives `rate_before`, `rate_after`, `share_before` and `share_after`. A value present in one period only has no rate there (`rate_before` or `rate_after` is null): its rate effect is 0 and its whole change is mix. A value with a numerator but no denominator in a period has no rate either, and its whole change is rate, since no share of the denominator moved. Each dimension's `effects` (`rate` and `mix` over all its values, `other` included) add up to the total change; different dimensions split it differently. `other` carries the summed effects, rates and shares of the values past the limit. When a period has no value (no rows, or a denominator of 0), the request is refused after its queries ran. The check `contributions_sum_to_total` applies as for sums, with the float tolerance, and a caveat describes the decomposition. Not split yet: a ratio with a filter of its own, a ratio whose numerator and denominator are on different models, a ratio of anything but `sum` and `count`, an average with a metric filter, and an average whose model lacks its `sum` or `count` measure (the message names the measure to add). Distinct counts are still refused.

Each answer is audited once with the event `explain_change`, carrying the four `query_ids`; the four queries are audited as queries. A refusal, or a failure of any of the queries, is also recorded once as an `explain_change` error, besides the `query` error record that `compile` or `query` writes for an error of its own. Usage and cost (`cosmos usage`, the console's usage view) count only `query` records, so an answer counts as its four queries.

### Member health

`explain` (MCP and `GET /v1/explain/{name}`) and the console's member view (`GET /v1/console/members/{id}`) return the same `health`, computed by `cosmos_semantic.health` from the rule tests and the latest check run in `COSMOS_RUNS_LOG`. It holds no audit data, so any authenticated user sees it. Each member's health has a `state`, `reasons` (codes with parameters, never sentences) and two timestamps:

| Field | Meaning |
| --- | --- |
| `last_reconciled_at` | When the latest check run reconciled this metric or measure (ISO 8601); null when it did not, and for rules and processes. A partial run (one case through `reconcile`, DEC-45) updates only its case; the others keep the latest full run, and the metric's time is the newest of its cases (staleness is judged on the oldest) |
| `last_tests_run_at` | When the latest check run ran the rule tests; null when no run recorded them |

| Reason | State | Parameters |
| --- | --- | --- |
| `rule_tests_fail` | `failing` | `failed`, `total` |
| `rule_tests_pass` | `healthy` | `total` |
| `no_tests` | `unchecked` | |
| `never_reconciled` | `unchecked` | |
| `reconciliation_failed` | `failing` | `case`, `title`, `at` (when that check run ran), and `tolerance` when the metric declares one |
| `reconciled` | `healthy` | `count`, `at`, and `tolerance` when the metric declares one |
| `reconciliation_stale` | `attention` | `at`, `max_age`: the metric matched, but longer ago than the project's `health.max_age` |
| `depends_on_failing` | `attention` | `member` |
| `runs_log_unreadable` | `unchecked` | (the runs log cannot be opened, or a line is not valid JSON or not a check record of the right shape; DEC-175) |

Without `health.max_age` no reconciliation is ever stale, and states are as before. A run without a readable `at` counts as stale when `max_age` is set. Rule tests run again each time health is computed, so they are never stale.

## Authoring flow

1. The user edits files in `semantic/`, or imports an Ossie, dbt or Cube model.
2. In a pull request, CI runs the validator: missing references, ambiguous join paths and invalid metrics fail the build.
3. On merge to the main branch, the model is published to the API and MCP.
4. The same model can be exported to Ossie, Cube or dbt.

## Security

- **User context:** every query arrives with a JWT issued by an external OIDC provider (Entra ID first; Keycloak, Okta and Auth0 work the same way). Cosmos validates the signature against the provider's JWKS and never issues tokens. The token's claims feed the row filters defined in the model (for example, the user's region or company).
- **Claim mapping:** the model declares in `user_context` each `$user` field and the token claim it comes from; if a required claim is missing, the query is denied.
- **Agents on behalf of users:** the agent queries with the token of the user who asked (on-behalf-of flow), never with a generic service identity.
- **Remote MCP as an OAuth protected resource:** following the MCP authorization spec, `/mcp` answers requests without a valid token with HTTP 401 and `WWW-Authenticate: Bearer resource_metadata="…"`, and `/.well-known/oauth-protected-resource` (RFC 9728) names the identity provider, so clients such as Claude discover it and sign the user in. A token without the required claims gets 403. `COSMOS_PUBLIC_URL` sets the public address behind a proxy. Each tool call still validates the token of its own message.
- **Development mode:** API keys bound to a fixed user context, only for local and self-hosted use without an identity provider.
- **Query rate limit (DEC-158):** with `COSMOS_QUERY_RATE_LIMIT` set (`60/minute`; also `/second` and `/hour`; off by default), `cosmos serve` limits how many queries each caller runs. A caller is the subject of its API key or OIDC token, the same on REST and MCP, so both share one budget; the anonymous caller of `--allow-anonymous` has one budget of its own. Each caller has a token bucket in memory, per process: it holds as many queries as the limit and refills at its rate, so a burst of that size is allowed and then one query every period divided by the limit. `POST /v1/query`, the dimension values routes, `POST /v1/explain-change` and `POST /v1/replay/{query_id}`, and the MCP tools `query`, `dimension_values`, `explain_change` and `replay` take one query per request (an `explain_change` counts once, although it runs four). Over the limit, REST answers 429 with a `Retry-After` header (whole seconds) and MCP tools answer `{"error": "RateLimitError", "detail": …, "retry_after_seconds": …}`, before anything is compiled or run; every refusal is written to the audit log with its event and caller. Showing SQL (`POST /v1/sql`, the MCP tool `show_sql`) does not reach the database and is not limited. A View as query in the console counts against the admin asking. An invalid value stops `cosmos serve` at startup. Buckets are keyed by a SHA-256 of the subject and at most 10,000 are kept: buckets that have refilled go first, then the least recently used. Behind several replicas, each one keeps its own buckets. `cosmos replay` on the command line is not limited. Reconciliation (`POST /v1/reconcile/{case}`, the MCP tool `reconcile`) is not counted by this limit: it is bounded by `COSMOS_RECONCILE_MIN_INTERVAL` (one run per case per interval), whose 429 also carries `Retry-After`.
- **LGPD:** columns can be classified as personal or sensitive personal data. Agents never receive raw values of those columns, only aggregates or masked values.
- **Data source credentials** live in Azure Key Vault, never in the repository.
- **Read only:** the engine only generates `SELECT`, and connectors use database users without write permissions.

## Deployment

### Local

A `docker compose` with a demo Postgres (and, optionally, SQL Server) with sample data; the API and MCP server run with `cosmos serve`.

### Azure

| Resource | Use |
| --- | --- |
| Azure Container Apps | REST API and MCP server |
| Azure Database for PostgreSQL Flexible Server | Control plane metadata (phase 3) |
| Azure Key Vault | Data source credentials and development-mode keys |
| Log Analytics | Logs, metrics and query auditing |
| Microsoft Entra ID | Default identity provider; Cosmos only validates tokens |

No Cube API, refresh worker or Cube Store: the MVP infrastructure is as small as possible.

## Later phases

- **Result cache:** keep answers to repeated queries, with expiration; candidates include DuckDB over Parquet on Azure Blob Storage.
- **Postgres-compatible SQL endpoint:** so Power BI, Tableau and Excel can connect directly. Until then, BI users export to Cube.
- **Control plane:** accounts, projects, connections, editor and playground.
