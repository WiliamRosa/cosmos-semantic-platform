# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/). Before 1.0, a minor version may change the authoring
format or the API; such changes are listed under **Changed**.

## [Unreleased]

### Added

- `cosmos import powerbi` reads the locale id of a `[$$-1009]`-style tag in a measure's
  `formatString` (DEC-187), so Canadian, Australian, New Zealand, Singapore, Hong Kong,
  Taiwan, Mexican, Argentine, Chilean, Colombian and Brazilian dollar formats import as
  `CAD`, `AUD`, `NZD`, `SGD`, `HKD`, `TWD`, `MXN`, `ARS`, `CLP`, `COP` and `BRL` instead of
  `USD`. The locale id is hex in any case (`[$$-C09]`, `[$$-c0c]`); an unlisted one, and a
  `$` outside a tag, stay `USD`, and `[$€-2]`, `[$R$-416]` and `[$CAD]` read as before.
  Display label only; the numbers and the SQL do not change. See "Display formats" in
  `docs/interoperability.md#importing-power-bi`.

### Changed

- A live backend that cannot log in now stops with one error (DEC-199). When a connector
  fixture (Databricks, BigQuery, Snowflake, and the containerized databases) cannot be set up,
  the first test that needs it errors with one redacted line such as
  `databricks: authentication failed: <reason>` (or `setup failed: <reason>`), and the other
  tests of that backend are skipped with the same reason instead of each repeating the error
  (a failed Databricks login used to show 81 failures and 161 errors). The session still
  fails. With `COSMOS_LIVE_SUMMARY` set, the reasons of the stopped backends come first in the
  summary. Tests only; no SQL or number changes. See `CONTRIBUTING.md`.
- `cosmos verify` rejects evidence JSON that holds the literal `NaN`, `Infinity` or `-Infinity`,
  a number too large for a float (such as `1e400` or `-1e400`), or that is nested too deeply
  (DEC-201): it exits `1` with `evidence JSON has a non-finite number: <literal>` or `evidence
  JSON is nested too deeply` before checking the signature, on one line and without a traceback
  (a long number is quoted up to 40 characters). This closes a signature bypass: an overflowing
  number read as infinity, which the canonical JSON writes as `null`, so an envelope signed with
  a `null` (such as `"as_of": null`) still verified after the `null` was replaced by `1e400`.
  The three literals are not JSON, so other parsers fail on them or read them another way; a
  file nested past the parser's limit (such as 100,000 `[`) used to end in a `RecursionError`
  traceback. Arrays and objects may nest 200 levels deep (`evidence.MAX_EVIDENCE_DEPTH`); real
  evidence is a few levels deep. Large finite numbers such as `1e308` still read as before. This
  applies to a JSON answer, an envelope and the `--evidence` file of a CSV, through
  `evidence.loads_evidence`. The server, MCP and console write a NaN or an infinity as `null`,
  so their files verify as before; this now holds inside a list or struct value too (a
  list-valued dimension holding `-inf` used to be written as `-Infinity` by `cosmos query
  --json`), and `cosmos query --json` and `cosmos explain-change --json` write strict JSON.
  Inside a list or struct only NaN and infinity change; other nested values, such as decimals,
  timestamps and bytes, are written as before, so their answers verify as before. Such an
  answer's rows are reported as not verified (exit `3`, they contain nulls), as for a top-level
  NaN; the signed `result_hash` does not change. See `docs/architecture.md#signed-evidence`.
- `cosmos verify` rejects evidence JSON in which any object, at any depth, repeats a key
  (DEC-193): it exits `1` with `evidence JSON has a duplicate key: "<key>"` before checking
  the signature. Parsers disagree on which of two repeated keys wins, so a signed answer could
  otherwise read one way to the verifier and another way to a different parser. This applies
  to a JSON answer, an envelope and the `--evidence` file of a CSV; the new
  `evidence.loads_evidence` does the parsing. Files the server, MCP and console write never
  repeat a key, so they verify as before. See `docs/architecture.md#signed-evidence`.
- The **Fresh** pill on the console's Query explorer can be read by keyboard and screen reader
  (DEC-192): it takes focus with Tab, its reasons show in a tooltip on focus as well as on
  hover, Escape dismisses the tooltip without moving focus, the tooltip is linked with
  `aria-describedby`, so a screen reader reads it, and a new answer's status is announced
  politely. Each line gives that model's own status. A model whose measured day is withheld
  because its row filters need a user attribute gives its own status, and when its check
  failed (it recorded a day after today) its own reason, instead of the same text for every
  such model. Console only: the API, the SQL and the numbers do not change. See
  `docs/console.md#query-explorer`.
- A reconciliation case's detail panel no longer shows the rows of a kept report when the
  check runs log is missing, for example deleted or rotated since the run (DEC-198, following
  DEC-190). A kept report's run was written to the log, so without it the console cannot tell
  whether a newer run superseded the report either: `GET /v1/console/reconciliations/{case}`
  answers `report: null` with `report_withheld: runs_log_missing`, and the panel says the log
  is missing and to run the case again. A missing log is not an unreadable one, so
  `runs_log_unreadable` stays `false`, as on the Overview (DEC-191). Before the first run, with
  no log and no kept report, the answer is `not_kept` as before, and a server without
  `COSMOS_RUNS_LOG` shows kept reports as before. No SQL or number changes. See
  `docs/console.md`.
- A reconciliation case's detail panel no longer shows the rows of a kept report when the
  check runs log cannot be read (DEC-190, following DEC-183). Without the log the console
  cannot tell whether a newer run superseded the report, so `GET
  /v1/console/reconciliations/{case}` answers `report: null` with
  `report_withheld: runs_log_unreadable` (and `runs_log_unreadable: true`), and the panel says
  the log cannot be read. The report is kept, not discarded: once the log is readable it is
  shown again, subject to the usual checks. A readable log behaves as before. No SQL or number
  changes. See `docs/console.md`.
- The percent-format check of `cosmos validate` (DEC-172) warns less on correct models
  (DEC-184). It ignores text in SQL comments (`-- ...` to the end of the line and
  `/* ... */`, where a `--` or `/*` inside a string literal starts no comment), and a 100
  that is a divisor, as in `{points} / 100 * {base}` or `{points} / 100.0`, which converts a
  percentage back to a fraction. A multiplication by 100 outside comments and strings still
  warns. A warning only; the numbers and the SQL do not change. See
  `docs/semantic-model.md#display-format`.
- Tests that compare a fixed timestamp with "today" use a frozen today (DEC-189), so `test` no
  longer goes red on some later date, as it did on every pull request on 2026-12-26 (#302).
  The `frozen_today` fixture in `tests/conftest.py` stops the clock the freshness, trust and
  health judgments read at 2026-12-24 12:00 UTC, and `tests/test_frozen_today_guard.py` fails
  a test that uses a fixed timestamp and reads the clock without it. Tests only; no SQL or
  number changes. See `CONTRIBUTING.md`.
- Tests prove that the evidence signature covers `check_freshness` (DEC-185, following
  DEC-178 and DEC-101): in `tests/test_evidence_check_freshness.py`, changing its `status`,
  `reason`, `checked_at` or a model's status, reason, `data_through` or `age_days`, rewriting a
  stale answer as fresh, removing the block, or adding one to an answer signed without it makes
  `cosmos verify` report the signature invalid. Tests only; no SQL or number changes.

### Fixed

- The console's Overview page says when the check runs log cannot be read (DEC-191,
  following DEC-183). Its Last check card used to say that no check had run yet; when
  `GET /v1/console/overview` answers `runs_log_unreadable: true`, it now says the log cannot
  be opened or has a malformed line, and how to fix it, in English and Portuguese. Console
  only; the API, the SQL and the numbers do not change. See `docs/console.md`.

## [0.9.0] - 2026-12-29

This release lets agents and console users tell whether the data behind an answer is current, lets metrics declare how they are displayed (currency, percent, number) and carries that through imports and exports, adds a per-caller query rate limit, and starts a working console with `cosmos serve --demo`. One change can affect existing setups: an anonymous server bound to `127.0.0.1` or `localhost` now answers only requests whose `Host` header is one of those two.

### Added

- The console's Query explorer shows a **Fresh** pill next to an answer that reads a model
  declaring `freshness` (DEC-181): the latest check's status for those models (yes, no,
  needs attention or unknown) from the evidence's `check_freshness` (DEC-178), so people get
  the same "is this current?" signal agents get from `data_freshness`. Hovering it gives each
  model's reason. A day withheld because a model's row filters need a user attribute stays
  withheld. Console only: the API, the SQL and the numbers do not change. See
  `docs/console.md#query-explorer`.
- Query evidence states the latest check's freshness of the models it reads (DEC-178). The
  evidence of an answer that reads a model declaring `freshness` carries `check_freshness`:
  the answer of `data_freshness` (DEC-129) restricted to those models, with `status` (`yes`,
  `no`, `warn` or `unknown`), `reason`, `checked_at` and per model `data_through` and
  `age_days`, so an agent sees in the answer itself whether the number comes from current
  data. A model whose row filters need a user attribute has its day and age withheld
  (`withheld: row_filters`), as in `data_freshness`; when no check has run, `status` is
  `unknown` with `reason: freshness_not_checked`. It reads the check runs log only: no extra
  query, and the SQL and numbers do not change. The per-caller `freshness` entry (DEC-64) is
  unchanged. See `docs/architecture.md#data-freshness-for-agents`.
- `cosmos validate` warns about a metric with `format: {type: percent}` whose expression
  already multiplies by 100 (DEC-172), such as `100.0 * {discounts} / {revenue}`: a percent
  format displays a fraction, so the metric would display 100 times too large. It reads a
  derived metric's `expr` and the `expr` of the measure a simple or cumulative metric
  aggregates or of a ratio's numerator; the console's draft validation warns too. A warning,
  not an error; the numbers and the SQL do not change. See
  `docs/semantic-model.md#display-format`.
- `cosmos import powerbi` reads a measure's `formatString` into the imported metric's display
  `format` (DEC-179, carrying DEC-162's formats in the imports). Integer (`0`, `#,0`), number
  (`#,0.00`, `0.0`), percent (`0%`, `0.0%`, `#,0.00%`) and currency formats are recognised;
  currency symbols map to an ISO 4217 code only where unambiguous (`R$` BRL, `€` EUR, `£` GBP,
  `$` USD, quoted, escaped or in a `[$R$-416]` locale tag, before or after the number). Any
  other `formatString` is a warning and sets no `format`; so is one on a Power BI measure
  imported as a Cosmos measure, which takes no format. Metadata only: the numbers and the SQL
  do not change. See "Display formats" in `docs/interoperability.md#importing-power-bi`.
- `cosmos export ossie` and `cosmos export dbt` write a metric's display `format` (DEC-180,
  second slice of carrying DEC-162's formats in the exports), with only the fields set. Ossie
  has no native field for it, so it goes in a `COSMOS_SEMANTIC` extension on the native metric
  (and stays in the root extension with the rest of the project); dbt has none either, so it
  is written as `config.meta.format`, beside the owner. `cosmos import ossie` and
  `cosmos import dbt` read it back, so a round trip keeps the format; without Ossie's root
  extension, a metric that comes back as a measure loses it with a warning, and a format that
  is not valid is skipped with a warning. Metadata only: the expressions, SQL and numbers do
  not change. See `docs/interoperability.md#exporting-ossie` and
  `docs/interoperability.md#exporting-dbt`.
- `cosmos export cube` writes a metric's display `format` (DEC-173, first slice of carrying
  DEC-162's formats in the exports). Each format becomes Cube's named measure format: `number`
  or `number_N`, `integer` as `number_0`, `percent` as `percent_N` (`percent_1` by default,
  the console's own; Cube's percent multiplies by 100, as Cosmos's fraction expects) and
  `currency` or `currency_N` with the measure's ISO 4217 `currency`. More than 6 decimals is
  written as `_6` with a warning. Metadata only: the measure SQL and numbers do not change.
  Cosmos has no Power BI export yet, so Power BI `formatString` is left for a later slice. See
  "Display formats" in `docs/interoperability.md#exporting-cube`.
- The MCP tool `data_freshness` and `GET /v1/freshness` (DEC-129), so an agent can tell whether
  the data behind an answer is current before quoting it. They read the freshness the latest
  `cosmos check` with a data source recorded and judge it as the console's Fresh badge does
  (DEC-116): per model that declares `freshness`, `status` (`yes`, `no`, `warn` or `unknown`),
  the badge's reason code, `checked_at`, `data_through` and `age_days`, with an overall
  `status` that is `unknown` when no check has run. No data source is queried. The same
  credentials as every other route are required; a model whose row filters need a user
  attribute has its day and age withheld, as on the Checks page, and a failed check's error
  detail is never returned. The MCP server now has twelve tools. See
  `docs/architecture.md#data-freshness-for-agents`.
- Display formats on metrics (DEC-162). A metric can declare
  `format: {type: currency, currency: BRL, decimals: 2}`, with `type` one of `number`,
  `integer`, `percent` (the value is a fraction) or `currency` (an ISO 4217 `currency`
  required), and optional `decimals` (0 to 10). Unknown types, codes that are not ISO 4217
  currencies and inconsistent fields are refused with a clear error. Query result columns, the
  evidence (`metrics[].format`), `GET /v1/members`, `GET /v1/explain/{name}`, the MCP tools
  `list_members` and `explain` and the console catalog state it when declared; the console's
  Explore page renders values with it through `Intl.NumberFormat`. Metadata only: the numbers,
  the generated SQL and, for metrics without a format, the model hash and the evidence do not
  change. See `docs/semantic-model.md#display-format`.
- Verified questions and reconciliation cases for the TPC-H demo (DEC-142). The TPC-H model
  (`examples/tpch/semantic/tpch.yml`, packaged for `cosmos init --demo tpch` and
  `cosmos serve --demo tpch`) declares six verified questions with their expected rows at the
  default scale factor 0.01: TPC-H Q1's pricing summary by return flag and line status, revenue
  and line count, discount rate and returned revenue on lines shipped through 1998-09-02, and
  Q14's promotion revenue share for September 1995. Agents get them as examples (MCP
  `verified_questions`), and `cosmos check` runs them. `examples/tpch/reconciliations.yml` adds
  three reconciliation cases (yearly revenue, orders by status, revenue by customer region), each
  with hand-written SQL that matches the governed metric. See `docs/quickstart.md`.
- The console's Fresh trust badge reads freshness from the latest `cosmos check` (DEC-116).
  It reads the freshness each check with a data source records in the runs log (DEC-90, see
  `docs/ci.md`), so the catalog still runs no data query. Per declared model, on today's date in
  the project's time zone: yes when the data recorded is within `max_age` today, no when it was
  stale at the check, needs attention when the check failed or the model changed since, and
  unknown with no record, with a record older than `max_age`, or with data that has aged past
  `max_age` since the check. A model skipped because its row filters need a user attribute says
  so. The badge is the worst of the declared models. Before, it was always unknown. Reasons in
  English and Portuguese. See `docs/console.md`.
- A per-caller rate limit on queries over REST and MCP (DEC-158). With
  `COSMOS_QUERY_RATE_LIMIT` set (`60/minute`; also `/second` and `/hour`; off by default),
  `cosmos serve` keeps a token bucket per caller (the subject of an API key or OIDC token, shared
  by REST and MCP, or the anonymous caller). Over the limit, `POST /v1/query`, the dimension
  values routes, `POST /v1/explain-change` and `POST /v1/replay/{query_id}` answer 429 with a
  `Retry-After` header, and the MCP tools `query`, `dimension_values`, `explain_change` and
  `replay` answer a `RateLimitError` with `retry_after_seconds`; every refusal is written to the
  audit log. Showing SQL and `cosmos replay` on the command line are not limited;
  reconciliation is bounded by `COSMOS_RECONCILE_MIN_INTERVAL`, not by this limit. An invalid
  value stops the server at startup. The 429 of `COSMOS_RECONCILE_MIN_INTERVAL` now
  carries `Retry-After` too. See [the architecture](docs/architecture.md#security).
- `cosmos serve --demo ecommerce|tpch` (DEC-140): a working console in one command. It runs `cosmos init --demo <name>` and `cosmos demo-data` into `./cosmos-demo`, then serves it in development mode (calls without credentials are accepted; when `COSMOS_OIDC_ISSUER` or `COSMOS_DEV_API_KEYS` is set, it warns and requires credentials, as `cosmos serve` does) on `127.0.0.1` only: any other `--host`, and `--model` or `--connections`, are refused before anything is written. A folder that holds that demo's files with the generated `connections.yml` is reused: nothing is written when its data file exists, and only the data is loaded when it does not. A folder without those files, holding the other demo or with an edited `connections.yml`, and a symbolic link at `cosmos-demo`, its `data/` or the data file, are refused without writing. The demo's data goes only into `cosmos-demo/data/<name>.duckdb`, whatever `COSMOS_DUCKDB_PATH` says. Without `--demo`, `cosmos serve` is unchanged except as below.

### Changed

- Live test sessions can write a short failure summary (DEC-186). With `COSMOS_LIVE_SUMMARY`
  set to a file path, pytest writes the failure and error counts per backend and the first 10
  failing or erroring test ids, each with the phase that failed and the first line of its
  error. Secrets and account identifiers are removed on a best-effort basis (credential-like
  environment variable values, tokens, keys, passwords, signed URL query strings, URI user
  information, email addresses, workspace hosts, home directories). The local runner can attach it to its `live`
  comment, so a failing Databricks or BigQuery run says which tests fail. Tests only; no SQL
  or number changes. See `CONTRIBUTING.md`.
- Agent team (DEC-171, DEC-174, amending [ADR 0019](docs/decisions/0019-autonomous-agent-team.md)): a
  `live` success on a pull request still counts after the branch takes in `main`, as long as the
  commits added since the tested commit change none of the SQL-generation files, `spec.py`,
  `ontology.py`, `engine.py`, the Databricks export or the dependency files.
  `scripts/live_still_valid.py <live-sha> <head-sha>` decides it, and the execute run merges such
  pull requests first. At most two pull requests wait for a live run at a time, oldest first, and
  the daily names them.
- Social media agent (DEC-177): a social pack brings its branch up to date with `main` and retries
  the merge in its own run, at most three times. An open pack whose date has passed is retargeted
  to the next free business day or closed with a comment, so no post is lost to a merge race.
- `cosmos serve --allow-anonymous` bound to `127.0.0.1` or `localhost` (and `serve --demo`) answers only requests whose `Host` header is `127.0.0.1` or `localhost`, on any port; others get 400. A web page can no longer reach the anonymous server through DNS rebinding. A server bound to another address, or with credentials required, accepts any `Host` as before.

### Fixed

- The console views that read the check runs log no longer fail with a 500 when a line of
  it is malformed (DEC-183, following DEC-175). `GET /v1/console/overview`,
  `/v1/console/runs`, `/v1/console/reconciliations/{case}`, `/v1/console/readiness` and
  `/v1/console/members/{id}` answer with `runs_log_unreadable: true` (`false` otherwise) and
  show no run, no latest result and no verified question, since the valid runs before the bad
  line may not be the latest; the onboarding checklist's checks step is `todo` with the code
  `runs_log_unreadable`, and the Health page says the log cannot be read. The file's path and
  contents are never shown, and the server log names only the error type. See
  `docs/console.md`.
- `image.yml` passes the version input and the tag name to the shell through `env:` instead of
  expanding them inline, and runs one image build per version at a time (DEC-176). This closes
  a script-injection pattern in the workflow that publishes the Marketplace image.
- A malformed line in the check runs log (`COSMOS_RUNS_LOG`) no longer fails freshness (DEC-175). When a line is not valid JSON, not an object, or a check record of the wrong shape (for example `freshness` that is not a list of objects), `GET /v1/freshness` and the MCP tool `data_freshness` answer `status: unknown` with `reason: runs_log_unreadable` instead of an error, and the console catalog no longer fails: its Fresh and Reconciled badges (and Verified, when no cases file is set) are `unknown` with the reason `runs_log_unreadable`, and members' health is `unchecked` with the same reason, as `explain` already showed. One bad line makes the whole log unreadable rather than being skipped, so an older check is never presented as the latest. Neither the file's path nor its contents appear in a response or in the server log, which names only the error type.
- The Azure image builds the console in its own Node stage. Image 0.8.0, the first built by the `image` workflow, had no console: `/console` answered "The console is not built in this installation", because the build output is git-ignored and the earlier, locally built image had picked it up from the build machine. The `.dockerignore` now keeps any local build out, and the workflow's smoke test also checks `/console/`. The 0.8.0 tag was republished with the console.
- The `image` workflow on a release tag (DEC-168). Its run on the `v0.8.0` tag failed at the push with `denied: permission_denied: write_package`: the GHCR package, first pushed by hand, did not yet give this repository write access; a manual run of the same commit passed once it did. The workflow now builds the image, smoke-tests it and pushes it only if the test passes, so a failed run never replaces the versioned image a Marketplace package pins, and a refused push ends with an error that names the package setting to fix.
- Azure Marketplace package (1.2.1): every password and connection string box in the deployment wizard asks for confirmation, and the number of databases reaches the template as its own parameter, `dataSourceCount` (`'1'` to `'5'`), instead of inside `dataSources`. Certification of package 1.2.0 failed on the arm-ttk tests "Credential Confirmation Should Not Be Hidden" and "Allowed Values Should Actually Be Allowed"; both now pass locally. The Key Vault, managed identity and Log Analytics API versions are under two years old, as arm-ttk asks.

## [0.8.0] - 2026-12-22

This release lets the Azure Marketplace deployment connect several of your own databases at once, of seven types, each by host and login or by the connection string you already have (JDBC, ADO.NET or native). The Azure image now ships those drivers, and is published to GHCR by a workflow on every release tag. It is the engine and image behind Marketplace package 1.2.0. Deployments of package 1.1.0 keep working.

### Added

- Azure Marketplace: several databases in one deployment, each by host and login or by
  connection string (#271). The wizard's Data source step now offers **My databases**: up to
  five databases of any of PostgreSQL, Azure SQL Database / SQL Server, MySQL / MariaDB, Oracle,
  Snowflake, Databricks and Trino, the first one being the default source. A connection string
  can be a JDBC URL (`jdbc:postgresql://`, `jdbc:sqlserver://`, `jdbc:mysql://`,
  `jdbc:oracle:thin:@`, `jdbc:snowflake://`, `jdbc:databricks://`, `jdbc:trino://`), the ADO.NET
  string the Azure portal shows, or the native URI; `cosmos_semantic.connection_strings` turns
  it into the driver's settings, reads only the properties it knows and refuses any other by
  name, and keeps TLS on unless the string turns it off. Each password and connection string is
  a Key Vault secret read through a Key Vault reference; the container's start-up
  (`cosmos_semantic.azure_runtime`) keeps them in the environment only. The Azure image now
  ships the MySQL, Oracle, Snowflake, Databricks and Trino drivers (1.2 GB, from 0.7 GB).
  Deployments of package 1.1.0 (one database, `dataSourceMode=customer`) keep working.
- An `image` workflow builds and publishes the Azure image to GHCR on every release tag.

## [0.7.1] - 2026-12-21

Not published: this version was never tagged or released to PyPI; its changes shipped in 0.8.0.

This patch release fixes a wrong number: `cosmos import dbt` imported a measure with `non_additive_dimension`, such as a balance or a snapshot, as a plain `sum` with no warning; it now skips that measure and the metrics built on it, and names them in a warning. If you imported a dbt project that has such measures, upgrade to 0.8.0 and run the import again. It also adds a `row_filter_gap` line to `explain_change` and `cosmos explain-change`, for the share of a change that a row filter keeps out of a split.

### Added

- `explain_change` accounts for the share a row filter does not reach (DEC-119). When the
  caller's row filters restrict the split and not the periods' totals (a `customers` row filter
  with a split by `customers.region`), each split gets a `row_filter_gap` line: each total minus
  the sum of the split's values, so the split and that line add up to the totals and the change.
  `checks.contributions.row_filter_gap` records it and a `row_filter_gap:` caveat says why,
  naming the caller's own row filters by name, never a filter's text. Ratios and averages get
  the line too, without rate and mix effects. `contributions_sum_to_total` still checks the
  split's values alone. `cosmos explain-change` prints it as a row of each table and CSV.
  Without a gap the answer is unchanged; numbers, SQL and `sql_hash` are unchanged.

### Fixed

- `cosmos import dbt` no longer imports a measure with `non_additive_dimension` (a balance or a
  snapshot, which MetricFlow reads at one end of that dimension) as a plain `sum`, which gave a
  wrong number with no warning. The measure, or a latest-spec simple metric with it, is skipped
  with a warning that names it and its non-additive dimension, together with every metric built
  on it (simple, ratio, derived, cumulative); Cosmos does not compute non-additive measures yet.
  Imports without `non_additive_dimension` are unchanged (DEC-155).

## [0.7.0] - 2026-12-21

This release changes the license: from 0.7.0, Cosmos Semantic is source-available under the Business Source License 1.1 (ADR 0020); non-commercial production use stays free, commercial production use needs a license (for example through the Azure Marketplace offer), and 0.1.0 to 0.6.0 remain Apache 2.0. It adds threshold alerts on metrics in `cosmos check`, delivered by webhook or email; signed evidence and `cosmos verify`; CSV answers from the REST API for Excel and Power Query; stale data in `cosmos check`; Ready for agents with verified questions; MCP prompts; `cosmos diff` and `cosmos explain-change`; and Power BI dynamic row-level security as row filters. The console gains sign-in through the identity provider, trust badges, "Why this number?", "Why did this change?", Test the connection, a Create my model draft, a "View as" preview, CSV downloads and a guided tour on either bundled demo. `cosmos check` now evaluates alerts by default (in `warn` mode; `--alerts off` turns them off), console sign-in requires an audience, alerts refuse personal data more thoroughly, and Oracle no longer rejects a request grouped by a time dimension reached through a bridge.

### Changed

- **License:** from this version, Cosmos Semantic is source-available under the Business Source License
  1.1, like CosmosProof (ADR 0020). Non-production use and non-commercial production use stay free;
  commercial production use needs a license, for example through the Azure Marketplace offer. Each
  version becomes Apache 2.0 four years after its release. Versions 0.1.0 to 0.6.0 remain Apache 2.0.
- The check for row filters that reach only part of an answer
  (`policies.row_filters_partially_applied`) fails closed when the compiled SQL is nested too
  deeply for the SQL parser (`RecursionError`) or the parser raises `ValueError`: every
  requested metric is listed, as for SQL that cannot be parsed. Before, such an error escaped
  from the evidence. Numbers, SQL and `sql_hash` are unchanged. From the security review of
  #216.
- The same check follows the CTEs behind each metric with an iterative walk instead of a
  recursive one, so a chain of CTEs of any length cannot exhaust the stack, and a CTE read by
  several others is followed once. Numbers, SQL and `sql_hash` are unchanged. From the
  security review of #251.
- `cosmos validate --connections` refuses a connections file with a data source of no known
  `type` (as `cosmos check` does), or a `default:` that names no data source, with an error
  naming the source, never the value written. Before, such a source was skipped and its
  alerts were read as standard SQL without a word. Tests now also cover an explicit `default:`
  and an alert whose metric spans two data sources (read as standard SQL, fail closed), from
  the semantic review of #245.
- Every command refuses a connections file whose `default:` names no data source when it
  loads the file, with an error that lists the sources and never the value written (it reads
  the file after environment variables are expanded). Before, only `cosmos validate
  --connections` refused it; the others failed later, at the first query, or with a
  `KeyError`. An empty `default:` is refused too, as `cosmos validate` refuses it.
  `cosmos reference` and `cosmos demo-data` now print an error in a connections file (this
  one, or an unset environment variable) as `error: ...` instead of a traceback. From the
  semantic review of #248.
- Docs: notes from earlier reviews on a whitespace-only `COSMOS_OIDC_AUDIENCE` (#201),
  `row_filters_partially_applied` with `metric_filters` (#216), subqueries and session
  functions in rules exported to Cube and dbt (#217), and the full values in verified
  questions' `--github` annotations (#198).


- `cosmos import powerbi` lists the row-level security warnings first, before the DAX and
  translation warnings, so the security-relevant ones are not lost among them (DEC-118 review
  notes). When a table has more paths to the role's table than the search follows (20), the
  warning listing them says the search stopped there. The set of warnings and the imported
  model are unchanged.
- Console sign-in requires an audience (DEC-112): `cosmos serve` refuses to start when
  `COSMOS_OIDC_CONSOLE_CLIENT_ID` is set and `COSMOS_OIDC_AUDIENCE` is not, with a message
  saying why. Without an audience the server accepts any token the issuer signs, including one
  issued for another application of the same tenant, and console sign-in (DEC-99) makes such a
  token one click away. With OIDC but without console sign-in, an issuer without an audience
  is still allowed: `cosmos check` and the server's startup log warn that any token the issuer
  signs is accepted. Token verification is otherwise unchanged. See `docs/console.md`.

### Added

- Start without a database on either bundled demo, with a five-step guided tour (DEC-111, first
  slice). `cosmos init --demo tpch` writes the TPC-H model (shipped in the package, identical to
  `examples/tpch/semantic/tpch.yml`) and a `connections.yml` for `data/tpch.duckdb`;
  `--demo ecommerce` stays the default. `cosmos demo-data --demo tpch [--scale-factor 0.01]`
  fills a `duckdb` data source with the data of DuckDB's `tpch` extension (downloaded once, so
  the first run needs network access). It marks each table it creates with a table comment and
  replaces only those on a later run; any other table or view of a TPC-H name (`orders`,
  `customer`, `lineitem`, ...), even one whose columns use the TPC-H prefixes, is refused with
  an error naming it, before the extension is loaded, unless `--force` is passed. The console's
  Get started page opens with a guided tour: pick a metric in the Catalog, ask in the Query
  explorer, open "Why this number?", connect an AI agent, review Checks. Each step is ticked
  from `GET /v1/console/onboarding` where the server knows (audited answers, agent answers over
  MCP, check runs), otherwise from what this browser has seen; the
  tour can be hidden, and its memory (step names and yes or no only) stays in the browser's
  `localStorage`. While the data source is missing or a demo file, the tour points at both
  demos. The onboarding checklist now also treats `tpch.duckdb` as demo data. No new endpoint;
  strings in English and Portuguese. Not yet: a demo choice inside the console itself.
- Email delivery of threshold alerts in `cosmos check` (DEC-110, second slice). `--alerts-email
  TO[,TO...]` (or `COSMOS_ALERTS_EMAIL`) sends one plain-text email over SMTP when at least one
  alert fires, with the firing alerts, their values per period, their `result_hash` and the
  webhook's JSON payload; the subject names the number of firing alerts and the project. The
  server comes from `--alerts-smtp-host`, `--alerts-smtp-port`, `--alerts-smtp-from`,
  `--alerts-smtp-user` and `--alerts-smtp-security starttls|tls` (or `COSMOS_SMTP_HOST`,
  `COSMOS_SMTP_PORT`, `COSMOS_SMTP_FROM`, `COSMOS_SMTP_USER`, `COSMOS_SMTP_SECURITY`), and the
  password from `COSMOS_SMTP_PASSWORD` only, never an option. STARTTLS (no fallback to
  plaintext) or implicit TLS is required, with the certificate verified; plaintext only to
  localhost with `--alerts-email-allow-local-plaintext`. A 10-second timeout; recipients and
  sender must be plain addresses. The terminal and the runs log (`alerts_email`) show the
  server and the number of recipients only, never an address, the user or the password, and a
  failed delivery is a warning with the SMTP code or the error type that never changes the exit
  code. Standard library only. Alerts still notify and never act.
- **View as** in the console, for admins (DEC-109, first slice): pick a user from the audit
  log, or enter claims for the declared `user_context` fields, and a channel (a person, or an
  AI agent through MCP), then see the row filters and personal-data rules that apply to them and
  run requests as they would. View as only narrows: the admin's own row filters apply as well,
  so it never shows more than the admin may see. Every answer's evidence and audit record carry
  `view_as` (who viewed, as what, and the hash of the derived model) and a caveat; such an
  answer does not replay, is marked in the Answers view and is counted apart in usage. New
  endpoints `GET /v1/console/view-as`, `POST /v1/console/view-as/policies` and
  `POST /v1/console/view-as/query`, admins only. See [View as](docs/console.md#view-as).
- `cosmos export databricks` writes ratio and derived metrics with `MEASURE()` in metric view
  YAML 1.1 (DEC-117): `CAST(MEASURE(`revenue`) AS DOUBLE) / NULLIF(MEASURE(`order_count`), 0)`
  and `MEASURE(`revenue`) - MEASURE(`discounts`)` instead of their measures' aggregates inline,
  each metric after the measures it refers to and every name quoted. `cosmos import databricks`
  reads the cast numerator and `NULLIF(..., 0)` denominator back as a plain division (real and
  null on zero in Cosmos), so a model's ratio and derived metrics survive an export and import
  round trip with the same definitions and numbers; after it the e-commerce example answers 5
  more reference queries (R11, R12, A05, A85, A87). A ratio with a filter, and every metric with
  `--yaml-version 0.1` (unchanged), are still written inline.
- Threshold alerts on metrics in `cosmos check` (DEC-110, first slice). A model declares
  `alerts` (name, metric, time dimension, `grain` day, week or month, optional `filters`,
  `below` or `above` a number, `for` N consecutive periods, optional owner and description),
  validated by the JSON Schema and `cosmos validate`. With a data source, `cosmos check` asks
  for the metric over the last N complete periods before `as_of` through the planner, with
  `fill_periods`, and reports each alert with its values per period and the answer's evidence
  hashes; an alert fires when every period is strictly below (or above) the threshold, and a
  period with no value does not count. An alert whose time dimension or filters reference a
  dimension with a `sensitivity` is refused (`cosmos validate`, drafts and `cosmos check`). `--alerts warn` (the default) only reports, `--alerts
  fail` fails the check, `--alerts off` skips them. `--alerts-webhook` (or
  `COSMOS_ALERTS_WEBHOOK`) POSTs the firing alerts as JSON: https only (http to localhost with
  `--alerts-webhook-allow-local-http`), no redirect followed, a 10-second timeout, the URL
  never printed or recorded beyond its host, and a failed delivery is a warning that never
  changes the exit code; the request honours `HTTP(S)_PROXY` and `NO_PROXY`. The runs log
  keeps no metric value, but the terminal, and so a CI job log, shows the values: the docs say
  to run alerts where the logs are private and to keep the webhook secret away from fork
  pull requests. Alerts notify and never act. The example model has two alerts.
- `cosmos verify answer.csv --evidence answer-evidence.json --public-key key.pub` checks a CSV
  answer, such as the console's **Download CSV**, against its signed evidence (DEC-115, after
  DEC-101): it checks the signature, reads the CSV back to the values the server hashed (byte
  order mark, RFC 4180, member or column names in the header, the formula guard taken off, each
  column read as the types its cells allow, its declared type first) and recomputes
  `result_hash`. An edited cell, another header or an extra row fails (exit 1); a CSV with fewer
  rows than signed, such as one cut at the row limit, is not verified (exit 3); and so is a
  mismatch the CSV cannot settle, with the column and the reason named: empty cells that may be
  a NaN or an infinity (which the server hashes, as the docs now state for JSON too), empty
  cells that may be null or empty text, quoted text that may or may not carry the guard, and
  integers of 2^53 or more that the browser rounds, and a `0` that may be a -0.0. Only the
  spellings the console (and the server's CSV, DEC-113) writes are read as numbers and booleans;
  a cell over 64 characters is read as text only, and the combinations tried are bounded (most
  likely first, at most 1,024 and 20 million cells hashed), the rest making a mismatch exit 3.
  The docs state that exit 3 can hide an edit, and what a match does not prove.

- `POST /v1/query` answers as CSV with `Accept: text/csv` (DEC-113), for Excel and Power Query:
  UTF-8 with a byte order mark, RFC 4180 quoting and the formula guard of the console's CSV
  download (DEC-94), now also on the server in `cosmos_semantic.csv_export`, with a test that
  runs both implementations on the same rows. The evidence comes in the headers
  `X-Cosmos-Query-Id`, `X-Cosmos-Sql-Hash` and `X-Cosmos-Result-Hash`, plus
  `X-Cosmos-Truncated: true` when the row limit cut the answer. The values come from the same
  call as the JSON answer, so row filters and personal-data rules apply unchanged. JSON stays
  the default, and errors stay JSON. The quickstart has a Power Query example.
- Stale data in `cosmos check` and on the console Checks page (DEC-90). With a data source,
  `cosmos check` checks each model that declares `freshness` with the query an answer's evidence
  already runs (DEC-64): it prints and records `data_through`, its age and whether it is stale.
  A stale model, or one whose freshness cannot be checked, fails the check; `--freshness warn`
  only reports it, `--freshness off` skips it, and `--freshness fail|warn` alone opens the data
  source for freshness only. `--github` annotates a stale model on its time dimension. A model
  whose row filters need a user attribute is skipped. `GET /v1/console/overview` adds
  `freshness`, the latest measurement per model, and each run summary counts them; the Checks
  page lists them next to the reconciliations, and withholds the day of a model whose freshness
  depends on the user. See [Stale data](docs/ci.md#stale-data).
  **This changes existing CI jobs:** a `cosmos check --cases` or `--run-questions` job against
  a data source now measures freshness and, by default, fails on stale data; add
  `--freshness warn` or `--freshness off` to keep the previous exit code. Under `fail`, a model
  with no row left after its row filters counts as `error` and fails the run too. A personal
  or sensitive time dimension is skipped (`reason: sensitive`), and a model refused for another
  reason, such as a row filter on an undeclared `$user` field, is an error
  (`reason: model_error`). Only console admins see a freshness entry's `detail`.
- `cosmos export cube` and `cosmos export dbt` export metrics whose filter reads a `predicate`
  business rule (DEC-93, first slice); until now they were refused as "not exported yet". The
  filter carries the rule's **current version**, expanded through its `applies_to` binding, with
  each input and the whole rule in parentheses: in Cube over the cube's columns, in dbt with each
  input as the `Dimension()` it is bound to (a time input as `.grain('day')`, only where every
  use is `>=` or `<` against a date at midnight, which MetricFlow's day truncation cannot
  change). The Cube export also writes each such rule as a segment of the metric's cube, which
  `cosmos import cube` reads back as the rule; segments of the same name and SQL on several
  cubes now import as one rule with a binding per cube. A warning names each exported rule and
  says its `history` is not carried (Cube and MetricFlow apply the current version to every
  date, Cosmos the one in effect on `rules_as_of`), that its PostgreSQL-syntax logic is passed
  to the database as written, when it reads the clock, that it follows the database's, and,
  when its current version starts after today, that today's Cosmos answers still use the
  earlier version. `classification` and `derived` rules, and in dbt inputs bound to a column
  that is not a dimension or logic that reads a column directly, stay refused. Round trips of the example's `active_customer` and two rules on
  `orders` return the original's numbers. See
  [Exporting Cube](docs/interoperability.md#exporting-cube) and
  [Exporting dbt](docs/interoperability.md#exporting-dbt).
- Row filters that reach only part of an answer are reported (DEC-100). In a request over
  several facts, such as `smb_revenue` (whose filter joins `customers`) with `paid_value`, the
  `customers.by_region` filter restricts the orders part and not the payments part. The
  evidence now carries `policies.row_filters_partially_applied`: each row filter the query
  applies to the facts of some requested metrics and not others, with `model`, `name`,
  `user_fields` (as `policies.row_filters` already shows them), `metrics_not_restricted` and
  `models_not_restricted`, and a `row_filter_partially_applied:` caveat. A derived metric over
  two models is listed when the filter reaches only one. Reach is decided per aggregation CTE,
  not per model: with `smb_revenue`, `revenue_prev_month` (an earlier-month CTE) and
  `active_customers_30d` (a facts CTE) are listed, while plain `revenue` is not. It is read
  from the planner's per-CTE trace and the compiled SQL; a metric whose CTEs cannot be
  identified is listed. Numbers, SQL and `sql_hash` are unchanged. See `docs/architecture.md`.
- Console: **Create my model**, first slice (DEC-108, ADR 0018 phase 2). Admins choose
  tables of a data source the server is already connected to; the server drafts a model with
  `cosmos bootstrap`, checks it with `cosmos validate`, and the page shows the result (keys,
  joins, personal data to review) and offers it as a versioned file to download. The draft is
  written nowhere, so it is never live until it is published through review. New endpoints
  `GET /v1/console/model-drafts/catalog` (table names and column counts only) and
  `POST /v1/console/model-drafts`, admins only, one draft at a time, at most 30 tables; no
  credential is typed or shown and no column value is returned. Publishing as a pull request,
  the model map preview, the names and descriptions form and the Power BI, dbt and Databricks
  imports come in later slices. See [Create my model](docs/console.md#create-my-model).
- Signed evidence (DEC-101, first slice). With `COSMOS_EVIDENCE_SIGNING_KEY` set to an Ed25519
  private key in PEM, every `query` answer's evidence carries `signature` (`alg`, `key_id`,
  `value`) over the canonical JSON of the envelope, `result.hash` included. `key_id` is
  `COSMOS_EVIDENCE_KEY_ID`, or `ed25519:` and the first 16 hex digits of the SHA-256 of the raw
  public key. New command `cosmos verify answer.json --public-key key.pub` checks the signature
  offline and recomputes the result hash from the rows, with no data source; it reads an API,
  MCP or `cosmos query --json` answer, or the console's evidence download (whose missing rows it
  reports). Exit code 0 valid, 1 invalid or unsigned, 2 unreadable, 3 signature valid but
  rows NOT verified (none, or not all of them, in the file; or a mismatch on rows with nulls,
  which may stand for a NaN or infinity JSON cannot carry). The public key must be obtained
  out of band: `verify` does not compare it with `key_id`. The key comes from the
  environment only and is never logged, returned or shown in an error; an unusable key stops
  the server at startup. Without the variable, answers are unchanged. Signing uses
  `cryptography`, which the `server` extra already installs. See
  [Signed evidence](docs/architecture.md#signed-evidence).
- Console: "Why this number?" on the query explorer (DEC-106). Under an answer, the evidence
  envelope the page already received is drawn as a chain: metric, measures, tables, business
  rules with the version used, the row filters that restricted it (the caller's own, with their
  claim values, and the caller's filters the answer does not read), the SQL fingerprint, and
  freshness and caveats when present. "Compare with the previous period" opens "Why did this
  change?" prefilled with the same metric, filters and split, the answer's period as `after` and
  the period of equal length just before it as `before`, and the answer's `as_of` and
  `rules_as_of`; the existing `POST /v1/explain-change` computes both when the analyst runs it.
  The period is read only where it is exactly whole days: `>=` and `<` on the time dimension,
  or any bound on its `__day` grain; other shapes and grains are refused with the reason. No
  new endpoint, and the browser computes no number. When the caller's row filter reached the answer only through a
  dimension, the card warns that the comparison's period values may not apply it. See
  [Why this number?](docs/console.md#why-this-number).
- Console: **Test the connection** and configuration files on Get started, Connect an agent
  (DEC-107). The button asks a sample question over MCP (the model's first verified question,
  else its first metric) and shows the answer with its evidence; the browser opens an MCP
  session on `/mcp/` with the signed-in user's own credential and calls only the read-only
  tools `verified_questions`, `list_members` and `query`, so row filters, agent policies and
  the audit (`mcp` channel) apply as for any agent, and no new endpoint is added. The page also
  downloads `.mcp.json` (Claude Code), `.vscode/mcp.json` (VS Code) and `.cursor/mcp.json`
  (Cursor) for this server's MCP address, with a `${COSMOS_API_KEY}` placeholder (or VS Code's
  prompt) in place of any credential. With `COSMOS_CORS_ORIGINS` set, the server now also
  allows the `Mcp-Session-Id` and `Mcp-Protocol-Version` headers and `DELETE`, and exposes
  `Mcp-Session-Id`, so the console's dev server can run the test. See
  [docs/console.md](docs/console.md#get-started) and
  [Connect agents](docs/connect-agents.md#configuration-files).
- Share-of-total metrics (DEC-79, first slice). A `ratio` metric may declare
  `denominator_over: all`: its denominator is computed without the request's grouping
  dimensions, so "each region's share of revenue" is one governed metric. The request's
  filters, the metric's filter and the row filters apply to both sides: the denominator joins
  the models the request's dimensions reach, without grouping by them, so a user restricted to a
  region gets shares of what they can see (a row filter on a model the request does not
  reach applies to neither side, as for any metric, and the evidence says so). The planner adds one CTE per model
  (`<model>_agg_total`, one row) CROSS JOINed to the result, with the ratio's division; ratios
  without the option keep byte-identical SQL and `sql_hash` (the pinned SQL of every reference
  request is unchanged). The evidence gives the share's `denominator_over` with the dimensions
  its denominator ignores, and a caveat. The example adds `revenue_share`. The first slice reads
  measures, simple metrics and ratios, and refuses with the reason a share inside another
  metric, a share requested with `metric_filters`, `fill_periods`, cumulative metrics or offsets,
  and a share by a dimension behind a one-to-many bridge; `explain_change` refuses shares, the
  Cube, dbt and Databricks exports do not carry them yet, and the Ossie export keeps them only
  in the Cosmos extension. Reference cases A90 to A95 and a
  randomized cross-database draw of shares. See
  [share of the total](docs/semantic-model.md#share-of-the-total).
- `explain_change` explains ratios and averages (DEC-84). A ratio metric of `sum` or `count`
  measures of one model, and an `avg` measure whose model declares the `sum` and `count` of its
  expression, are split by each dimension's values from ordinary governed queries of the metric,
  its numerator and its denominator (no planner change). Each value's contribution (the change
  of its part of the metric, numerator over the period's whole denominator) gets `effects`: a
  `rate` effect (its own ratio moved) and a `mix` effect (its share of the denominator moved),
  the midpoint shift-share, which add up to the contribution exactly; a value present in one
  period only is all mix. The answer adds `decomposition` (numerator, denominator, method) and
  each dimension's total effects; `contributions_sum_to_total` applies as before. The MCP tool,
  `POST /v1/explain-change` and `cosmos explain-change` (new `rate` and `mix` columns, and
  `rate_effect,mix_effect` in the CSV) return them; additive answers are unchanged. Distinct
  counts, ratios with a filter of their own or across models, and averages with a metric filter
  are still refused with the reason. See
  [contribution analysis](docs/architecture.md#contribution-analysis).
- Azure Marketplace: connect your own database in the deployment wizard. A new "Data source"
  step in `deploy/azure/createUiDefinition.json` keeps the e-commerce demo as the default, or
  takes a PostgreSQL or Azure SQL Database / SQL Server host, port, database, user, password
  and optional schema. `main.bicep` stores the password as the `data-source-password` secret
  in the deployment's Key Vault and hands it to the container only through a Container Apps
  Key Vault reference (the user-assigned identity) and a `secretRef`; the other fields are
  plain `COSMOS_DATA_SOURCE_*` variables, and with the demo choice nothing is added. Your own
  database requires Microsoft Entra ID: the wizard needs the Identity step's issuer and
  audience, and the container refuses to start without `COSMOS_OIDC_ISSUER` and
  `COSMOS_OIDC_AUDIENCE` and never runs anonymously with it. The connection is encrypted
  (`sslmode=require` for PostgreSQL, `encryption=require` for SQL Server; explicit opt-outs
  `COSMOS_DATA_SOURCE_SSLMODE` and `COSMOS_DATA_SOURCE_ENCRYPTION`), and host, port and schema
  are validated at start-up.
  `entrypoint.sh` then writes a `connections.yml` that names `${COSMOS_DATA_SOURCE_URI}`
  (built in memory, never on disk) and an empty starter model to `/tmp/cosmos-semantic`, and
  prints the `cosmos bootstrap` command to draft a model; the console's overview says when the
  model is empty. The image now includes the `postgres` and `sqlserver` drivers. See
  `deploy/azure/README.md`, including how to rotate the password.
- Connector errors never show a data source's secrets: when a driver error from connecting or
  querying would contain the password in the URI (as written or decoded) or a password or token
  option, it is raised as a `ConnectorError` with the secret replaced by `***` and without the
  original exception chained. The PostgreSQL and SQL Server drivers were checked not to include
  it today.
- Ready for agents and verified questions (DEC-104, first slice). A model can declare
  `verified_questions`: a question tied to the request that answers it, with optional user
  context and optional expected rows (`expect`). `cosmos validate` and `cosmos check` plan each
  one as an agent asks it (a duplicate id, an invalid request, an unknown member or personal
  data is an error), and `cosmos check --run-questions` (or with `--cases`) runs them on the
  data source and compares the rows; each run records them under `verified_questions`, and a
  failing one fails the run. Agents get them as examples from the new MCP tool
  `verified_questions`, which leaves out questions an agent cannot ask. The console's new "Ready for agents" view (`GET
  /v1/console/readiness`) scores each metric on five computed checks (description, owner,
  synonyms, personal-data classification by a heuristic on names, example questions), says how
  to fix each gap, lists the verified questions with their latest check, and marks the model
  "approved for agents" only when every metric passes every check and every verified question
  has `expect` and passed its latest run on the current model. The runs log keeps no value of
  a question's answer; the values that differ appear only in `cosmos check`'s output. The e-commerce example has three verified questions, and the
  console demo now uses the data `cosmos demo-data` loads by default (seed 42). See
  [docs/semantic-model.md](docs/semantic-model.md#verified-questions).
- `cosmos import powerbi` imports dynamic row-level security as row filters (DEC-89, first
  slice). Until now every role was skipped with a warning, so an imported model returned every
  row to every user. When the model has a single `read` role, each of its table filters of the
  exact form `T[c] = USERPRINCIPALNAME()` (or `USERNAME()`) becomes `{c} = $user.email` on `T`
  and `{t.c} = $user.email` on every model with a direct many-to-one join to `T` (Power BI
  restricts the facts through the relationship; a Cosmos row filter applies only when its model
  takes part in the query). The column `c` becomes a dimension with `sensitivity: personal`
  (hidden or not), so agents cannot group by the raw emails. `email` is declared in `user_context` as a required claim, so a
  caller without it is denied; `--rls-claim` names another claim. Several roles, static roles,
  `LOOKUPVALUE`, other functions and operators stay warnings that name the condition skipped,
  as do tables more than one relationship away and relationships Power BI may carry the filter
  across further. Checked against hand-written SQL on every available database. See
  [docs/interoperability.md](docs/interoperability.md#row-level-security).
- Power BI row-level security through more than one relationship (DEC-118, second slice of
  DEC-89). `cosmos import powerbi` now also filters the tables that reach the role's table
  through a chain of many-to-one relationships (`order_lines -> orders -> sellers`), which the
  first slice left unrestricted with a warning: each gets `{sellers.email} = $user.email`, and
  the engine adds the joins, so every user sees the rows Power BI shows them. A table that
  reaches the role's table through more than one path is filtered through the shortest, the one
  Cosmos joins, with a warning naming the paths; two paths of the same length are reported as
  an ambiguous join path, which `cosmos validate` refuses and queries fail on. The unqualified
  form `[c] = USERPRINCIPALNAME()` is translated too, and a role without `modelPermission` is
  read as `read` with a warning naming it. Several roles and many-to-many, one-to-one and
  bidirectional security paths stay warnings. Checked against hand-written SQL over two hops on
  every available database.
- Console: trust badges per metric and measure in the catalog (DEC-105): verified (a
  reconciliation case with hand-written SQL covers it), reconciled (the latest result of every
  covering case matched; attention when a covering case was skipped or never ran, when older
  than `health.max_age` or when recorded under another model hash),
  fresh (which models it reads declare `freshness`; always unknown in the catalog, which runs no
  query), owned, and changed recently (a business rule it reads has a version that took effect
  in the last 30 days or takes effect later). Each badge says why in its tooltip and on the
  member page, in English and Portuguese; missing data is shown as unknown, never as a pass.
  Read-only, from the model, the declared cases and the check runs: `trust` on metric and
  measure rows of `GET /v1/console/catalog` and on `GET /v1/console/members/{id}`. See
  [docs/console.md](docs/console.md#trust-badges).
- `cosmos import databricks`, second slice (DEC-86): an aggregate over an expression of the
  view's own columns (`SUM(quantity * unit_price)`, `SUM(CASE WHEN status = 'completed' THEN
  amount END)`) becomes a measure with that `expr`, and `MEASURE(a) / MEASURE(b)` a ratio
  metric, other arithmetic of `MEASURE()` references and numbers a derived metric (in any order
  in the view, a label from `display_name`). Expressions are translated only when they mean the
  same on every database: columns, numbers, strings, `+ - *`, `CASE`, `IF`, `COALESCE`, `ABS`,
  and comparisons, `IN`, `IS NULL`, `AND`, `OR`, `NOT` as conditions; division, casts and other
  functions inside an aggregate, window measures, `FILTER` clauses, joined tables' columns and
  inline arithmetic of aggregates stay skipped with a warning that names them. The e-commerce
  export now reads back with `item_revenue` and `completed_revenue`, and a test checks the
  imported measures and metrics against hand-written SQL on data with NULLs and a zero
  denominator. See [docs/interoperability.md](docs/interoperability.md#importing-databricks-metric-views).
- Console: "Why did this change?" on the Explore page (DEC-88). A second view of the query
  explorer (`/console/explore/?view=change`) compares a metric between two periods and splits
  the change by one to three dimensions, through the existing `POST /v1/explain-change` with the
  console's credential, so the caller's row filters and policies apply and the four queries are
  audited. It shows each period's value and the change, the `contributions_sum_to_total` check
  per dimension, a table per dimension ranked by contribution with each value's share of the
  change and an "Other" row for the values past the limit, and links to the audited answer of
  each of the four `query_id`s, where it can be reproduced. The endpoint's numbers are shown
  unchanged; the console only formats them. Strings in English and Portuguese. See
  [docs/console.md](docs/console.md#why-did-this-change).
- MCP prompts, ready-made workflows for agent users (DEC-102). The MCP server lists three
  prompts, shown as slash commands by Claude Desktop and VS Code: `why_did_it_change(metric,
  before, after)` (`explain_change`, then the evidence), `explain_a_number(metric)` (`explain`,
  `show_sql`, naming the time dimension a metric with an offset or a window needs, then the
  caveats) and `kpi_review(period)` (the governed metrics against the previous period,
  filtered on the time dimension's `__day` like `explain_change`, with the `1 month`,
  `3 months` or `12 months` offset metrics where they exist, and each one's owner). Periods are
  `2026-10`, `2026-Q3`, `2026` or `2026-10-01..2026-10-15`; `before` must end before `after`
  starts, and periods of different lengths are flagged. Prompts are text templates: they
  carry no data, query nothing and grant nothing, and need the same credential as the tools.
  An argument longer than 200 characters, a name that is not a metric of the model, a period in
  another format, an unknown prompt or a missing argument is refused with an invalid-params
  error. See [docs/connect-agents.md](docs/connect-agents.md#ready-made-prompts).
- Console: sign in with your organization (DEC-99, first slice). When the server uses OIDC and
  `COSMOS_OIDC_CONSOLE_CLIENT_ID` names a public client registered at the provider, the sign-in
  dialog offers "Sign in with your organization": the authorization code flow with PKCE (S256)
  from the browser, with the issuer from `/.well-known/oauth-protected-resource` and the
  endpoints from its discovery document. The access token is kept in `sessionStorage`, refreshed
  with the refresh token when the provider returns one, and dropped on expiry otherwise. The new
  unauthenticated `GET /v1/console/auth-config` returns public values only (issuer, client ID,
  scopes from `COSMOS_OIDC_CONSOLE_SCOPES`). Pasting a token or API key stays available. Silent
  renewal and signing out at the provider are the second slice. See `docs/console.md` and, for
  Entra ID, `deploy/azure/README.md` (register the console's `/console/` URL as a SPA redirect URI).

- Console: download an explorer answer as CSV, and its evidence as JSON (DEC-94). On the
  query explorer, "Download CSV" saves the rows with their raw, unrounded values, UTF-8 with a byte order mark, quoted
  per RFC 4180, with numbers as numbers and text cells that would start a spreadsheet formula
  (`=`, `+`, `-`, `@`, tab, CR, LF) prefixed with `'`. "Download evidence" saves the evidence
  envelope (query id, SQL hash, row filters, caveats, reference date). Both are built in the
  browser from the response the page already has: no new endpoint, and nothing the API did
  not return. File names carry the metric and the query id.
- Row filters that do not reach a metric are reported (DEC-83). A row filter applies only
  where its model takes part in the query, so a user restricted to the Midwest by the
  `customers` filter who asks for revenue alone gets every region's revenue. The evidence of
  every answer now carries `policies.row_filters_not_applied`: the row filters the caller's
  own claims activate that the query does not touch (`model`, `name` and the caller's
  `user_fields`), with a `row_filter_not_applied:` caveat; it never names another user's
  filter or a filter's text. `cosmos validate` warns about each model with measures that
  joins a model with row filters while none of its own filters reaches it, and names the
  filter to declare (`{customers.region} = $user.region` on `orders`); the e-commerce example
  now shows three such warnings, and still validates. A freshness entry (DEC-64) lists, in
  its own `row_filters_not_applied`, the filters the answer applies that reach the model only
  through a join, with a caveat (DEC-91). Numbers, SQL and `sql_hash` are unchanged. See
  `docs/architecture.md`.
- `cosmos diff`: what a model change does to metrics, SQL and owners (DEC-80).
  `cosmos diff <old> <new>`, or `cosmos diff --base <git-ref> -m semantic` to compare the model
  with its version at a Git reference, lists the metrics, measures, dimensions and rules that
  were added, removed or changed, with the expanded definition before and after (the formula of
  the evidence envelope), and the other changed members (concepts, systems, processes, models)
  by name. With `--cases` (reference queries, reconciliation cases), it plans each request on
  both versions and lists those whose `sql_hash` changes or that no longer plan, in the dialect
  of `--dialect` (default `duckdb`). The owners and processes affected come from `cosmos impact`.
  Text, `--json` and `--github` (annotations on the changed members' lines) outputs. It is
  read-only: nothing runs on a data source, and no number or generated SQL changes. It exits
  with 0 whether or not the versions differ, and with 1 when a version cannot be read. See
  `docs/ci.md`.
- `cosmos explain-change` (DEC-85): "why did this number change?" from the terminal, such as
  `cosmos explain-change revenue --before 2026-10-01..2026-10-31 --after 2026-11-01..2026-11-30
  --by customers.region`. It calls the same service code as the MCP tool `explain_change` and
  `POST /v1/explain-change`, so the numbers are identical, and takes the options of
  `cosmos query` (`-u`, `--agent`, `--where`, `--as-of`, `--rules-as-of`, `-m`, `-c`), so row
  filters apply as there, plus `--time-dimension` and `--limit`. It prints a ranked table per
  dimension, the `contributions_sum_to_total` check and the four `query_id`s; `--evidence` adds
  each query's evidence, `--json` the full answer and `--csv` one row per value. A period that
  is not `START..END` with ISO dates is refused with a clear message. See `docs/quickstart.md`.

- `metric_filters` on windows and offsets in the randomized cross-database test (DEC-68):
  `tests/test_cross_db.py` now also draws 16 requests with a running total (to date), a
  rolling window in days or in months, or an offset and a condition on its value, each kind
  without and with a filter on its time dimension (DEC-34, DEC-48, DEC-54, DEC-59), beside a
  plain metric or none, another dimension and another filter or none, planned on every dialect
  before they are kept (DEC-58). Every configured database must keep the same rows with the
  same numbers. A coverage test fails if a later change stops drawing a kind, with or without
  the date filter. The eight plain metric-filter draws are unchanged. Test-only change.

- Distinct windows in the example and the randomized cross-database test (DEC-61): the
  e-commerce example (and the `retail` pack seeded from it) gains `active_customers_30d`, the
  distinct customers who bought in the 30 days ending on each day, a rolling window over the
  `count_distinct` measure `buyers` (DEC-49). `tests/test_cross_db.py` draws such windows on
  requests of their own (seeded, planned on every dialect before they are kept): by day of any
  time dimension, beside a window combined from daily values and a plain metric, by another
  dimension, with a filter on the time dimension or not (DEC-34) and another filter, so every
  configured database must return the same numbers for them. The dbt and Cube exports refuse
  the new metric as metric loss, as for any distinct window, so exporting the example to them
  reports it next to `max_order_value_year_to_date` (dropped with `--allow-metric-loss`, which
  the example already needed); the Databricks export refuses it as it does every cumulative
  metric, and the Ossie export keeps it in its Cosmos extension with a warning. No engine
  change; existing `sql_hash` values are unchanged.

### Fixed

- `cosmos validate --connections connections.yml` reads each alert in the SQL dialect of the data
  source its metric lives on (a model's `data_source`, or the default source), as `cosmos check`
  does. Before, `cosmos validate` always read alert filters as standard SQL, so a valid MySQL
  backtick filter on a non-personal column was reported as an alert that cannot be checked.
  Only each source's `type` is read: no environment variable is expanded and nothing is
  opened. Without `--connections`, nothing changes. A filter on a personal column is still
  refused in every dialect.

- A threshold alert can no longer read personal or sensitive data through a metric filter
  written with column names (DEC-110, the security review of #237). The check read only the
  `{member}` references of the filters of the alert's metric and of the metrics it uses, so
  `filter: "email = 'ana@example.com'"` passed. The rest of such a filter is now read as SQL,
  and the alert is refused when it reads the column of a dimension with a `sensitivity` on the
  model of any measure under that metric. Expressions are now read as the planner reads them:
  standard SQL first, then the data source's dialect in `cosmos check` (a MySQL backtick, a
  T-SQL bracket); without a dialect (`cosmos validate`, drafts), an expression with backticks
  or brackets counts every identifier in it, so the check fails closed. Alert `filters` take
  only `{member}` references, which the planner enforces, so they need no such reading. The
  example model's alerts and their values are unchanged.
- A threshold alert can no longer read personal or sensitive data through its metric or
  through a business rule input bound to a column or SQL expression (DEC-110, the security
  review of #232). The check looked only at the alert's time dimension and filters: an alert
  is now also refused when a measure its metric aggregates (directly or through the metrics
  it uses) reads the column of a dimension with a `sensitivity`, or when one of those
  metrics' filters references one; and when a rule it uses has an input bound, instead of to
  a dimension, to a column or expression that reads the column of a dimension with a
  `sensitivity` (an expression that does not parse counts every identifier in it). Refused by
  `cosmos validate`, draft validation and `cosmos check`, which runs nothing for it. The
  example model's alerts and their values are unchanged, and a filter such as
  `{orders.order_net_value} > 3000`, whose rule binds plain columns, is still accepted.
- A threshold alert can no longer read personal or sensitive data through a filter member
  that does not resolve on its own (DEC-110, after #228). The check skipped a bare dimension
  name declared on several models and a `{rule.name}` that applies to several models, which
  the planner then resolved by the query's models, so `{rule.in_region}` bound to a personal
  column on one of them passed. Such a member now counts every dimension it may mean, and the
  alert is refused when any one has a `sensitivity` (`cosmos validate`, drafts and
  `cosmos check`). The CI docs also say plainly that `cosmos check` evaluates alerts in `warn`
  mode whenever it opens the data source, and that `--alerts off` turns them off.
- Trino (preview) no longer rejects a filter on a time dimension with a grain when the bound
  is text (DEC-82). `{orders.ordered_at__day} <= '2026-10-31'` compiled to `DATE_TRUNC('DAY',
  orders.ordered_at) <= '2026-10-31'`, which Trino refuses (`TYPE_MISMATCH`: it does not
  compare a timestamp with a `varchar`); `explain_change` failed the same way. On Trino, an ISO
  date or date-time in text compared with a truncated time (`=`, `<>`, `<`, `<=`, `>`, `>=`,
  `BETWEEN`, `IN`, either side, every grain, string or structured filters) is now written as a
  typed literal: `CAST('2026-10-31' AS DATE)`, or `CAST('2026-10-31 12:00:00' AS TIMESTAMP(6))`
  with a time of day (the ISO `T` becomes a space, which Trino needs). The numbers do not
  change; Trino's SQL and `sql_hash` change for these filters only, and every other dialect's
  SQL stays byte-identical: a sweep of 4,751 statements per dialect (reference cases, the
  divergence zoo, the cross-database generators on three seeds and every grain and operator)
  differed on Trino only, in 702 filters, each a text bound now typed. `tests/test_grain_filters.py`
  checks day, week and month filters against hand-written SQL on every source, and the strict
  `xfail`s on Trino in `tests/test_explain_change.py` are removed. A filter on the time column
  itself, without a grain (`{orders.ordered_at} >= '2026-10-01'`), still needs `DATE '...'` on
  Trino.
- SQL Server and DuckDB sources now enforce `timeout_seconds` (DEC-92); they used to ignore it,
  so a runaway query ran on. On SQL Server the driver's query timeout is set before each query
  (pymssql's `query_timeout`, or pyodbc's connection `timeout`), so a connection the pool
  keeps after a timeout gets the right value again; on DuckDB a timer interrupts the connection, and a timer that fires after the
  query ended does nothing, so it cannot stop a later query. Both refuse the query with "the
  query ran longer than the source's N-second timeout". Setup scripts (demo data) still run
  without it. The DuckDB interrupt assumes one query at a time per connection, and pymssql's
  timeout (kept by FreeTDS for the whole process) one SQL Server query at a time per process.
  Numbers and SQL do not change. Databricks is next. See the README's data sources.
- Oracle no longer rejects a request grouped by a time dimension reached through a one-to-many
  bridge (DEC-67). The 7-day rolling and net revenue by `payments.paid_at__day`, with a
  customer filter and the row filter, failed on Oracle 23ai with `ORA-00979:
  "BRIDGE"."PAYMENTS__PAID_AT__DAY": must appear in the GROUP BY clause` (draw #89 of the
  randomized cross-database test on #139), although the aggregate that groups by the bridge's
  column runs on its own, as does the same request without the rolling window. A diagnostic
  run on Oracle (DEC-78) tried hand-made variants of that SQL: only grouping the aggregate by
  an expression over the bridge's column, and an `INLINE` hint, ran; `ROWNUM` fences on the
  bridge and the aggregate, a renamed column, reading the aggregate once and a `MATERIALIZE`
  hint did not. On Oracle the aggregate that reads a bridge now selects and groups by the
  bridge's time column truncated again (`CAST(TRUNC(bridge.payments__paid_at__day, 'DD') AS
  TIMESTAMP)`), the same value, with no hint, which Autonomous Data Warehouse would ignore. The
  numbers do not change; Oracle's SQL and `sql_hash` change for requests grouped by a time
  dimension reached through a bridge only, and every other dialect's SQL stays byte-identical
  (pinned in `tests/test_bridge_fence.py`). Reference case A81 checks the request against
  hand-written SQL, and the cross-database test runs it, and the same metrics without the
  window at each grain, on every source.

## [0.6.0] - 2026-12-05

This release adds rolling windows in months, over distinct counts and over averages, `metric_filters` on running totals, rolling windows and offsets, periods with no facts (`fill_periods`), opt-in data freshness in answers, reconciliation through MCP and REST, TPC-H reference cases on every container database, and a Databricks metric view export with descriptions, labels and synonyms. The console gains a Get started page and a model map. Date filters now choose the output rows of running totals and offsets without cutting the earlier period they read, expressions are read as standard SQL on every data source, and BigQuery gains safety guards and `TIMESTAMP` support.

### Added

- Console: a model map. A new page after Catalog draws each data model as a box and each
  join as a line labelled with its cardinality (many → one), with the number of metrics,
  measures, dimensions and rules per model and marks for personal or sensitive data and row
  filters. Selecting a model lists the metrics it feeds, its measures and its business rules,
  each with its health and a link to its catalog page; a table under the drawing carries the
  same content for screen readers and small screens. It reads the new read-only
  `GET /v1/console/model-map`, which returns metadata only and shows row filter expressions to
  admins only. The public demo includes it. See `docs/console.md`.
- Console: a **Get started** page, first in the menu, for new deployments such as the Azure
  Marketplace one. A checklist computed from the running server by the new read-only
  `GET /v1/console/onboarding` (any signed-in user): the data source (and whether it is still
  the bundled demo DuckDB), the model's size, the identity mode (OIDC, development API keys or
  `--allow-anonymous`), a first audited answer, an answer over MCP, a recorded `cosmos check`
  run, and metrics with an owner and a description. Each step to do says what to run. It
  returns counts and yes or no only, never who asked what or any credential, and queries no
  data source. A "Connect an agent" section has copy-paste settings for Claude, VS Code with
  GitHub Copilot, Azure AI Foundry and REST, with the server's MCP and API addresses. New
  guide: [docs/connect-agents.md](docs/connect-agents.md).
- Periods with no facts (DEC-72, first slice): a request with `fill_periods: true` (REST
  `/v1/query` and `/v1/sql`, the MCP tool `query`, `cosmos query --fill-periods` and
  `cosmos sql --fill-periods`) returns every day, week or month between the bounds of its date
  filter, including periods with no facts, ordered by period unless `order_by` says otherwise.
  There, a `count` or `count_distinct` input is 0 and the other inputs are NULL, and ratio and
  derived metrics are computed from them as over no facts (`average_order_value` is NULL). It
  needs exactly one dimension, a time dimension at day, week or month grain, and filters on it
  with a lower bound (`>=`) and an upper bound (`<` or `<=`), or a `BETWEEN`, against ISO dates
  or `CURRENT_DATE` plus or minus an interval; at most 10,000 periods. Other dimensions, other
  grains, cumulative metrics (running totals, grain-to-date and rolling windows), offsets and a
  missing bound are refused with an error that says why. The series is a cross join of a digits
  CTE, the same on every dialect, LEFT JOINed to the aggregates on the period. The evidence
  records `filled_periods`. The default is off: the SQL, and `sql_hash`, of every request
  without it is unchanged (pinned for every reference query on nine dialects). Reference cases
  A85 to A89 (days, ISO weeks with bounds at the grain, months emptied by a filter with
  payments from another model, two refusals) and new draws in the cross-database test check
  the numbers.
- Data freshness in every answer (DEC-64): a time dimension may declare
  `freshness: {max_age: 1 day}` (days or weeks; one per model). The evidence of every answer
  that reads that model, over REST and MCP, then carries a `freshness` entry with
  `data_through`, the latest local day with rows of the model (one `MAX` query per model,
  under the model's own row filters for the caller, not filters that reach it only through
  joins, and not the request's filters; at the answer's `as_of` and `rules_as_of`, reading
  no day after `as_of`), its `age_days` at the answer's `as_of` and `stale`; past
  `max_age`, a `stale_data` warning in `warnings` and a caveat. Without `freshness` nothing
  changes: no extra query, the same SQL, `sql_hash`, envelope and model hash. The console
  badge comes in a later slice.

- Offline checks of the Azure Marketplace package (DEC-70). `tests/test_azure_package.py`
  runs on every CI build, with no Azure account, and fails when a TextBox in
  `deploy/azure/createUiDefinition.json` lacks a `constraints.validations` entry with a
  well-formed, anchored `regex` and a non-empty `message` (the certification failures fixed by
  hand in #137 and #138), when a wizard output is not a parameter of `main.bicep`, or when a
  `main.bicep` parameter without a default is not supplied by the wizard. See
  `deploy/azure/README.md`.
- Console: open a failed or stale reconciliation and run it again (DEC-65). On the Checks
  page, "Details" on a case opens a panel with its latest result, whether it is stale under
  `health.max_age`, the likely causes, the tolerance that applied and the rows that do not
  match (at most 200), from the latest report the server kept from a run through
  `POST /v1/reconcile/{case}` or MCP. The new read-only `GET /v1/console/reconciliations/{case}`
  needs the same credentials as the other console views and shows a report's rows only to a
  viewer who could run the case: unchanged since that run, no row filters on its governed
  side or its SQL, and rows keyed by personal data to admins only; otherwise
  `report_withheld` says why. Admins get "Run now", which calls the existing
  `POST /v1/reconcile/{case}` with its rate limit and audit.
- `cosmos import databricks` reads Unity Catalog metric view YAML, `version` 0.1 and 1.1
  (DEC-75, first slice), one or more documents per file, such as the output of `cosmos export
  databricks`. A view's `source` table becomes a model named after the table, `joins` with one
  equality of columns (or `using` with one column) become many-to-one joins through entities,
  `dimensions` become dimensions of the view's model or of the joined one (`customers_segment`
  is `customers.segment` again), and measures whose `expr` is a plain `SUM`, `COUNT`,
  `COUNT(DISTINCT ...)`, `AVG`, `MIN` or `MAX` of a source column become measures. `comment`
  becomes a description and a measure's `display_name` a simple metric with that label.
  Dimensions come in as `categorical`, or `boolean` for a comparison (metric views declare no
  types), with a warning. Window measures, `FILTER` clauses, other expressions, measures that
  refer to other measures, nested joins, a view `filter` and SQL sources are skipped with a
  warning that names them. The e-commerce export read back answers the reference queries it can
  carry with the hand-written SQL's numbers.
- "Why did this number change?" (DEC-63): the MCP tool `explain_change` and
  `POST /v1/explain-change` take a metric, two periods (`before` and `after`, ISO days, both
  included) and one or more dimensions, and return the change split by each dimension's
  values, ranked by absolute contribution, at most `limit` values per dimension (20 by
  default, 100 at most) with the rest summed into `other`. The numbers are four ordinary
  queries with the same filters, the caller's row filters, one pinned `as_of`, audit records
  and evidence: per period, the metric grouped by the dimensions and the metric alone, which
  gives the period's value exactly as `query` returns it. The response's evidence carries the
  four `query_id`s and the check `contributions_sum_to_total`, which compares each split with
  the change of those totals (exactly for integers, within 1e-9 relative for floats). A
  mismatch fails the check and adds a caveat, for example when the split joins a model
  with a row filter that the total does not read. Each answer is audited once with the event
  `explain_change`. A value present in one period only counts as zero in the other. First
  slice: simple metrics over `sum` and `count` measures (and such measures),
  whose contributions add up exactly to the total change; ratios, averages, distinct counts,
  minimums, maximums, derived and cumulative metrics are refused with the reason, and so is a
  split through a one-to-many join.
- `cosmos validate --json` and `--github`, `cosmos check --github` (DEC-76), to gate a model in
  a model repository's own CI. `--json` prints the issues with their severity, member, message
  and, when a model file declares the member, the YAML file and line. `--github` prints each
  error and warning as a GitHub Actions annotation (`::error file=…,line=…,title=…::message`),
  so a broken reference or a failing rule test shows on its line of the pull request; for
  `cosmos check`, a failing rule test points at its rule and a failing reconciliation case at
  the case. The text output and the exit codes do not change. [docs/ci.md](docs/ci.md) gives
  a copy-paste workflow.
- `cosmos import cube` reads back the metadata `cosmos export cube` writes (DEC-74): a cube's
  `data_source` and `meta.owner` become the model's `data_source` and `owner`, and a
  measure's `title`, `description` and `meta.owner` become its metric's `label`,
  `description` and `owner`. A Cosmos → Cube → Cosmos round trip now keeps labels, owners and
  data sources. A plain measure with a `title` or an owner comes in as a simple metric over a
  `<name>__base` measure, so they are kept; the numbers do not change, but the SQL and
  `sql_hash` of such a re-imported model do. Cube's `data_source: default` is read as no data
  source (the default connection). Filtered and `number` measures also keep their
  `description`, which the import used to drop.
- Month windows in the dbt and Cube imports (DEC-69, second slice of DEC-59): `cosmos import
  dbt` reads MetricFlow's `window: N month` as `window: N months` when the measure's
  `agg_time_dimension` has `time_granularity: month`, where MetricFlow joins its time spine at
  month grain and reads the same calendar months; over a day-grained time dimension, where
  MetricFlow computes the window on each day and reports a month by `period_agg`, the metric is
  still skipped with a warning that names the difference. `cosmos import cube` reads a window
  of whole months, `trailing: N - 1 month, leading: 1 month, offset: start`, as
  `window: N months`; `trailing: N month` with `offset: end` (the default) is skipped with a
  warning, because Cube subtracts the months from the bucket's last instant and clamps the day
  (30 April minus 3 months is 30 January, so April also reads 31 January), and so are other
  windows in months. A Cube window with `leading: 1 month` and `trailing: unbounded` (or no
  `trailing`), previously imported as `window: unbounded` with a warning and refused at query
  time, is now skipped with its measure, and so is a window in months of another `type`.
  The imported windows answer the reference queries A76 and A77 with the
  hand-written SQL's numbers. The exports still refuse a window in months as metric loss.
- Rolling windows in months (DEC-59): `window: 3 months` (trailing 3 months) or
  `window: 12 months` (last 12 months) over a `sum`, `count`, `min` or `max` measure, queried
  with the time dimension at month grain. Each month combines the N calendar months ending on
  it, joined on the month range rather than a frame of N rows, so a month without facts does
  not shift the window. A filter on the time dimension chooses the output months and each
  window still reads its N whole months (`<model>_agg_lookback_<N>_months`), as for days
  (DEC-34). A window in months at another grain, or over `count_distinct` or `avg`, is refused
  with a reason (the latter by model validation too). The evidence records `time.months`
  (`time.days` is null) and the formula reads "over the 3 months ending on each month". The
  example gains `revenue_rolling_3_months`, `order_count_rolling_12_months` and
  `largest_order_rolling_3_months`, with reference cases A76 to A79 (a year boundary and a
  month without orders inside the window). The dbt, Cube and Databricks exports refuse such a
  metric as metric loss, and the dbt and Cube imports skip a window in months (MetricFlow's
  `window: 1 month`, Cube's `trailing: 3 month`) with a warning, with the metrics that use it,
  as they skip a distinct-count window (DEC-49): before DEC-59 such a window was imported and
  refused at query time; now no imported metric changes meaning. The randomized cross-database
  test draws month windows at month grain, with and without a date filter. Requests without a
  window in months keep their SQL and `sql_hash`.

- `metric_filters` on running totals, rolling windows and offsets (DEC-58): a request with a
  cumulative metric or a metric that reads an input at an earlier period now accepts
  `metric_filters` instead of refusing them, as in "the months where revenue grew more than
  10% over the month before" (`{revenue_mom_growth} > 0.1`). They keep output rows only,
  after the window or shift is computed: a day or month they remove still counts in the
  window, the running total or as the earlier period of the rows returned, and date filters
  keep their DEC-34, DEC-48 and DEC-54 behaviour. `order_by` and `limit` apply to the rows
  kept. The evidence says so in each such metric's `time.metric_filters_applied` (`after`)
  and in `caveats`. Requests without `metric_filters` get the same SQL as before. Reference
  cases A73 to A75 and A80 check the numbers against hand-written SQL, A80 with a date
  filter on an offset; A42, which checked the refusal, now checks a month-to-date by day
  with a metric filter.
- Rolling windows over an average (DEC-60, second slice of DEC-49): a cumulative metric with a
  `window` over an `avg` measure ("7-day average order value") is now valid, and is recomputed
  over each window from the facts as the window's sum over its count of values, never as an
  average of daily averages. As in SQL `AVG`, a NULL value counts in neither, and a window
  without a non-null value is NULL; the values are summed as floating point, as the daily
  `avg` is, so no database divides integers. Each output day is joined to the facts CTE
  (`<measure>_facts`) of DEC-49, which holds each day's sum and count under the same filters
  and row filters; a filter on the time dimension still chooses the output days without
  cutting the windows short (DEC-34), and windows in weeks (DEC-27) work too. The evidence
  marks such a window with `time.from_facts: true`, and its formula reads `SUM(...) /
  COUNT(...) recomputed over the 7 days ending on each day`. The dbt and Cube exports refuse
  it as metric loss, and the dbt, Cube and Power BI imports skip it with a warning, until
  their numbers are checked against the engine's. Reference cases A70 to A72 check the
  numbers against hand-written SQL on every database. Requests without such a window keep
  their SQL and `sql_hash` on every dialect.

- TPC-H on the container databases (DEC-47): the `examples/tpch` reference cases run on
  Postgres, SQL Server, MySQL, MariaDB and Oracle as well as DuckDB. `tests/test_tpch.py`
  copies DuckDB's scale-factor-0.01 data (about 79,000 rows, decimals and dates kept exact)
  into each configured database, apart from the e-commerce demo tables (schema or database
  `tpch`), and requires each case to equal the hand-written SQL there and the engine's result
  on DuckDB. T02, T07 and T08 gain T-SQL versions of their hand-written SQL.
  `deploy/oracle-setup.sql` creates the `TPCH` schema: run it again on an existing Oracle
  container. No engine change; every `sql_hash` is unchanged.

- Reconciliation through MCP and REST (DEC-45): the MCP tool `reconcile` and
  `POST /v1/reconcile/{case}` run a reconciliation case the operator declared in
  `COSMOS_CHECK_CASES` (the file `cosmos check --cases` reads), so an agent can ask whether a
  number is still reconciled. They return the outcome, the row counts and totals, the row diff
  (at most 200 rows), the likely causes, the metric's updated health and the evidence, and
  append a partial check run to `COSMOS_RUNS_LOG`: health updates that case and keeps the
  others from the latest `cosmos check`. `GET /v1/reconcile` (the tool without `case`) lists
  the declared cases by id and title. Only declared cases run, never SQL from the caller,
  as the caller, with the same authentication and audit as `query` (event `reconcile`). Row
  filters cannot be applied to hand-written SQL, so a case is refused (403) when a row filter
  applies to it or when its SQL reads anything but the tables of models without row filters.
  An unknown case is a 404, and a case runs at most once per `COSMOS_RECONCILE_MIN_INTERVAL`
  seconds (60 by default; sooner is a 429). A case that cannot run is recorded with its error
  type only. The evidence carries a `reconcile_id`, which is not replayable. Point
  `COSMOS_CHECK_CASES` at the same file as `cosmos check --cases`, since health matches cases
  by id; every check run records the file's sha256 as `cases_hash`. The console's latest check
  and history use full runs only, and its runs list marks partial runs. `cosmos reconcile
  --json` reports gain `diff`, every row that does not match (up to 1,000), and their totals
  are summed exactly (`math.fsum`), so they no longer depend on row order.

- Rolling windows over a distinct count (DEC-49): a cumulative metric with a `window` over a
  `count_distinct` measure is now valid, and is recomputed over each window from the facts,
  never added up from daily values, so a customer who buys on several days of the window
  counts once ("weekly active customers", "customers active in the last 30 days"). Each output
  day is joined to a facts CTE of the distinct values of each day (`<measure>_facts`) under the
  same filters and row filters; a filter on the time dimension still chooses the output days
  without cutting the windows short (DEC-34), and windows in weeks (DEC-27) work too. The
  evidence marks such a window with `time.from_facts: true`. Its cost grows with the output
  days times the window's days. The dbt and Cube exports refuse it as metric loss, and the dbt,
  Cube and Power BI imports skip it with a warning, until their numbers are checked against the
  engine's. A rolling window over an `avg` measure is still refused. Reference cases A56 to A58
  check the numbers against hand-written SQL on every database. Requests without such a window
  keep their SQL and `sql_hash` on every dialect.

- `cosmos export databricks` writes the model as Databricks Unity Catalog metric view YAML
  (`version: 0.1`), first slice (DEC-42): one metric view per model with measures, with its
  one-step joins (`on: source.<key> = <model>.<key>`), its dimensions and those of the joined
  models, its measures, and the simple, ratio and derived metrics over its own measures, each
  as one aggregate expression built as the planner builds it (filters inside the aggregation,
  real division, null on a zero denominator). `--catalog` qualifies `schema.table` names. Row
  filters and sensitivity are not exported (governance stays in Cosmos) and are refused until
  `--allow-policy-loss`; running totals, rolling windows, offsets, metrics spanning models and
  filters on another model, a time grain, a rule or `$user` are refused until
  `--allow-metric-loss`, each with a warning. On DuckDB, 57 exported measure-and-grouping pairs
  return the planner's numbers; the same test runs on Databricks when its credentials are set.

- Offsets in the Cube export (DEC-51): `cosmos export cube` writes a derived metric with offset
  inputs as a Cube multi-stage `number` measure with `time_shift: [{interval, type: prior}]`
  (`revenue_prev_month`: `sql: "{revenue}"`, `interval: 1 month`) instead of refusing it. A
  metric that also reads members unshifted, or reads an input through an `alias`, reads each
  shifted reference through a `<metric>__<alias or input>` measure; metrics over a shifted one
  are `multi_stage` too. Intervals keep the offset's unit (`1 year`, `12 months`), except weeks,
  written as days (Cube's Oracle query drops a `week` interval). Checked against Cube's
  Tesseract source: Cube adds the interval to each row's time before truncating it, so at every
  grain the planner accepts (days by day, multiples of 7 days by week, months by month, quarter
  and year in multiples of 3 and 12) the shift moves whole periods, month-end clamping included,
  and the numbers agree; nothing is refused on month-end grounds. Each exported offset is a
  warning on what differs: Cube answers grains the planner refuses, returns periods without
  facts, applies a date range after the shift, and applies no shift to a query without a time
  member. `cosmos import cube` reads a single `prior`
  `time_shift` back as offsets (`N quarter` as `3N months`), folds the `<metric>__<alias>`
  measures back into the metric's input and alias, and skips with a warning `next` shifts,
  `time_dimension` or named shifts, several shifts, other units, shifts of zero, shifts of a
  shifted or cumulative measure and mixed days and months. The re-imported example answers the
  offset reference queries A35 to A38 and A49 to A51 with the hand-written SQL's numbers.
- The Ossie import says where the business time zone came from when a tool has dropped the
  root `COSMOS_SEMANTIC` extension (#65): a warning names the zone restored from the dataset
  extensions, or says that the model uses UTC because no dataset extension declares one, so
  "today", month-to-date and the rule version in effect no longer change silently after a
  round trip. A document with the root extension imports as before, and a document with no
  Cosmos extension at all (written by another tool) gets no time zone warning. The model and
  its numbers are unchanged.
- `cosmos export cube` warns once for each running total it writes as a Cube `to_date`
  window, naming the metric and the query conditions under which Cube returns the planner's
  numbers (one time dimension at a grain that nests in the period; Cube also returns buckets
  without rows and leaves out rows with a null time), with a pointer to "Running totals" in
  `docs/interoperability.md` (#71). A new test pins the documented agree and differ cases
  against hand-written SQL with Cube's `to_date` semantics. The exported YAML is unchanged; the
  example's export now has 18 warnings instead of 16.

### Changed

- `cosmos export databricks` writes metric view YAML **version 1.1** by default, with the
  model's metadata (DEC-73): a model's description is the view's `comment`, a dimension's,
  measure's or metric's description its `comment`, a metric's label its `display_name`, and
  the labels (preferred and alternative, every language) of the glossary concepts that map to
  a dimension, measure or metric its `synonyms`, at most 10. Only fields that are set are
  written; every `expr` is the same string as before, so the numbers do not change. The
  descriptions-and-labels warning is gone, owners and the glossary concepts that map to no
  exported member are still warnings. **Behaviour change:** workspaces that do not read 1.1
  pass `--yaml-version 0.1` (`yaml_version="0.1"` in `export_databricks`), which writes the
  previous output byte for byte, warnings included. `cosmos import databricks` reads the 1.1
  export back with its descriptions and labels, and now lists the `synonyms` it does not
  import in its warning.
- BigQuery safety guards (DEC-56, from the security review of #100):
  - a BigQuery source that sets both `options.api_endpoint` and `options.credentials_file` is
    refused with an error. Before, the endpoint won silently with anonymous credentials and
    the key was ignored. `api_endpoint` is only for the emulator;
  - `cosmos check` warns on standard error about a BigQuery source without `api_endpoint` that
    has no `options.maximum_bytes_billed`, since its queries can scan, and bill, any amount;
  - in `examples/ecommerce/connections.yml`, the BigQuery source's `api_endpoint` is empty
    unless `COSMOS_BIGQUERY_ENDPOINT` is set (it pointed at the emulator), and
    `maximum_bytes_billed` defaults to 1 GB (`COSMOS_BIGQUERY_MAXIMUM_BYTES_BILLED`). To use
    the emulator with this file, set `COSMOS_BIGQUERY_ENDPOINT=http://localhost:19050`;
  - `deploy/docker-compose.yml` publishes every database port on `127.0.0.1` only, as Trino
    already did, so the test passwords are not reachable from the network;
  - `deploy/bigquery-setup.md` recommends workload identity or Application Default
    Credentials over downloaded service account keys.

- Reading expressions as standard SQL (DEC-53) changes three forms that some models may use.
  Check models for them when you upgrade:
  - on MySQL, MariaDB and BigQuery, a double-quoted string such as `status = "paid"` is now a
    column name, so the query usually fails with an unknown column; write `'paid'`;
  - a backslash in a string that standard SQL still reads (`'a\\b'` on MySQL, `'\n'` on
    BigQuery) is now a literal backslash, with no error;
  - on MySQL, `||` is now string concatenation, not `OR`.

- Date filters no longer cut year-, quarter-, month-, week- or day-to-date metrics short
  (DEC-48). A request filter on a `grain_to_date` metric's time dimension now chooses the output
  rows, and each row still reads its period from the start: "year-to-date revenue for October"
  is the revenue since 1 January, not since 1 October, as in Power BI, Cube and MetricFlow; other
  filters (status, region, row filters) still apply to the facts first. **Filtered running-total
  queries change their numbers by design:** each row now has the value the request gives without
  its filters on the time dimension (reference case A09 now expects month-to-date from the 1st of
  each month). The planner splits the same shapes as for rolling windows (DEC-34): the running
  total reads its facts from a second aggregate, `<model>_agg_from_<period>_start`, where each
  lower bound on the time dimension is read at the start of the next period and each upper bound
  at the start of the row (so a bound inside the last row keeps that row's later facts), while
  the original aggregate still chooses the rows. `NOT`, `<>`, `NOT IN`, functions of the time
  dimension, the hour grain and `OR` with another member keep today's behaviour, and so do
  running totals over all time (without `grain_to_date`). The SQL of every reference request
  other than A09 is unchanged on every dialect, and a test pins the `sql_hash` of requests
  without such a filter. The evidence's `time.filters_applied` for `grain_to_date` metrics is
  `time_after`, or `before` when an unsplit filter cuts them; unfiltered year-to-date queries now
  carry `time_after` too (they had `before`). The dbt export warning for running totals no longer
  lists time constraints among the differences. Reference cases A59 (year-to-date by month with
  a status filter), A60 (a running maximum and sum by status for a range ending inside a
  month), A61 (an upper bound at noon of a day) and A62 (a `NOT` filter that still cuts) have
  hand-written SQL, and the randomized cross-database test draws 8 date-filtered
  grain-to-date requests ([semantic model](docs/semantic-model.md#period-to-date)). Offsets
  still filter first; they are the next slice.

- Date filters no longer cut the earlier period an offset reads (DEC-54). A request filter on
  the request's time dimension now chooses the output rows, and each input read at an earlier
  period still reads the whole earlier period of every row kept: "revenue vs last month" over
  the last 90 days gives the first month of the range the revenue of the month before it,
  instead of NULL. Other filters (status, region, row filters, a metric's own filter) still
  apply to the facts first, the earlier period's included. **Filtered offset queries change
  their numbers by design:** each row's shifted value is now the one the request gives without
  its filters on the time dimension, while the unshifted inputs keep the filters (a filter that
  starts inside the first month cuts that month's revenue, not the month before it). The
  planner splits the same shapes as for rolling windows (DEC-34) and running totals (DEC-48):
  the aggregate of the inputs read N earlier (`<model>_agg_offset_<N>_<unit>`) reads each bound
  on the time dimension on the row a fact is read for (an upper bound at that row's start, a
  lower bound at the start of the period after it), and the rows come from the model's
  aggregate under the request's own filters (`<model>_agg`, with no measure when no input reads
  the model unshifted), so the earlier period adds no rows. `NOT`, `<>`, `NOT IN`, functions of
  the time dimension, the hour grain, `OR` with another member and filters on another time
  dimension keep today's behaviour. The SQL of every reference request other than A36 is
  unchanged on every dialect (855 request-dialect hashes on 9 dialects; only A36's 9 change),
  and tests pin the `sql_hash` of offset requests without such a filter. Reference case A36
  now expects the month after the gap its filter leaves to read that month; A66 (month over
  month of completed orders for the last 90 days), A67 (a `NOT` filter that still cuts), A68
  (a year back by month under a filter on the quarter) and A69 (a week back by week between two
  bounds inside weeks) have hand-written SQL, and the randomized cross-database test draws 8
  date-filtered offset requests. The evidence's `time.filters_applied` for offsets is
  `time_after`, or `before` when an unsplit filter cuts them; unfiltered offset queries now
  carry `time_after` too (they had `before`). The Power BI import warning for `DATEADD` and
  `SAMEPERIODLASTYEAR` now names only a filter that cuts a period (DAX reads the same dates
  moved back, Cosmos the whole earlier period), and the one for `PARALLELPERIOD` no longer names
  date filters; the dbt and Cube warnings for offsets say both apply a filter on the time
  dimension after the shift ([semantic model](docs/semantic-model.md#period-over-period)).

### Fixed

- A deeply nested expression is refused with a clear error instead of crashing (the security
  follow-up from #122). SQLGlot's parser is recursive, so a request filter with a few dozen
  nested parentheses raised a raw `RecursionError`, an HTTP 500 over REST. It is now the
  caller's error (`invalid expression ...: nested too deeply`, HTTP 400), and a model
  expression the same way is a model error. A filter just shallow enough to parse, whose SQL
  the read-only check then could not parse again, is refused the same way before anything
  runs. Expressions longer than 50,000 characters are
  refused too, and these errors no longer echo the whole input. Every expression that parsed
  before still parses and gives the same SQL.

- BigQuery `TIMESTAMP` time columns (DEC-57). A `TIMESTAMP` is an instant in UTC, and
  BigQuery refuses to compare it with a `DATE` or `DATETIME` ("No matching signature for
  operator"), so a filter, rolling window or offset on such a column failed; the demo loads
  times as `DATETIME`, which is why the live run did not catch it. A time dimension now accepts
  an optional `column_type: timestamp` (authoring format, backward compatible: without it the
  model, its hash and every query are unchanged), and on BigQuery the engine reads such a
  column as its date and time in UTC, `DATETIME(column, 'UTC')`, before any truncation,
  comparison or date arithmetic, including in business rules bound to it. `cosmos bootstrap`
  sets it on BigQuery `TIMESTAMP` columns and lists them in the report. Other data sources
  ignore it, and their SQL and `sql_hash` do not change for any reference request.

- Flaky same-number tests (DEC-55). The replay test changed the shared `orders` table
  (`amount + 1` on order 1, undone right after), and the database containers are shared by
  every test run on the machine, so a run comparing two queries meanwhile could see one of
  them off by exactly 1.00: the `*_export_same_numbers` tests and the divergence zoo (Z04 on
  MariaDB) failed now and then. The replay test now changes a private copy of the table,
  dropped afterwards.

- Model and filter expressions are read as standard SQL on every data source (DEC-53), as
  documented, and written in each source's dialect. They used to be read in the source's own
  dialect: on MySQL, MariaDB, Databricks and BigQuery a double-quoted name (`"status" =
  'paid'`) was a string, so the condition was always false; on Databricks `'O''Brien'` became
  `CONCAT('O', 'Brien')`, and BigQuery refused it in a dimension or measure; on BigQuery and
  Snowflake a LIKE pattern lost its backslash (`'a\_b%'` matched more rows). Numbers change by
  design only for expressions with these forms, on those databases. This covers dimension,
  measure and entity expressions, metric and measure filters, row filters, derived metric
  expressions and the expression strings in `filters` (`query`, `show_sql`,
  `dimension_values`). An expression standard SQL cannot read (T-SQL brackets, MySQL
  backticks, a quote escaped with a backslash) is still read in the source's dialect, and any
  parse error, the tokenizer's included, is now a model or query error instead of an
  unhandled exception. The SQL of every existing reference, TPC-H and divergence zoo request
  is unchanged on all nine dialects, except four TPC-H requests on Oracle, where a `DATE
  '1998-09-02'` literal is now written `CAST('1998-09-02' AS DATE)` instead of `TO_DATE(...)`
  (the same date). Reference cases A63 to A65 check request filters, a dimension and a metric
  filter with double-quoted names, doubled quotes and LIKE escapes against hand-written SQL on
  every database.

## [0.5.0] - 2026-11-23

This release adds BigQuery as a data source, checked on a live project, and Trino and Starburst in preview. Metrics gain offsets and rolling windows in weeks, offsets in years, growth in one metric, a reconciliation tolerance, filters on metric values and structured time semantics in the evidence. Requests take structured filters on MCP and REST, and `cosmos reconcile --expected` checks a metric against a report's numbers.

### Added

- Structured filters on MCP and REST (DEC-50): `filters` in `query`, `show_sql`
  (`POST /v1/query`, `POST /v1/sql`) and `dimension_values` take objects
  `{"dimension", "op", "value"}` next to expression strings, which keep working unchanged.
  Operators: `=`, `!=`/`<>`, `<`, `<=`, `>`, `>=`, `in` and `not in` with a list, `is null` and
  `is not null`. The server writes the value as a literal of the data source's dialect through
  SQLGlot, so no client quotes or escapes a value; a quote or a backslash in a value stays a
  value on MySQL, MariaDB, Databricks and BigQuery. A structured filter and the equivalent
  expression string give the same SQL and `sql_hash`. Values are checked against the
  dimension's type. `dimension_values` gains `filters` (the MCP argument, and
  `POST /v1/dimensions/{name}/values` with `{"limit", "filters"}`), so it counts only the rows
  they keep; its evidence lists them. The console's query explorer sends structured filters
  instead of quoting values itself. Reference case A55 checks the numbers on every database.
- Reconciliation against a report's numbers (DEC-38): `cosmos reconcile <metric> --by ...
  --expected report.csv` compares the governed metric with a CSV exported from a report
  (Excel, Power BI, a finance close), with one column per dimension and one for the metric. It
  gives the same report as `--sql`, under the metric's declared tolerance or the default:
  rows that agree, agree within tolerance, differ or are on one side only, totals, examples
  and the likely-cause probes. The report's `legacy` is `{"kind": "csv", "file", "file_hash",
  "rows"}`. Dimension columns are named as the request names them or as `cosmos query --csv`
  writes them; time dimensions take ISO dates or `YYYY-MM`, and a categorical cell matches a
  number the database returns (such as a `customer_id`) only when it is that number's exact
  text. Unknown or missing columns,
  non-numeric values, thousands separators, ragged lines and repeated rows are refused with
  the file, line and column. The SQL the engine generates and the output of `--sql`,
  `--other-model` and `--cases` are unchanged. Reconciliation cases in `cosmos check` do not
  read a CSV yet.
- Trino and Starburst as a data source, in preview (DEC-43): `type: trino` with the `trino`
  extra (the `trino` client). The connection is a `uri` such as
  `trino://user@host:443/catalog?http_scheme=https`, with `options` for the password (basic
  authentication), a JWT (`access_token`), TLS verification, roles and session properties; a
  query stops after the source's `timeout_seconds` (`query_max_run_time`). The model's schemas
  map to schemas of the catalog. Weeks start on Monday (Trino's `DATE_TRUNC` is ISO), interval
  arithmetic becomes `DATE_ADD` (Trino's intervals have no `WEEK` or `QUARTER`), and a date
  that gets hours is read as a `TIMESTAMP` first. `docker-compose.yml` has a `trino` profile
  (Trino 484 with an in-memory catalog, on localhost); the comparative suites run on it when
  `COSMOS_TRINO_URI` is set. Offline tests check that every reference query plans and parses
  for Trino, and CI runs the suites against a Trino container.
- Rolling windows in weeks (DEC-27): a cumulative metric accepts `window: 1 week` or
  `2 weeks`, read as 7 days per week. It runs where the window in days runs (day grain only)
  and gives exactly the SQL, and so the `sql_hash`, of `7 days` or `14 days`; the evidence and
  the catalog keep the window as written. `cosmos export dbt` writes it as `window: N weeks`,
  which MetricFlow reads as the same 7N days, and `cosmos import dbt` reads it back as
  `N weeks`. `cosmos export cube` writes its days, `trailing: 7N day`, because Cube does not
  render a `week` interval on every database (its Oracle query drops it), so a Cube round trip
  turns `2 weeks` into `14 days`, with the same numbers. `cosmos import cube` reads a
  `trailing: N week` as `window: N weeks` (it was imported as a window queries refused). Reference cases with
  hand-written SQL (A52 to A54, in `tests/test_reference.py`) check `1 week` and `2 weeks`
  against the 7 and 14-day windows on every database, and the refusal by week.
- Offsets in weeks and years (DEC-46): a derived metric's `inputs` accept `offset: 1 week`,
  `2 weeks`, `1 year` or `2 years`, read as 7 days and 12 months. They run at the grains of
  their days or months (`2 weeks` by day or week, `1 year` by month, quarter or year) and give
  exactly the SQL, and so the `sql_hash`, of `14 days` or `12 months`; the evidence keeps the
  offset as written. Reference cases with hand-written SQL check `1 year` by month and by year
  and `2 weeks` by day on every database.
- Growth in one metric (DEC-44): an offset input of a derived metric takes an `alias`, so the
  expression reads the same metric both shifted and unshifted, such as
  `expr: ({revenue} - {revenue_year_before}) / {revenue_year_before}` with
  `inputs: [{metric: revenue, offset: 12 months, alias: revenue_year_before}]`; no helper
  metric is needed. Several aliases can read one metric at different offsets. Validation
  refuses an alias that is not used in `expr`, names two inputs or is the name of a measure or
  metric, and a metric listed twice in `inputs` without aliases. The evidence's `time.shifts`
  entry names the `alias`, the catalog and formula expand it, and `cosmos export dbt` writes it
  as MetricFlow's input `alias`. The SQL of every existing request is unchanged (13,688
  request-dialect pairs compared with the previous version), and so is the hash of a model
  without aliases. New example metric `revenue_yoy_growth` and reference cases A49 to A51
  (year-over-year growth by month and by year, and beside month-over-month growth by status
  with a filter).
- BigQuery as a data source (DEC-40, [ADR 0016](docs/decisions/0016-bigquery-as-a-data-source.md)):
  `type: bigquery` with the `bigquery` extra (`google-cloud-bigquery`). It logs in with
  Application Default Credentials or a service account key (`options.credentials_file`),
  `options.maximum_bytes_billed` stops a query that would scan more, and the model's schemas map
  to datasets (`schema_map: {public: cosmos_demo}`). Weeks start on Monday (`ISOWEEK`), times
  are `DATETIME` and date arithmetic on a time uses `DATETIME_ADD`, so the numbers match the
  other databases. `cosmos demo-data` loads with free load jobs (they work in the BigQuery
  sandbox), and `cosmos bootstrap` reads the dataset's `INFORMATION_SCHEMA`. On a BigQuery
  sandbox project ([setup](deploy/bigquery-setup.md)), the BigQuery suites pass: 160 tests,
  among them the 66 reference queries, the divergence zoo, the randomized same-number test
  against DuckDB, bootstrap, packs, the Power BI import and the dbt, Cube and Ossie exports.
  The live run found and fixed what the emulator did not: `DATE - DATE` is an `INTERVAL` in
  BigQuery (now `DATE_DIFF`), a CTE named like its own column reads the whole row, and a model
  expression with a doubled quote (`'O''Brien'`) did not parse in the BigQuery dialect.
- A metric can declare its reconciliation tolerance (DEC-39):
  `reconciliation: {abs_tolerance: 0.01, rel_tolerance: 0.001}`. `cosmos reconcile`, the
  reconciliation cases of `cosmos check` and member health use it in place of the fixed default
  (equal up to float noise), so a legacy report rounded to cents or thousands can agree. The
  reconcile report states the `tolerance` that applied (`source: metric` or `default`), counts
  and lists the rows that agree only within it (`rows.within_tolerance`, `tolerated`), and shows
  the `difference` on each example row; check runs record the tolerance per case, health reasons
  carry it when it is the metric's own, and query evidence lists it under the metric. Each
  tolerance must be a non-negative, finite number, and unknown keys are refused. Without the
  field nothing changes: same results, same model hash, same SQL and evidence.
- `deploy/azure/`: a first slice packaging Cosmos Semantic as an Azure Marketplace Managed
  Application offer (ADR 0015), whose resources deploy into the customer's own subscription
  rather than a publisher-run SaaS. A Dockerfile builds `cosmos serve` from source with the
  e-commerce example and a baked-in DuckDB demo dataset (no external database needed to try
  it), `entrypoint.sh` falls back to `--allow-anonymous` until `COSMOS_OIDC_ISSUER` is set, and
  `main.bicep` provisions a scale-to-zero Container App, a Key Vault, and a user-assigned
  managed identity with "Key Vault Secrets User" on it. `createUiDefinition.json` adds one
  wizard step for Microsoft Entra ID wiring. Validated end-to-end in a real subscription
  (ADR 0015's 2026-11-21 update): image build and push, Bicep deploy, and the actual wizard and
  post-deploy overview/side-menu chrome via a private Service Catalog Managed Application. Fixed
  along the way: the `AcrPull` role assignment now targets the registry's own resource group
  through `acr-pull-role.bicep` (a module; it previously defaulted to the deployment's own
  resource group, granting nothing useful), and a new `.dockerignore` keeps the build context
  from including `.venv`. Not done: a production `connections.yml` wired to Key Vault secrets,
  and the Partner Center listing itself.
- `cosmos export dbt` and `cosmos import dbt` carry offsets as MetricFlow's `offset_window`
  (DEC-36). The export writes a derived metric's `inputs: [{metric, offset}]` as the input's
  `offset_window` in the largest unit that holds the offset (`7 days` as `1 week`, `3 months` as
  `1 quarter`, `12 months` as `1 year`), so at every grain the engine accepts MetricFlow shifts
  whole periods, as the engine does, instead of each day; each exported offset is a warning
  naming `metric_time` and where MetricFlow differs (it joins a time spine, so it also returns
  periods without facts, returns grains the engine refuses, and applies `metric_time` filters
  after the shift, while the engine filters the facts first). The import reads `offset_window`
  in days, weeks, months, quarters and years as offsets in days or months, turns an aliased
  input read both shifted and unshifted into a helper metric `<metric>__<alias>`, and warns
  where the numbers differ, including a month or quarter window at a coarser grain. Still
  skipped with a warning: `offset_to_grain`, other units, a zero window, and offsets over a
  cumulative metric or a metric with offsets of its own. Offsets over a model without a time
  dimension are not exported. The re-imported example answers the offset reference queries
  (A35 to A38) with the hand-written SQL's numbers, and offsets of 1, 7 and 14 days and 1, 3
  and 12 months over two models return the native numbers at every grain, on DuckDB and every
  database configured in CI.
- A query explorer in the console (DEC-41), the read-only first slice of the phase-4 playground:
  pick a metric, dimensions, a time dimension and grain, filters (a dimension, an operator and a
  value; never SQL) and business rules, then run it or only show its SQL. It shows the result
  table, the generated SQL and the evidence envelope: rules, row filters and user context,
  fingerprints and caveats, with a link to the audited answer. It calls `POST /v1/query` and
  `POST /v1/sql` with the console's credential, so the same row filters apply and every run is
  audited like any API query. It is in the sidebar and in `Ctrl+K`, in English and Portuguese;
  the public demo explains that it needs `cosmos serve`.
- A social media agent for the project's LinkedIn page ([ADR 0014](docs/decisions/0014-social-media-agent.md)):
  on weekday eves it opens one pull request labelled `social` with the next business day's post, its
  visual and the source of every claim, under `marketing/linkedin/` (playbook, page copy, brand assets).
  Merging is the maintainer's approval, and the maintainer publishes; no agent posts.
- `cosmos import powerbi` reads period-over-period measures as offset inputs (DEC-35):
  `CALCULATE([m], SAMEPERIODLASTYEAR('Date'[Date]))`, `DATEADD('Date'[Date], -N, DAY | MONTH |
  QUARTER | YEAR)` and `PARALLELPERIOD('Date'[Date], -N, MONTH)` become a derived metric with
  `inputs: [{metric, offset}]` (`N days`, `N months`, `3N months`, `12N months`), and growth
  measures built on them, such as `DIVIDE([m] - [m PY], [m PY])`, come along as derived
  metrics. The date column must belong to an imported date table that the measure's table
  reaches through one imported relationship. Each imported measure gets one warning that names
  the time dimensions to query it by and the differences from DAX, which moves a set of dates
  where Cosmos moves the period start: a date filter that cuts a period, or a date table that
  ends inside one, gives DAX a partial earlier period while Cosmos filters the earlier period's
  facts too; other columns of the date table (a weekday) give different numbers; Power BI also
  shows periods without facts; and by day, where DAX clamps month ends, a month offset is
  refused. Adding or subtracting a shifted measure, or a ratio over one, gets a warning too (DAX
  counts BLANK as zero in `+` and `-`). `DIVIDE` with an alternate result other than `BLANK()`
  (`DIVIDE(a, b, 0)`) is imported with a warning that Cosmos returns NULL where DAX returns the
  alternate result, and `[A] / DIVIDE([B], [C])` now imports as a / (b / c). `PARALLELPERIOD` by quarter or year (the whole earlier quarter or year, even
  by month), forward shifts, other `CALCULATE` filters, the fact's own date column, shifts of a
  running total or of another shifted measure, and other units stay warnings. An equivalence
  test checks them against hand-written SQL and a model of DAX by day, week, month, quarter,
  year and by month and buyer, on DuckDB and every database configured in CI.

- `cosmos export dbt` writes running totals since the start of a period (DEC-31): a cumulative
  metric with `grain_to_date` over a `sum` or `count` measure becomes a MetricFlow `cumulative`
  metric with `cumulative_type_params: {grain_to_date: <period>, period_agg: last}`, which
  `cosmos import dbt` reads back as the same metric, so the example's `revenue_year_to_date`
  and `revenue_month_to_date` no longer need `--allow-metric-loss`. MetricFlow sums the facts
  from the start of each day's period up to the day, and `period_agg: last` keeps each coarser
  bucket's last day (MetricFlow's default, `first`, would keep its first day), so by the
  model's `agg_time_dimension` at day grain, and at every grain the engine accepts for the
  period, the buckets both return have the same numbers. A warning per metric says so and
  lists where they differ: MetricFlow also returns days after the first fact of a period that
  have no facts, answers the grains the engine refuses (coarser than the period, DEC-21, and
  weeks under a month, quarter or year, DEC-28), reads the facts from the start of the period
  when a time constraint starts inside it while the engine filters first, and always
  accumulates over `metric_time`. Running totals over `min` or `max` measures, without a period,
  or over a model without a time dimension stay refused, each with its reason. The re-imported
  example answers 30 reference queries (52 with its policies), A08, A09, A32 and A39 among them,
  and running totals for every period over `sum` and `count` measures of two models return the
  native numbers at every grain the planner accepts, with another dimension and with a time
  filter. The planner and the SQL of every request are unchanged
  ([interoperability](docs/interoperability.md#exporting-dbt)).
- Structured time semantics in the evidence (DEC-37): each entry of `metrics` carries a `time`
  block for cumulative and offset metrics (null for the others), so the time logic is no longer
  only inside the `formula` text. It holds `kind` (`grain_to_date` with its `period`, null for a
  running total over all time; `window` with the `window` as written and its `days`; or
  `offset` with its `shifts`, each the metric that reads an input at an earlier period, the
  input and the offset, through nested metrics too), the request's `time_dimension` and its
  `query_grain`, and `filters_applied`, which is `before` today: the request's filters, the
  row filters and a metric's own filter restrict the rows before the window or shift (a test on
  DuckDB checks the values, so a change to this order must update the field). Fields only; no SQL, number or hash
  changes ([architecture](docs/architecture.md#evidence-envelope)).
- Filters on metric values, first slice (DEC-29): a request (`POST /v1/query`, `POST /v1/sql`,
  the MCP tool `query`, `cosmos query` and `cosmos sql` with the repeatable `--metric-filter`)
  takes `metric_filters` such as `{revenue} > 1000`, which keep only the rows of the result
  whose metric values meet them, after aggregation at the requested grain. The row filters and
  the request's `filters` still apply to the facts first; `order_by` and `limit` apply to the
  rows kept. A condition compares one requested metric with a plain decimal number (`=`, `<>`,
  `<`, `<=`, `>`, `>=`) or tests `IS NULL` / `IS NOT NULL`, joined by `AND`; the text is parsed
  strictly and never reaches the SQL, and anything else (`OR`, parentheses, functions, strings,
  comments, exponents, an unrequested metric) is refused. Simple, ratio and derived metrics are
  allowed; requests with cumulative metrics or with inputs read at an earlier period are refused
  with `metric_filters` for now. The planner computes the result into a CTE and keeps the rows
  with an outer `WHERE` (SQL Server accepts `WITH` only at the top). The evidence lists the
  conditions in `metric_filters`, next to `policies.row_filters`, with a caveat that a sum of
  the rows kept is not the total. Reference cases A40 (a simple metric under a row filter, with
  the limit after the filter) and A41 (a ratio, with a null group) have hand-written SQL with
  `HAVING`; A42 and A43 are refusals; the randomized cross-database test draws 8 requests with
  metric filters from its own generator. The SQL of every request without `metric_filters` is
  unchanged ([semantic model](docs/semantic-model.md#filters-on-metric-values)).
- `cosmos export cube` writes rolling windows in days (DEC-30): a cumulative metric with
  `window: N days` over a `sum`, `count`, `min` or `max` measure becomes a measure of that type
  with `rolling_window: {trailing: N day, offset: end}`, so the example's
  `revenue_rolling_7_days`, `smallest_order_rolling_7_days` and `customers_rolling_30_days` are
  no longer refused. With `offset: end`, Cube's window for a day bucket is the N days ending on
  that day, the row's day included, as in Cosmos. `cosmos import cube` reads it back as the same
  window; a trailing window in days with `offset: start` or `leading` does not end on the row's
  day and is now skipped with a warning instead of being imported as a Cosmos window, and so
  is a trailing window over an `avg` or `count_distinct` measure (it would not validate in
  Cosmos); a skipped window leaves no `<name>__base` measure behind. The
  docs list where Cube's window differs: days without facts, grains coarser than a day, date
  filters (Cube reads the days before the range), a joined cube's day and rows with a null
  time. Ratio and derived metrics over a window and offsets stay refused. Tests: the
  re-imported example answers 30 reference queries (47 with its policies) with the
  hand-written SQL's numbers, A29, A30, A33 and A34 among them, and windows of 1, 7 and 30
  days over measures of two cubes return the native numbers by day, by day and another
  dimension, and with a time filter. The planner and the SQL of every request are unchanged.
- `cosmos export dbt` writes rolling windows in days (DEC-25): a cumulative metric with
  `window: N days` over a `sum`, `count`, `min` or `max` measure becomes a MetricFlow
  `cumulative` metric with `cumulative_type_params.window: N days`, which `cosmos import dbt`
  reads back as the same metric, so the example's `revenue_rolling_7_days`,
  `smallest_order_rolling_7_days` and `customers_rolling_30_days` no longer need
  `--allow-metric-loss`. Both windows cover the days D - (N - 1) to D; a warning per metric
  says where MetricFlow's numbers are the engine's (by the model's `agg_time_dimension` at day
  grain, on the days with facts) and where they differ: MetricFlow also returns days without
  facts and coarser grains, its time constraint does not cut the window while the engine
  filters the facts first, and it always windows over `metric_time`, never over another time
  dimension of the model. Running totals (`grain_to_date` or without a window), windows in other
  units, windows over a model without a time dimension, and ratio or derived metrics over a
  cumulative metric (the planner does not compute one inside another metric) stay refused,
  each with its reason; offset metrics too. The re-imported example answers 28 reference
  queries (44 with policies), A29, A30, A33 and A34 among them; windows of 1, 3, 7 and 30 days
  over four aggregations of two models return the native numbers by day, by day and another
  dimension, and with a time filter
  ([interoperability](docs/interoperability.md#exporting-dbt)).
- Date range of a time dimension for agents (DEC-24): the MCP tool `dimension_values` and
  `GET /v1/dimensions/{name}/values` now accept time dimensions and return
  `{min, max, distinct_days}` instead of a list of values: the first and last day holding rows
  of the dimension's model, as ISO dates, and how many distinct days do, so an agent knows
  which dates hold data before answering "last month" or "since launch". Days are the model's
  local days (its business `timezone`; model timestamps are local and never converted), the
  same days as a `__day` grouping, whose path the planner reuses; rows without a time hold no
  day. The caller's row filters apply, so a principal never learns the range of rows it cannot
  see; with no visible rows the answer is `null`, `null` and 0. Personal and sensitive time
  dimensions are refused, a grain (`ordered_at__month`) is refused, `limit` does not apply,
  and the evidence (with the `timezone`) and the `dimension_values` audit event are the same as
  for values. Tests compare with hand-written SQL on every database for DATE and TIMESTAMP
  columns, with a row filter and with no visible rows. The SQL of every existing request is
  unchanged.
- Freshness in member health (DEC-26, #66): `explain` (MCP and `GET /v1/explain/{name}`) and
  the console's member view now return `last_reconciled_at` and `last_tests_run_at` (ISO
  timestamps of the latest check run, null when never run), and the `reconciled` and
  `reconciliation_failed` reasons carry the run's `at`. A new optional project setting,
  `health: {max_age: 7 days}` (hours, days or weeks), makes a metric whose last reconciliation
  matched but is older than that `attention`, with the reason `reconciliation_stale`. Without
  the setting every state is as before. The console shows both timestamps on a member's page
  ([member health](docs/architecture.md#member-health)).
- Period-over-period metrics, first slice (DEC-18): a derived metric can read an input at an
  earlier period with `inputs: [{metric: revenue, offset: 1 month}]`, so `revenue_prev_month`
  and `revenue_mom_growth` (`({revenue} - {revenue_prev_month}) / {revenue_prev_month}`) are
  now in the example model and the retail pack, with `order_count_7_days_earlier`. The value
  for a period is the input's value for the period that starts the offset earlier, at the
  query's time grain; the rows are the periods with facts, and a period whose earlier period
  has none gets NULL (a count too). Offsets in days run by day (or by week in multiples of 7),
  offsets in months by month (or by quarter or year in multiples of 3 or 12); other units and
  grains, requests without exactly one time dimension, offsets of cumulative metrics and
  offsets over metrics that have offsets are refused, at validation or at query time. The
  planner adds one aggregate per offset and joins it on its period moved forward, so only
  period starts are shifted and no database clamps a month end. Reference cases A35 to A38
  (hand-written SQL that pairs months by number, across a year change and a month without
  orders), exact numbers on a table built for the edge cases, and draws of their own in the
  randomized cross-database test. The SQL of every existing request is unchanged. The Cube and
  dbt exports refuse these metrics for now, and Ossie keeps them only in the Cosmos extension
  ([semantic model](docs/semantic-model.md#period-over-period)).
- `cosmos import powerbi` reads rolling windows from `DATESINPERIOD` (DEC-23):
  `CALCULATE([m], DATESINPERIOD('Date'[Date], MAX('Date'[Date]), -N, DAY))` over a `sum`,
  `count`, `min` or `max` measure becomes a cumulative metric with `window: N days`. At day
  grain, the only grain the engine answers a window at, DAX's window ends at the row's day as the
  engine's does. A warning per measure names the day dimension to query it with (other date
  dimensions give different numbers) and the differences: grouping or filtering by other columns
  of the date table gives different numbers, since the DAX filter on the date column removes
  those filters while Cosmos keeps one window per value; Power BI also shows days without facts
  and coarser periods; and a date slicer does not cut its window. Other units, forward windows,
  other anchors (`LASTDATE`, `TODAY()`), extra filters, an unrelated date table, `avg` and
  `count_distinct` measures, and `DATESBETWEEN` stay warnings. Tests check the numbers against hand-written SQL on every database, by day and by
  day and buyer, with days without facts inside the windows and a fact without a date
  ([interoperability](docs/interoperability.md#importing-power-bi)).
- `cosmos export cube` carries row filters and sensitivity (DEC-20): each cube gets one
  `access_policy` for every role (`role: "*"`) with the model's row filters as `row_level`
  filters, `$user.<field>` as `{ securityContext.<claim> }`, and personal or sensitive
  dimensions as `member_level` excludes; `cosmos import cube` reads them back as the same row
  filters and sensitivity. Only filters with an exact Cube equivalent are written (`=`, `IN`, and
  `<`, `<=`, `>`, `>=` on numbers, joined by AND and OR); anything else, such as a filter that
  reads a business rule, `<>` (Cube's `notEquals` keeps null rows) or a function, is refused
  until `--allow-policy-loss`, which turns each one into a warning. The example no longer needs
  `--allow-policy-loss`. `cosmos import cube` fails closed too: a cube whose `access_policy`
  Cosmos cannot express (a role-specific or second policy, `notEquals`, a member of another
  cube, an exclude without `meta.sensitivity`, ...) is refused, since the import would grant
  more access than Cube did, until `cosmos import cube --allow-policy-loss`, which warns for
  each loss; two attributes that would become the same `$user` field are an error. Your Cube
  `checkAuth` must reject a security context that lacks an attribute the policies read, or holds
  a list (Cosmos denies those queries); the export warns about it. `member_level` hides personal
  and sensitive dimensions from every Cube user, while Cosmos only refuses them to agents. Not
  verified against Cube's runtime: whether `role: "*"` matches users with no roles, whether a
  policy is enforced through views and joins, and how Cube treats a missing or list
  `securityContext` attribute
  ([interoperability](docs/interoperability.md#exporting-cube)).
- `cosmos export cube` carries running totals (DEC-16): a cumulative metric with
  `grain_to_date` over a `sum` or `count` measure becomes a Cube measure with
  `rolling_window: {type: to_date, granularity: ...}`, and `cosmos import cube` reads it back as
  the same metric, so the example's year-to-date and month-to-date revenue no longer need
  `--allow-metric-loss`. Rolling windows in days, running totals over other aggregations or
  without `grain_to_date`, and ratio or derived metrics over a cumulative metric are still
  refused, each with its reason. The re-imported model answers the cumulative reference queries
  (A08, A09) with the hand-written SQL's numbers; Cube itself must be queried with the time
  dimension, and its date range reads rows back to the start of the period
  ([interoperability](docs/interoperability.md#exporting-cube)).
- `explain` over MCP and `GET /v1/explain/{name}` carry the member's `health` (DEC-15), so an
  agent about to quote a number can tell whether it is checked: `healthy`, `attention`,
  `failing` or `unchecked`, with the reasons (rule tests, last reconciliation). Metrics,
  measures, rules and processes have it, and so does the member a concept maps to. It is the
  console's computation, now shared in `cosmos_semantic.health`; the console is unchanged.
- Dimension values for agents (DEC-17): the MCP tool `dimension_values` and
  `GET /v1/dimensions/{name}/values` return the distinct values of a categorical or boolean
  dimension, each with the number of rows of the dimension's model that carry it (nulls included),
  most frequent first, then by value. An agent wanting "revenue in Brazil" no longer guesses
  `Brazil` against `BR`. The SQL comes from the planner, so the caller's row filters apply as in
  `query`; personal and sensitive dimensions are refused on every channel; time and number
  dimensions are refused; at most 100 values are returned (`limit` asks for fewer). Ties are
  broken by value in the engine, so every database keeps the same values at the cut-off; past
  10,000 distinct values the list is marked `truncated` and ties at that cut-off may differ.
  Each call is written to the audit log as a `dimension_values` event, which `replay` and the
  usage report ignore.
- Offline tests for BigQuery (EXTRA-2), with a fake `google.cloud.bigquery` client and no
  project or credentials: each query job's timeout, `maximum_bytes_billed`, `job_retry=None`
  and row limit; `load_bigquery` (Parquet, an explicit schema with times as `DATETIME`,
  `WRITE_TRUNCATE`, a missing dataset created); `cosmos bootstrap` reading
  `` `<dataset>`.INFORMATION_SCHEMA `` and `INT64`, `FLOAT64` and `BIGNUMERIC` as numbers; the
  `bigquery` block of `cosmos init`'s `connections.yml`; and `credentials_file`, read only from
  `options` and never logged.

### Changed

- `cosmos validate` and `cosmos check` refuse a metric whose offsets mix days (or weeks) with
  months (or years), its own or those of the metrics it uses (DEC-46): an offset in days runs
  by day or week and one in months by month, quarter or year, so no grain can answer it. Such
  a metric used to pass validation and fail on every query; the error now names both offsets
  and sits on the metric where the mix appears.
- Date filters no longer cut rolling windows short (DEC-34). A request filter on a rolling
  window's time dimension now chooses the output days, and each day's window still reads the
  N − 1 days before it, as in Power BI, Cube and MetricFlow; other filters (status, region, row
  filters) still apply to the facts first. **Filtered rolling-window queries change their numbers
  by design:** the first N − 1 days of a filtered range become full-window numbers instead of
  sums of the days kept (reference case A30 now expects them). The planner splits ranges (`>=`,
  `>`, `<`, `<=`, `BETWEEN`), equalities and `IN` lists on the time dimension (the column, or it
  at day grain or coarser), joined by `AND` and `OR`: the window reads its facts from a second
  daily aggregate, `<model>_agg_lookback_<N>_days`, whose lower bounds are moved back with each
  dialect's date addition (N days on the column, N − 1 at a grain), while the request's filters
  still choose the days; on the column itself an upper bound is read one day earlier, so a
  bound inside a day (`<= ... 12:00`) keeps that day's later facts in its window. Other shapes (`NOT`, `<>`, `NOT IN`, functions of the time dimension,
  the hour grain, `OR` with another member) keep today's behaviour and are documented. The SQL
  of every request without a filter on a rolling window's time dimension is unchanged (a test
  pins its `sql_hash` on every dialect). The evidence's `time.filters_applied` is `time_after`
  for rolling windows, or `before` when an unsplit filter cuts them: a new value, which
  unfiltered rolling-window queries now carry too (they had `before`); the Power BI and dbt
  export warnings no longer list date filters among the differences. Reference cases A44 (a
  `BETWEEN` range with a status filter), A45 (a date column, a 30-day window and a row filter),
  A46 (an `IN` list of days, a `min` window), A47 (a `NOT` filter that still cuts) and A48 (an
  upper bound at noon of a day with orders after it) have hand-written SQL; on Oracle,
  `CAST(... AS DATETIME)` in a request filter now becomes `TIMESTAMP`, and the randomized cross-database test draws 8 date-filtered window
  requests. Running totals (`grain_to_date`) and offsets still filter first; they are the next
  slices ([semantic model](docs/semantic-model.md#rolling-windows)).
- Rolling windows close the gaps of the #57 review (DEC-22). `cosmos validate`, `cosmos check`
  and every strict model load now refuse a cumulative metric with `window` over an `avg` or
  `count_distinct` measure, with the reason the query used to give; before, the model was valid
  and only a query of the metric was refused. No number changes and the SQL of existing requests
  is the same. The example model gains `smallest_order` (`min`), `customer_records` (`count`) and
  their rolling metrics `smallest_order_rolling_7_days` and `customers_rolling_30_days`, with
  reference cases A33 (null segments and null days under a row filter) and A34 (a `min` window).
  The randomized cross-database test draws rolling metrics at day grain of its own, and the TPC-H
  model gains `revenue_rolling_7_days` with case T08, so the baseline times the range self-join.

### Fixed

- The Power BI import tests skip their BigQuery cases on the emulator, which panics on them.
- `cosmos import cube` and `cosmos import dbt` skip a running total over an `avg` or
  `count_distinct` measure, with a warning naming it, instead of writing a model that
  `cosmos validate` then rejects (DEC-32). Since DEC-21 such a metric is invalid in Cosmos: an
  average or a distinct count to date cannot be accumulated from per-period values. Cube
  skips the measure with a `to_date` (or any other) `rolling_window`, with no `__base` measure
  left behind; dbt skips the cumulative metric and keeps its measure, using the validator's own
  condition. The metrics that use a skipped one (Cube `number` measures, dbt ratio and derived
  metrics), directly or through another, are skipped too, each with a warning naming what it
  depends on. The Power BI import already did this (#69). No SQL or number changes.

- A month-, quarter- or year-to-date metric queried by week is refused with an error instead of
  returning a wrong number (DEC-28). A week does not nest in a month, quarter or year, and the
  planner put each week in the period it starts in, so the week that crosses into a new period
  was counted in the old one: on the test data (600 customers, seed 7, anchored on 2026-11-16),
  `revenue_year_to_date` for the week of 2025-12-29 was 1,870,457.06, more than all of 2025's
  revenue (1,823,298.63), and any data gives more than the whole year's revenue there. The error says
  why and names the grains that work (day, month and up to the period). It shares one check
  with the refusal of a grain coarser than the period (DEC-21). Week-to-date metrics, running
  totals without `grain_to_date` and every request by day are unchanged; the SQL of every
  request still accepted is byte-identical. Derived metrics and offsets cannot wrap a
  cumulative metric, so no request reaches the number through them. Reference case A39
  (year-to-date by week, refused); the Cube and dbt notes now name the refusal
  ([semantic model](docs/semantic-model.md#period-to-date)).

  **Compatibility:** a request for a month-, quarter- or year-to-date metric with a time
  dimension at `__week` planned before and now fails; its numbers were wrong at period
  boundaries.

- Cumulative metrics no longer return silently wrong numbers (DEC-21). A `grain_to_date`
  metric (month-to-date, year-to-date) over a `min` or `max` measure now takes the minimum or
  maximum so far (`MIN`/`MAX OVER`); before, it summed the daily values, so "largest order so
  far this year" was a sum of daily maxima. Over an `avg` or `count_distinct` measure it is an
  error in `cosmos validate` and `cosmos check` and is refused by the planner, since an average
  or a distinct count to date cannot be rebuilt from daily values (a customer counted once per
  day); the same holds for a running total without `grain_to_date`. Queried at a grain coarser
  than its period (a month-to-date by quarter or year) it is refused instead of returning the
  quarter's total. `sum` and `count` cumulative metrics generate byte-identical SQL. `cosmos
  import powerbi` imports `TOTALYTD`, `TOTALQTD` and `TOTALMTD` over `min` and `max` measures
  as running minima and maxima, and reports the ones over an average or a distinct count as
  not imported. The example model gains the `max_order_value` measure and the
  `max_order_value_year_to_date` metric, with reference cases A31 (hand-written SQL) and A32
  (month-to-date by quarter, refused). The evidence formula of a running minimum or maximum
  says so (`running maximum of MAX(orders.amount) within each year`).

  **Compatibility:** a model with a cumulative metric over an `avg` or `count_distinct`
  measure passed `cosmos validate` before and now fails it; such a metric returned wrong
  numbers.

- Ossie import without the root `COSMOS_SEMANTIC` extension keeps the business time zone for
  every model (DEC-19). The export now copies `timezone` into every dataset's extension, not
  only those with row filters, and the fallback import reads it, refusing copies that disagree.
  Before, a model without row filters came back in UTC, so "today", month-to-date and the rule
  version in effect moved to the next day in the evening (New York, São Paulo).

## [0.4.0] - 2026-11-13

Import and export with other tools grow: Ossie and Cube export, `cosmos query --csv`, and more
Power BI measures. A TPC-H performance baseline, impact analysis and replay over REST and MCP, and
a supervised agent team are also new.

### Added

- Rolling-window cumulative metrics in days (DEC-14): `window: 7 days` on a `cumulative` metric
  aggregates the measure over the facts dated from D − 6 days to D, for each day D of a request
  at day grain (dbt MetricFlow's convention). Only days with facts appear, as with
  `grain_to_date`. `sum`, `count`, `min` and `max` measures are supported; `avg` and
  `count_distinct`, other units and other grains are refused with an error. The example model
  gains `revenue_rolling_7_days`, with reference cases A29 and A30.

- `cosmos query --csv` prints the result as CSV for spreadsheets and scripts: a header, then one
  line per row, with raw values and nulls as empty fields. Standard output carries only the CSV,
  and `--csv` with `--json` is an error. Contributed by @zheng-guannan577 in #24, the project's
  first external contribution.

- `cosmos import powerbi` imports `DISTINCTCOUNTNOBLANK` as a `count_distinct` measure, and
  flags every `DISTINCTCOUNT` measure in the import report: DAX counts BLANK as a value, while
  `count_distinct` ignores nulls, so the imported measure is one lower whenever the column has
  nulls. Contributed
  by @bfs2021 in #11 (fixes #4).

- `cosmos import powerbi` imports `SUMX` over the measure's own table as a `sum` measure whose
  `expr` is the row expression, when that expression is `+`, `-` and `*` over the table's
  numeric columns and numbers (for example `SUMX('Order Items', [quantity] * [unit_price])`).
  BLANK keeps its DAX meaning: `BLANK * x` is NULL, and `+`/`-` treat one missing side as zero.
  Division, functions, `RELATED`, `FILTER`, other tables and the other iterators stay warnings.

- `cosmos import powerbi` imports `AVERAGEX`, `MINX` and `MAXX` over the measure's own table as
  `avg`, `min` and `max` measures, with the same row expressions as `SUMX` (DEC-12). The row
  expression is NULL exactly where DAX gives BLANK, so the skipped rows match: a row with
  `BLANK + 5` counts as 5, a row with `BLANK * 5` is skipped. `avg` averages as a decimal on
  every database, as DAX does, even over integer columns. Division, functions, `RELATED`,
  `FILTER` and other tables stay warnings.

- A TPC-H model in `examples/tpch` and a performance baseline on DuckDB (DEC-4). Seven metric
  requests in the shapes of TPC-H queries (only one is exactly a TPC-H query, Q14's promotional
  revenue share), among them a ratio across two grains, have hand-written SQL: the default test
  run checks them at scale factor 0.01, and `uv run pytest -m perf tests/perf` times compiling
  each request, running the engine's SQL and running the hand-written SQL at scale factor 1
  (`COSMOS_TPCH_SF` picks another), and checks the results are equal. The data comes from
  DuckDB's `tpch` extension; without network access the tests are skipped, or fail with
  `COSMOS_REQUIRE_TPCH=1`. See "Performance baseline" in `docs/architecture.md`.

- A supervised team of AI agents for daily evolution ([ADR 0013](docs/decisions/0013-supervised-agent-team.md)): an
  orchestrator and four specialists in `.claude/agents/`, the project's working rules in
  `CLAUDE.md`, and a daily report, posted as an issue labelled `daily`, that the maintainer answers.

- `GET /v1/impact/{kind:name}` and the MCP tool `impact` expose `cosmos impact` to applications and
  agents: what a change to a metric, measure, rule, dimension, model, concept, system or process
  affects, grouped by owner, source systems and processes. Who queried the affected members, from
  the audit log, is personal data and is returned only to the subjects in `COSMOS_CONSOLE_ADMINS`
  and to the local anonymous user that `--allow-anonymous` creates (local development); for
  everyone else `consumers` is absent and `consumers_visible` is `false`. An unknown member is a
  `QueryError` (HTTP 400).

- The MCP server has a `replay` tool, the equivalent of `POST /v1/replay/{query_id}`: it re-runs
  one of the user's audited queries and tells whether the model, the SQL or the data changed.
  Only the user who ran a query can replay it; over MCP, another user's query gets the same
  error as an unknown `query_id`.

- `cosmos export ossie` writes the model as an Apache Ossie document (YAML, or JSON with
  `--format json`). It exports models, entities, dimensions, measures and the four metric types
  as datasets, keys, relationships, fields and `OSSIE_SQL_2026` metrics on each dataset. Metrics
  that span datasets (a naive reader could fan them out) and cumulative ones stay only in a
  `COSMOS_SEMANTIC` extension, from which `cosmos import ossie` restores the same authoring
  model. Row filters (with the user context they read) and `sensitivity` are exported in that
  extension and next to their dataset and field, and come back exactly, so a governed model
  such as the example exports without `--allow-policy-loss`. The glossary is exported too, with
  each concept's labels and definition as `ai_context` of the member it maps to. Business rules
  and business context are exported too (see the next entry).
  Round-trip and same-numbers tests on every database, including the row-filter and
  sensitivity reference queries ([interoperability](docs/interoperability.md#exporting-ossie)).

- `cosmos export ossie` exports business rules (`predicate`, `classification`, `derived`, with
  owner, effective dates, change notes, tests and every earlier version in `history`) and the
  business context (teams, systems, processes) in the `COSMOS_SEMANTIC` extension, and
  `cosmos import ossie` restores them exactly, so queries replayed as of a past date use the
  same rule version and give the same numbers. Glossary concepts that map to a rule are exported
  too. A row filter that reads a business rule is now exported with the rule (also copied next
  to its dataset, with the rules it depends on and the business time zone, for imports of
  documents whose root extension was dropped), so no model needs
  `--allow-policy-loss`; the flag is still accepted by `cosmos export ossie`, for
  compatibility, and has no effect. The round-trip test
  now runs all 48 reference cases. Teams, systems, processes (with `contact` and `owner`) and
  rule test values now leave with the exported file (DEC-10,
  [interoperability](docs/interoperability.md#exporting-ossie)).

- `cosmos export cube` writes the model as Cube static YAML: one cube per model, joins from the
  entities, dimensions (the primary key as a hidden dimension when none holds it), measures,
  simple metrics as measures with `filters`, and ratio and derived metrics as `number` measures,
  with a `1e0 *` factor so that division and AVG are real (division is null on a zero
  denominator), close to the planner's `CAST(x AS DOUBLE)`. `cosmos import cube` reads the export
  back with the same numbers in Cosmos. Metrics that span
  cubes are exported with a warning (Rule 3). Row filters and sensitivity fail closed unless
  `--allow-policy-loss` is given, and cumulative metrics and filters beyond the measure's own
  cube unless `--allow-metric-loss` is given. Business rules, the glossary, business context,
  user context and the time zone are listed as warnings on standard error; model timestamps are
  local, so Cube's query time zone should stay UTC. Round-trip and same-numbers tests, through
  the Cosmos importer and planner, on every database
  ([interoperability](docs/interoperability.md#exporting-cube)).

- `cosmos export dbt` writes the model as dbt Semantic Layer (MetricFlow) YAML (DEC-11, first
  slice): semantic models with entities, dimensions and measures (each with `create_metric`),
  and simple, ratio and derived metrics. Filters become
  `{{ Dimension('entity__dimension') }}`, and division in derived metrics and AVG get the Cube
  export's `1e0 *` factor. `cosmos import dbt --schema <schema>` reads the export back with the
  same numbers in Cosmos, and now also reads measure descriptions, owners from
  `config.meta.owner`, and `number` and `boolean` dimension types kept in
  `config.meta.cosmos_type`. Row filters and sensitivity fail closed unless
  `--allow-policy-loss` is given, and cumulative metrics, filters on a time dimension, a
  business rule or `$user`, and metrics that use one of these unless `--allow-metric-loss` is
  given; cumulative metrics come in a later slice. Where a metric filter matches no rows in a
  group, the engine returns 0 for a count, and MetricFlow no row (alone) or NULL (alongside
  other metrics), so ratio and derived metrics over a filtered count are refused the same way,
  and so is a filtered ratio that reaches a count unless it is two plain inputs on one model.
  Business rules, the glossary, business
  context, user context and the time zone are listed as warnings on standard error. Round-trip
  and same-numbers tests, through the Cosmos importer and planner, on every database
  ([interoperability](docs/interoperability.md#exporting-dbt)).

- The console pages every long list: the catalog (search, filters, sort and page in the address,
  so a link reproduces the view), audited answers, check runs and the usage tables, each sortable
  by column. `GET /v1/console/answers` and `GET /v1/console/runs` take `offset` next to `limit`
  and return `total`, so every answer in the audit log is reachable, not only the latest 50.
  `Ctrl+K` (`⌘K`) jumps to any metric, measure, rule, concept, process or page, and `/` searches
  the list on the page ([console](docs/console.md#find-your-way)).

### Changed

- Tests render CLI help as plain, unwrapped text everywhere, so a test reading `--help` behaves
  the same on CI, where Typer otherwise forces a coloured terminal (#25).

- The console has a new layout: a collapsible sidebar (a drawer on phones), a light, dark or
  system theme remembered in the browser, the Inter font self-hosted at build time, loading
  skeletons instead of a "Loading" line, a visible focus ring for keyboard users, and "Back"
  links that return to the filtered list. The public demo greets first-time visitors with three
  places to start.

## [0.3.0] - 2026-11-04

A read-only console for people who decide, and a live demo of it that needs no install. AI
suggestions are now validated on every database the model serves.

### Added

- A read-only console at `/console` ([ADR 0012](docs/decisions/0012-read-only-console.md),
  [docs](docs/console.md)), in English and Brazilian Portuguese, for people who decide rather
  than build:
  - metric health and ownership, with each number linking to the list behind it;
  - business processes as graphs colored by health;
  - the catalog with definitions, rule versions, reconciliations and impact;
  - audited answers with replay;
  - check history;
  - usage and cost (admins only, `COSMOS_CONSOLE_ADMINS`).

  Built with Next.js, React and Tailwind CSS as a static export that the wheel ships, and served
  by `cosmos serve`; installing is still one `pip install`.
- A public demo of the console on GitHub Pages (https://wiliamrosa.github.io/cosmos-semantic-platform/),
  rebuilt on every change to `main`. It needs no server: `console/demo/snapshot.py` runs the
  example model on synthetic data and writes each console view as JSON, and the demo build reads
  those files.
- `cosmos check` runs the rule tests and the reconciliation cases, appends the run to
  `COSMOS_RUNS_LOG`, and exits with 1 when something fails, so CI or cron can schedule it.
  `examples/ecommerce/reconciliations.yml` has four realistic cases, two of which diverge on
  purpose.
- `cosmos suggest` takes `--source` more than once and accepts a suggestion only if it runs on
  every source given, so SQL that one database accepts and another rejects is caught.
- `cosmos-semantic` as a second name for the `cosmos` command, so `uvx cosmos-semantic mcp ...`
  works, and a `server.json` for the official MCP registry.

### Changed

- Reconciliation cases no longer need `expect`: without it, a case passes when the legacy numbers
  match the governed metric.

### Fixed

- `cosmos suggest` runs classification and derived rules as dimensions of their model, instead
  of only compiling them; a rule bound to a column the table does not have is now rejected.

## [0.2.0] - 2026-11-04

Four more data sources: the whole test suite now passes on eight databases (DuckDB,
Postgres, SQL Server, MySQL, MariaDB, Oracle, Databricks and Snowflake), and CI runs the six
that fit in a container on every pull request.

### Added

- Snowflake as a data source (`snowflake` extra, [ADR 0010](docs/decisions/0010-snowflake-as-a-data-source.md)):
  key-pair, `connections.toml`, browser or password login, Arrow results, Monday weeks and ISO
  week numbers. The whole suite passes on a Snowflake warehouse; `cosmos bootstrap` reads its
  catalog.
- MySQL, MariaDB and Oracle as data sources (`mysql` and `oracle` extras,
  [ADR 0011](docs/decisions/0011-mysql-mariadb-and-oracle-as-data-sources.md)): MySQL and
  MariaDB through SQLAlchemy and PyMySQL, Oracle through python-oracledb in thin mode (no
  Instant Client). Time grains, null-safe joins and date arithmetic use each database's own
  functions, with weeks starting on Monday. The whole suite passes on MySQL 8.4, MariaDB 11.4
  and Oracle Database 23ai Free, which CI now runs on every pull request; `cosmos bootstrap`
  reads Oracle's catalog.
- Issue and pull request templates, a DCO check on pull requests, and the first issues marked
  `good first issue`.
- `cosmos suggest` keeps each rejected suggestion, as the model sent it, in the report.

### Changed

- The REST API and the MCP server report the installed package version instead of a fixed
  `0.1.0`.
- `cosmos demo-data` writes column types in the target database's dialect (for example
  `VARCHAR(200)` instead of `STRING` on Databricks), and loads `float64` as `BINARY_DOUBLE` on
  Oracle.

### Fixed

- A reference to a member whose expression is an operation is now parenthesized when it is an
  operand of another operator. `{orders.has_discount} = false` (with `has_discount` defined as
  `discount > 0`) printed `discount > 0 = FALSE`, a syntax error on DuckDB and Postgres;
  `NOT {x}` with `x = p OR q` printed `NOT p OR q`, a wrong result. Found by the first run of
  `cosmos suggest` against the Claude API.

## [0.1.0] - 2026-11-04

First public release. The whole test suite passes on DuckDB, Postgres, SQL Server and Databricks,
and on the lowest dependency versions this release allows.

### Engine and authoring format

- Own YAML authoring format with the dbt Semantic Layer vocabulary, `version: 1` and a JSON Schema
  (`cosmos schema`); `cosmos validate` checks references, entities, join paths and row filters.
- Planner with one aggregation per measure-owner model and many-to-one joins inferred from
  entities, so measures at different grains never multiply rows; one-to-many dimensions through a
  distinct bridge.
- Metric types `simple`, `ratio`, `derived` and `cumulative`; NULL-safe division; integer averages
  and divisions computed the same way on every database.
- "Today" pinned to the model's time zone or to the request's `as_of`, identically on every
  database.
- Connectors that return Arrow: DuckDB, Postgres (ADBC), SQL Server (SQLAlchemy) and Databricks
  (SQL warehouse, token or CLI profile).

### Ontology and security

- SKOS-style glossary with labels and synonyms per language, and business rules (`predicate`,
  `classification` with a decision table, `derived`) with owner, effective date and tests
  (`cosmos test`).
- Rule versions: a rule keeps its history, and a query uses the version in effect on its
  `rules_as_of` date.
- Row filters from the user context (`$user`), OIDC identity (Entra ID first) with claims mapped
  to the user context, and personal or sensitive data (`sensitivity`) never reaching AI agents.

### Verifiable numbers

- Evidence envelope on every answer (expanded formulas, rules with owner and test status, policies,
  data source, `as_of`, model, SQL and result hashes) and `cosmos replay` from the audit log.
- `cosmos reconcile`: a governed metric against legacy SQL or another model, with a diagnosis of
  the likely cause, proven against a "divergence zoo" of ten classic mistakes.
- `cosmos impact`: what a change to a rule, metric, measure, dimension, model, system or process
  affects, who owns it and who queried it; `--changes-from` for pull requests.
- `cosmos bootstrap`: a draft model from the database catalog, without AI.

### Business context

- Teams, systems and processes in the model; `cosmos graph` exports the knowledge graph as
  Mermaid, Graphviz DOT or JSON.
- `cosmos usage`: queries, denials, duration and estimated cost per metric, rule, user, agent and
  data source.
- `cosmos suggest` (optional `ai` extra): Claude suggests concepts, rules, metrics and
  descriptions; the engine validates each one and nothing is applied without review.
- `cosmos pack apply retail`: an industry pack mapped onto your tables by name and synonyms.

### Interfaces and interoperability

- REST API and MCP server (`search_concepts`, `explain`, `list_members`, `query`, `show_sql`),
  over stdio or HTTP with OAuth protected resource metadata.
- Import from dbt (latest and legacy specs), Apache Ossie, Cube (static YAML) and Power BI (`.bim`
  and TMDL), each with an equivalence test.
- Glossary export as SKOS/RDF (Turtle, JSON-LD, N-Triples) with `cosmos export skos` and
  `GET /v1/glossary`.
- `cosmos init` creates a starter project with the e-commerce example and a local DuckDB source.

[Unreleased]: https://github.com/WiliamRosa/cosmos-semantic-platform/compare/v0.9.0...HEAD
[0.9.0]: https://github.com/WiliamRosa/cosmos-semantic-platform/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/WiliamRosa/cosmos-semantic-platform/compare/v0.7.0...v0.8.0
[0.7.1]: https://github.com/WiliamRosa/cosmos-semantic-platform/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/WiliamRosa/cosmos-semantic-platform/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/WiliamRosa/cosmos-semantic-platform/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/WiliamRosa/cosmos-semantic-platform/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/WiliamRosa/cosmos-semantic-platform/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/WiliamRosa/cosmos-semantic-platform/releases/tag/v0.3.0
[0.2.0]: https://github.com/WiliamRosa/cosmos-semantic-platform/releases/tag/v0.2.0
[0.1.0]: https://github.com/WiliamRosa/cosmos-semantic-platform/releases/tag/v0.1.0
