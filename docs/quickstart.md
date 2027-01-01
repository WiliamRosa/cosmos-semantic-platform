# Quickstart

Five minutes from `pip install` to a governed number with its evidence. Everything runs locally on
DuckDB; nothing needs a server or an account.

## 1. Install and create a project

```bash
pip install "cosmos-semantic[duckdb,testdata]"
cosmos init demo
cd demo
cosmos demo-data
```

`cosmos init` writes the e-commerce example model (`semantic/`) and a `connections.yml` for a local
DuckDB file. `cosmos demo-data` fills `data/ecommerce.duckdb` with 2,000 customers, 6,000 orders,
their items and payments.

### Start on TPC-H instead

The TPC-H benchmark schema ships as a second demo (DEC-111): line items, orders, customers,
nations, regions and parts, with revenue, discount rate and the promotion share of TPC-H Q14.

```bash
cosmos init tpch-demo --demo tpch
cd tpch-demo
cosmos demo-data --demo tpch
cosmos query revenue --by region.name --evidence
cosmos explain metric:promo_revenue_share
```

`cosmos demo-data --demo tpch` fills `data/tpch.duckdb` with the data of DuckDB's `tpch`
extension (`CALL dbgen`) at scale factor 0.01 (60,000 lines; `--scale-factor` up to 10), the
same data the TPC-H reference cases run on. DuckDB downloads the extension the first time, so
that run needs network access. It loads into a `duckdb` data source only. It marks each table
it creates (a table comment), so running it again replaces its own tables; it refuses, naming
them, to replace any other table or view called `lineitem`, `orders`, `customer`, `nation`,
`region`, `part`, `partsupp` or `supplier` (your own data, or the e-commerce demo's `orders`),
unless you pass `--force`.

The TPC-H model carries six verified questions (DEC-142): TPC-H Q1's pricing summary by return
flag and line status, revenue, discount rate and returned revenue on lines shipped through
1998-09-02, and Q14's promotion share for September 1995, each with its expected rows at scale
factor 0.01 (TPC-H's own answers). Agents get them as examples (MCP `verified_questions`), also
from `cosmos serve --demo tpch`, and `cosmos check` runs them:

```bash
cosmos check --run-questions
# with the three reconciliation cases of a clone of the repository (legacy SQL per metric):
cosmos check --cases path/to/cosmos-semantic-platform/examples/tpch/reconciliations.yml
```

The expected rows hold at the default scale factor only; after `--scale-factor`, the questions
fail on their values. The rest of this quickstart uses the e-commerce demo.

### The console in one command

```bash
pip install "cosmos-semantic[duckdb,testdata,server]"
cosmos serve --demo ecommerce      # or: cosmos serve --demo tpch
```

`cosmos serve --demo` (DEC-140) does `cosmos init --demo <name>` and `cosmos demo-data` into a
`cosmos-demo` folder of the current directory, then serves it: open
<http://127.0.0.1:8080/console>. It runs in development mode, which accepts calls without
credentials. (When `COSMOS_OIDC_ISSUER` or `COSMOS_DEV_API_KEYS` is set, it warns and requires
credentials, as `cosmos serve` does; unset them to use the demo without credentials.) So:

- it listens on `127.0.0.1` only and refuses any other `--host`, and answers only requests whose
  `Host` is `127.0.0.1` or `localhost` (any port; others get 400), so a web page cannot reach it
  through DNS rebinding. `cosmos serve --allow-anonymous` on `127.0.0.1` or `localhost` checks
  the `Host` the same way;
- it takes no `--model` or `--connections`;
- the demo's data goes only into `cosmos-demo/data/<name>.duckdb`, whatever `COSMOS_DUCKDB_PATH`
  says.

Run it again and it reuses the folder when it holds that demo's files with the `connections.yml`
`cosmos init` generates: it writes nothing if the data file exists, and loads only the data if it
does not (say, an earlier `--demo tpch` run had no network). It refuses, writing nothing, a
`cosmos-demo` folder without those files (or holding the other demo), one whose `connections.yml`
was edited, and a symbolic link at `cosmos-demo`, `cosmos-demo/data` or the data file. Edit the
model files of a reused demo as you like; to point it at other data, use `cosmos init` and
`cosmos serve` instead. `--demo tpch` downloads DuckDB's `tpch` extension the first time.

### Query your own CSV or Parquet files

No database needed (DEC-161): a `duckdb` source can list files, each named as the table the
model reads.

```yaml
data_sources:
  local:
    type: duckdb
    files:
      public.orders: data/orders.parquet
      public.customers: data/customers.csv
```

When Cosmos connects, it creates a view per file in an in-memory database (without `path`), so
queries, evidence and row filters work as on any other source. The rules:

- A path is relative to the folder of `connections.yml`, and must stay inside it once `..` and
  symlinks are resolved; an absolute path is accepted only inside that folder.
- Local files only: a URL (`https://`, `s3://`, any `scheme://`) and a glob character (`*`,
  `?`, `[`, `]`, `{`, `}`, in the path as written or anywhere in the resolved path) are
  refused. Only `.csv`, `.csv.gz` and `.parquet` files are read.
- The connection reads the listed files and nothing else: DuckDB's external access is turned
  off, with those files as the only allowed paths, the setting is locked, and no extension is
  installed or loaded automatically. DuckDB spills to a private temporary folder, removed when
  the connection closes.
- A file that cannot be read, or a value that does not convert to its column's type, is
  reported by table name only (`could not read the file behind table customers`), never with
  the file's rows or path. Errors in `connections.yml` name `files.<table>`; `cosmos validate`
  shows the path as written in the file, never the value of an environment variable.
- CSV column types are detected from every row of the file, so each CSV is read in full when
  Cosmos connects. Numbers with a decimal point
  are `DOUBLE` (floating point: `0.1 + 0.2 + 0.3` is `0.6000000000000001`), and a date such as
  `01/02/2026` is read day-first (1 February). Write dates as ISO (`2026-02-01`), and use
  Parquet, which keeps its `DECIMAL` and `DATE` types, for exact amounts.
- A view reads its file again on every query, so an answer, its evidence and a replay reflect
  the file as it is at that moment: a changed file gives a different number for the same SQL.
  A file whose columns changed is reported as not matching the columns of its table: reconnect
  (restart the server) after changing a file's columns.
- Whoever can write to the folder of `connections.yml` is trusted: the paths are checked when
  Cosmos connects, and DuckDB reads the files when a query runs, so a file or folder replaced
  in between (by a symlink, say) is read as it is then.
- With a `path` (a DuckDB database file) the views are temporary, so nothing is written to
  the file, and each table name must be one without a schema (`orders`).
- `cosmos validate --connections connections.yml` reports a missing file, a path outside the
  folder, a URL or a glob without opening anything.

## 2. Ask for a metric

```bash
cosmos query revenue average_order_value --by orders.status
```

```text
orders__status  revenue        average_order_value
--------------  -------------  -------------------
pending         1,578,795.78   2,626.95
canceled        1,518,830.03   2,548.37
completed       12,562,542.20  2,615.56
```

Your numbers differ: the data is generated around today's date. Add `--show-sql` to see the SQL the
engine wrote, or `--evidence` to see how it got there:

```text
evidence  q_2eae279c2b6b494da485
  model   edb8d14a70cd1e35  engine 0.1.0
  as of   2026-11-04 (America/New_York)  source local (duckdb)
  metric  revenue = SUM(orders.amount)
  lineage orders
  sql     eb5ca2c843244937  result 451c5e52d6f85089 (3 rows)
```

To take the result to a spreadsheet or a script, add `--csv`. Standard output is then only the CSV: a header, then one line per row, with values at full precision, without thousands separators. The `query_id` line goes to standard error, so redirecting gives a clean file:

```bash
cosmos query revenue average_order_value --by orders.status --csv > revenue.csv
```

```text
orders__status,revenue,average_order_value
canceled,1518830.029999999,2548.3725335570452
pending,1578795.779999999,2626.948053244591
completed,12562542.200000022,2615.561565688116
```

`--csv` and `--json` cannot be combined.

To keep only the rows whose numbers pass a threshold, add `--metric-filter` (repeatable). It
applies after aggregation, so it compares each status's revenue, not each order's amount:

```bash
cosmos query revenue order_count --by orders.status --metric-filter "{revenue} > 1600000"
```

A condition compares a requested metric with a number (`=`, `<>`, `<`, `<=`, `>`, `>=`) or
tests `IS NULL` / `IS NOT NULL`, joined by `AND`; anything else is refused. `--order` and
`--limit` apply to the rows kept.

To ask why a number changed between two periods, use `cosmos explain-change`. It takes a
metric, two periods (`START..END`, ISO dates, both days included) and one or more `--by`
dimensions, and ranks each dimension's values by their contribution to the change, largest
first:

```bash
cosmos explain-change revenue --before 2026-10-01..2026-10-31 --after 2026-11-01..2026-11-30 --by orders.status
```

```text
revenue  2026-10-01..2026-10-31 -> 2026-11-01..2026-11-30  (orders.ordered_at)
  before 296,521.09  after 329,776.50  change +33,255.41 (+11.2%)

orders.status  (3 values)
#  value          before       after      change   share
-  ---------  ----------  ----------  ----------  ------
1  completed  230,043.89  259,908.55  +29,864.66  +89.8%
2  pending     25,350.78   32,919.67   +7,568.89  +22.8%
3  canceled    41,126.42   36,948.28   -4,178.14  -12.6%

contributions_sum_to_total passed  total change +33,255.41  orders.status: sum +33,255.41
query_ids before=q_6ab6…  after=q_4678…  before_total=q_be7d…  after_total=q_7f1d…
  note    Each split adds up to the total change: ...
```

The demo data is generated relative to today, so your numbers differ.

It is the same answer as the MCP tool `explain_change` and `POST /v1/explain-change`, from the
same code, so the numbers are identical: four ordinary queries (per period, one grouped by the
dimensions and one ungrouped), with the user's row filters (`-u`), `--where` filters, `--as-of`
and `--rules-as-of` applied as in `cosmos query`. The output ends with the check
`contributions_sum_to_total` and the four `query_id`s; `--evidence` adds each query's evidence.
`--json` prints the full answer, `--csv` one row per value (`dimension,rank,value,before,after,
change,share_of_change`, with the values past `--limit`, 20 by default, summed in a row ranked
`other`); they cannot be combined. Simple metrics over `sum` and `count` measures are
explained, so each split adds up to the change. A ratio such as `average_order_value` is
explained from its numerator and denominator: each value's change is also split into a rate
effect (its own ratio moved) and a mix effect (its share of the denominator moved), which add up
to it, shown in the `rate` and `mix` columns (`rate_effect,mix_effect` in the CSV). An `avg`
measure is explained the same way when its model declares the `sum` and `count` of its
expression. Other metrics, such as `net_revenue`, are refused with the reason. `--time-dimension` names the time dimension when the metric's model has
more than one.

## 3. Business rules and policies

The model defines `active_customer` as a business rule with an owner, a history and tests. Use it
as a filter; customers are row-filtered by the user's region:

```bash
cosmos query customer_count --where "{rule.active_customer}" --by customers.segment -u region=Midwest
cosmos explain rule:active_customer
```

Personal data never reaches AI agents. The same query from an agent, grouped by e-mail, is refused:

```bash
cosmos query customer_count --by customers.email --agent -u region=Midwest
# error: `customers.email` is personal data (LGPD) and never reaches AI agents, ...
```

## 4. Connect an AI agent

```bash
pip install "cosmos-semantic[duckdb,testdata,server]"
```

`cosmos init` also wrote `dev-keys.yml`: a development key, `dev-midwest`, that stands for a user
in the Midwest region, so row filters apply to the agent too. A client starts the server from its
own working directory, so give it absolute paths. For Claude Code, from the `demo` folder:

```bash
claude mcp add cosmos \
  --env COSMOS_DEV_API_KEYS="$PWD/dev-keys.yml" \
  --env COSMOS_API_KEY=dev-midwest \
  --env COSMOS_DUCKDB_PATH="$PWD/data/ecommerce.duckdb" \
  -- cosmos mcp -m "$PWD/semantic" -c "$PWD/connections.yml"
```

Any MCP client works the same way: command `cosmos`, arguments `mcp -m <semantic> -c
<connections.yml>`, and those three environment variables. The agent gets twelve tools:

| Tool | What it does |
| --- | --- |
| `search_concepts` | Finds glossary concepts by term or synonym, in English or Portuguese ("compradores ativos" finds `active_customer`) |
| `explain` | Definition, owner, logic and history of a metric, rule, dimension or concept, and the member's health: whether its rule tests pass and its last reconciliation matched |
| `list_members` | The metrics, dimensions and rules it can ask for |
| `verified_questions` | Questions already tied to a request that `cosmos check` proves (DEC-104), optionally for one `metric`: the agent reuses the request when the user asks the same thing |
| `query` | Runs a metrics request with the user's policies and returns the evidence envelope; `filters` take objects such as `{"dimension": "customers.region", "op": "=", "value": "Midwest"}` (the server writes the literal) or expression strings; `metric_filters` (such as `{revenue} > 1000`) keep only the rows whose metric values meet the conditions; `fill_periods: true` returns every day, week or month between the bounds of the date filter, periods with no facts included (counts 0) |
| `show_sql` | The SQL the engine would run, without running it |
| `replay` | Re-runs one of the user's audited queries by `query_id` and tells whether the model, the SQL or the data changed (needs `COSMOS_AUDIT_LOG`) |
| `impact` | What a change to a member (`kind:name`, such as `rule:active_customer`) affects, by owner, source systems and processes; who queried it is shown only to admins (`COSMOS_CONSOLE_ADMINS`) |
| `dimension_values` | The exact values of a categorical or boolean dimension (`customers.region`), with row counts, after the user's row filters; personal data is refused; at most 100 values (past 10,000 distinct values the list is marked `truncated`, and ties at that cut-off may differ between databases). For a time dimension (`orders.ordered_at`), the first and last day with data and the number of distinct days, in the model's time zone. `filters`, as in `query`, narrow the rows counted |
| `reconcile` | Runs a reconciliation case the operator declared (`COSMOS_CHECK_CASES`, the file `cosmos check --cases` reads) and returns whether the metric still matches the legacy report, the row diff and the likely causes; it records a check run, so the metric's health updates. Without `case` it lists the declared cases (id and title). Cases that read data under row filters are refused, and a case runs at most once a minute. Its `reconcile_id` is not replayable |
| `explain_change` | Why a number changed: a metric in two periods (`before` and `after`), the change split by each dimension's values and ranked by contribution, with the `query_id`s of its four queries and a check that the splits add up to the change. Simple metrics over `sum` and `count` measures; ratios and averages too, each value's change split into a rate and a mix effect; distinct counts are refused with the reason |
| `data_freshness` | Whether the data of each model that declares `freshness` was current at the latest `cosmos check` with a data source (DEC-129), the same judgment as the console's Fresh badge: `yes`, `no`, `warn` or `unknown` per model, with `checked_at`, `data_through` and `age_days`; `unknown` when no check has run. Runs no query |

Ask it "how many active buyers do we have?": it finds the rule through the synonym, queries
`customer_count` filtered by `{rule.active_customer}` for the Midwest, and cannot group by e-mail.
For a shared server, `cosmos serve` runs the REST API (`/v1`) and MCP over HTTP (`/mcp`) with an
OIDC provider instead of development keys.

### Excel and Power Query

The REST API returns an answer as CSV when asked with `Accept: text/csv` (DEC-113): UTF-8 with a byte order mark, so accents survive, and text cells that would start a formula are prefixed with `'`. The evidence comes in the headers `X-Cosmos-Query-Id`, `X-Cosmos-Sql-Hash` and `X-Cosmos-Result-Hash`. A number can read differently from the JSON answer (`1234` for `1234.0`); the value, and the result hash, are the same.

```bash
curl -X POST localhost:8080/v1/query -H "Authorization: Bearer <token>" \
  -H "Accept: text/csv" -H "content-type: application/json" \
  -d '{"metrics": ["revenue"], "dimensions": ["customers.segment"]}' -o revenue.csv
```

In Excel or Power BI, **Get Data > Blank Query**, then in the **Advanced Editor** (the Web connector, with the token in the `Authorization` header; choose **Anonymous** when Power Query asks how to connect, since the header carries the credential):

```powerquery
let
    Token = "<token>",
    Body = Json.FromValue([
        metrics = {"revenue", "order_count"},
        dimensions = {"customers.segment"}
    ]),
    Response = Web.Contents("https://cosmos.example.com/v1/query", [
        Headers = [
            Authorization = "Bearer " & Token,
            Accept = "text/csv",
            #"Content-Type" = "application/json"
        ],
        Content = Body
    ]),
    Csv = Csv.Document(Response, [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),
    Table = Table.PromoteHeaders(Csv, [PromoteAllScalars = true])
in
    Table
```

`Content` makes the request a `POST`. A token expires, so for a scheduled refresh keep it out of the query: use a parameter, or a development key in `X-API-Key` on a local server only. The row filters of the token's user apply, as in any other answer.

## Next

- Point `connections.yml` at Postgres, SQL Server, MySQL, MariaDB, Oracle, Databricks,
  Snowflake, BigQuery or Trino/Starburst (extras `postgres`, `sqlserver`, `mysql`, `oracle`,
  `databricks`, `snowflake`, `bigquery`, `trino`; Trino is in preview) and
  run the same model there.
- Draft a model of your own database with `cosmos bootstrap`, or import one with
  `cosmos import dbt|cube|ossie|powerbi|databricks`.
- Deploying from the Azure Marketplace? The wizard's "Data source" step connects the
  instance to your own PostgreSQL or Azure SQL Database, over an encrypted connection, with
  the password in Key Vault and Microsoft Entra ID sign-in required
  ([deploy/azure](../deploy/azure/README.md#connect-your-own-database)).
- Check the model on every pull request with `cosmos validate --github` and
  `cosmos check --github` ([CI](ci.md)).
- Read the [semantic model reference](semantic-model.md) and the [architecture](architecture.md).
