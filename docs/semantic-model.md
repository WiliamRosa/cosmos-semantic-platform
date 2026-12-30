# Semantic model

Users write in our own YAML format, with the dbt Semantic Layer vocabulary (entities, dimensions, measures and metric types) and an ontology layer (SKOS glossary and business rules) on top. Our engine reads the model, plans each query and generates the source's SQL. dbt, Ossie and Cube models come in through import, and the same model can be exported to Ossie, Cube and dbt. See [ADR 0002](decisions/0002-dbt-inspired-authoring-format.md), [ADR 0004](decisions/0004-own-semantic-engine.md) and [ADR 0007](decisions/0007-connectors-sources-identity-and-import.md).

## Version and JSON Schema

Every file starts with `version: 1`. The format's JSON Schema lives in `schema/cosmos-semantic.v1.schema.json`, generated from the compiler's Pydantic models (`cosmos schema`). With it, VS Code and other editors validate and autocomplete the YAML without a plugin:

```yaml
# yaml-language-server: $schema=../../schema/cosmos-semantic.v1.schema.json
version: 1
```

The dbt vocabulary is kept so that dbt users can read a model right away, but Cosmos does not depend on dbt's format, which was reworked in 2026 and keeps the previous one as legacy.

## Full example

The complete, runnable model is in [examples/ecommerce/semantic](../examples/ecommerce/semantic). A shorter version:

```yaml
version: 1
timezone: America/New_York

semantic_models:
  - name: orders
    table: public.orders
    description: Sales orders, one row per order
    entities:
      - name: order
        type: primary
        expr: order_id
      - name: customer
        type: foreign
        expr: customer_id
    dimensions:
      - name: ordered_at
        type: time
      - name: status
        type: categorical
      - name: has_discount
        type: boolean
        expr: discount > 0
    measures:
      - name: order_count
        agg: count
      - name: revenue
        agg: sum
        expr: amount
        description: Gross order value
      - name: discounts
        agg: sum
        expr: discount

  - name: customers
    table: public.customers
    entities:
      - name: customer
        type: primary
        expr: customer_id
    dimensions:
      - name: region
        type: categorical
      - name: segment
        type: categorical
      - name: email
        type: categorical
        sensitivity: personal
    measures:
      - name: customer_count
        agg: count_distinct
        expr: customer_id
    row_filters:
      - name: by_region
        filter: "{region} = $user.region"

user_context:
  region:
    claim: region
    required: true

metrics:
  - name: completed_revenue
    type: simple
    measure: revenue
    filter: "{status} = 'completed'"
  - name: average_order_value
    type: ratio
    numerator: revenue
    denominator: order_count
  - name: net_revenue
    type: derived
    expr: "{revenue} - {discounts}"
  - name: revenue_month_to_date
    type: cumulative
    measure: revenue
    grain_to_date: month
```

## Elements

### Project settings

| Field | Required | Description |
| --- | --- | --- |
| `version` | Yes | Format version; currently `1` |
| `timezone` | No | Business time zone (IANA name). Defines "today" for `CURRENT_DATE` in rules and filters, identically on every data source. Default: UTC |
| `health.max_age` | No | How old a metric's last reconciliation may be, in hours, days or weeks (`7 days`), before its health is `attention` with `reconciliation_stale` instead of `healthy` ([member health](architecture.md#member-health)). Default: no limit |

### Semantic model

A table or view in the data source.

| Field | Required | Description |
| --- | --- | --- |
| `name` | Yes | Unique name in the project |
| `table` | Yes | Table or view in the source |
| `description` | No | Text for people and AI agents |
| `data_source` | No | Data source name, when there is more than one |
| `entities` | No | Keys that link models together |
| `dimensions` | No | Attributes to group and filter by |
| `measures` | No | Basic aggregations |
| `row_filters` | No | Filters applied according to the user context |

### Entities

Instead of declaring joins, users declare keys.

| Type | Meaning |
| --- | --- |
| `primary` | Identifies a row of the model; at most one model per entity name |
| `unique` | A unique value in the model that is not the primary key |
| `foreign` | A reference to another model's primary or unique entity |

A `foreign` entity in model A and the same `primary` or `unique` entity in model B form an edge of the join graph. The planner walks this graph, across several hops if needed (order items → orders → customers). An ambiguous path is an error. Dimensions on the "many" side of a relationship (order revenue by product category) are attributed through a bridge of distinct pairs: each order counts once per category it contains, never once per item.

### Dimensions

`type` accepts `categorical`, `time`, `number` and `boolean`. `expr` is optional; without it, the column with the same name is used. `sensitivity` accepts `personal` (personal data) and `sensitive` (sensitive personal data, such as health): these columns never reach an agent as raw values, only aggregated or masked.

`column_type` (time dimensions only) accepts `timestamp`, for a column that holds an instant in UTC rather than a date or a date and time without a time zone. It matters on BigQuery, where a `TIMESTAMP` does not compare with a `DATE` or `DATETIME`: the engine reads such a column as its date and time in UTC, `DATETIME(column, 'UTC')`, before any grain, filter, window or offset, so a `__day` grouping is a UTC day. `cosmos bootstrap` sets it on BigQuery `TIMESTAMP` columns; a BigQuery `DATETIME` or `DATE` column needs nothing. Other data sources ignore it (DEC-57).

`freshness` (time dimensions only, at most one per model, never on personal or sensitive data) states how recent the model's data must be (DEC-64):

```yaml
      - name: ordered_at
        type: time
        freshness:
          max_age: 1 day      # whole days or weeks
```

Every answer that reads the model then carries, in its evidence, `data_through`: the latest day with rows of the model, in the model's time zone, under the model's own row filters for the caller (and those of models its own filters need). Row filters that reach the model only through joins from other models do not apply: a caller restricted by a `customers` row filter sees the latest order day across all customers, as `dimension_values` already shows; when the answer applies such a filter, the entry lists it in `row_filters_not_applied` with a caveat (DEC-91). Only days up to the answer's `as_of` count. When `data_through` is more than `max_age` before the answer's `as_of`, the evidence adds a `stale_data` warning and caveat; the numbers are returned as usual. With `max_age: 1 day`, data through yesterday is fresh and data through the day before is stale. Without `freshness`, answers run no extra query and their evidence is unchanged. See [the evidence envelope](architecture.md#evidence-envelope). `cosmos check` with a data source records each declared model's `data_through` for the console's Fresh trust badge (DEC-116, [Checking a model in CI](ci.md#stale-data)); agents read the same judgment through the MCP tool `data_freshness` and `GET /v1/freshness` (DEC-129, [data freshness for agents](architecture.md#data-freshness-for-agents)).

Time dimensions accept a grain suffix in requests: `orders.ordered_at__day`, `__week` (ISO, starting on Monday), `__month`, `__quarter`, `__year` and `__hour`.

### Measures

`agg` accepts `count`, `count_distinct`, `sum`, `avg`, `min` and `max`. Measure names are unique in the project, and every measure can also be requested as a metric. `avg` is always a real average, even over integer columns.

### Metrics

| Type | Fields | Behavior |
| --- | --- | --- |
| `simple` | `measure`, optional `filter` | The measure, with an optional filter |
| `ratio` | `numerator`, `denominator`, optional `filter` and `denominator_over` | Real division, safe against zero; each side aggregated at its own grain. `denominator_over: all` divides by the total over all groups ([share of the total](#share-of-the-total)) |
| `derived` | `expr` with `{measure}` or `{metric}` references, optional `inputs` | Expression over already aggregated values; division is real and safe against zero. `inputs` reads references at an earlier period ([period over period](#period-over-period)) |
| `cumulative` | `measure`, and `grain_to_date` or `window` | Running total (or running minimum or maximum) within each period (`grain_to_date`), or over a rolling window (`window`); requires exactly one time dimension in the request |

Because the planner aggregates each measure at its own grain before combining them, ratios and derived metrics can use measures from different models without row multiplication.

Every metric also takes the optional fields `description`, `label`, `owner`, `format` ([display format](#display-format)) and `reconciliation` ([reconciliation tolerance](#reconciliation-tolerance)).

#### Share of the total

A ratio with `denominator_over: all` (DEC-79) computes its denominator without the request's grouping dimensions, so each row reads its share of the total: "each region's share of revenue" is one governed metric.

```yaml
metrics:
  - name: revenue_share
    type: ratio
    numerator: revenue
    denominator: revenue
    denominator_over: all
```

- **Numbers.** By `customers.region`, each row is the region's revenue divided by the revenue of all regions; the shares of the rows add up to 1 (a null region is a row of its own). Without dimensions, the share is the numerator over the denominator of the whole request.
- **Filters and row filters.** The request's `filters`, the metric's `filter` and the row filters apply to both sides. The denominator joins the models the request's dimensions reach, without grouping by them, so a row filter that restricts the numerator restricts the total too: a user who sees only the Midwest gets each segment's share of the Midwest's revenue. A row filter on a model the request does not reach applies to neither side, as for any metric (DEC-83): grouping only by an `orders` dimension gives shares of all regions' revenue, and the evidence lists the filter under `row_filters_not_applied` with a caveat.
- **SQL.** The denominator is a CTE of its own (`<model>_agg_total`), one row with no `GROUP BY`, CROSS JOINed to the grouped result; the division is the ratio's (`CAST(numerator AS DOUBLE) / NULLIF(total, 0)`), on every database. A ratio without `denominator_over` keeps exactly the SQL, and the `sql_hash`, it had before.
- **Evidence.** The metric's entry has `denominator_over: {"over": "all", "ignores": [...]}`, the request's dimensions its denominator ignores, and `caveats` says the denominator is computed over every row the filters and row filters keep.
- **First slice.** The numerator and denominator are measures, simple metrics or ratios, and no other metric uses a share. The planner refuses, with an error that says so, a share requested with `metric_filters`, `fill_periods`, cumulative metrics or metrics that read an input at an earlier period, and a share by a dimension reached through a one-to-many bridge (such as `products.category` for order revenue), whose groups can overlap. `explain-change` refuses shares. The Cube, dbt and Databricks exports do not carry them yet and list them among the metrics not exported; the Ossie export keeps them only in the Cosmos extension, with a warning, and `cosmos import ossie` restores them. A list of dimensions to ignore (instead of `all`) is not available yet.

Reference cases A90 to A93 check the numbers against hand-written SQL on every database: by order status, by segment for a Midwest user with a request filter (the row filter restricts the total), next to a metric of another model, and by quarter with a filter; A94 and A95 check two refusals.

#### Period to date

`grain_to_date` accumulates the measure from the start of each `day`, `week`, `month`, `quarter` or `year` up to each row of the request:

```yaml
metrics:
  - name: revenue_year_to_date
    type: cumulative
    measure: revenue
    grain_to_date: year
  - name: max_order_value_year_to_date
    type: cumulative
    measure: max_order_value   # agg: max
    grain_to_date: year
```

- **Measures.** `sum` and `count` add up from the start of the period; `min` and `max` take the minimum or maximum so far (`MIN`/`MAX OVER`), so "largest order so far this year" is the largest order, never a sum of daily maxima. `avg` and `count_distinct` are refused: an average or a distinct count of the period cannot be rebuilt from per-day values (a distinct customer would count once per day). `cosmos validate` and `cosmos check` report such a metric as an error, and the planner refuses to query it. Without `grain_to_date` or `window`, a running total since the beginning of the data follows the same rules.
- **Grains.** Query it with the time dimension at a grain that nests in the period: a week-to-date by day or week, a month-to-date by day or month, a year-to-date by day, month, quarter or year (`__hour` and a time dimension without a grain work too). Two kinds of grain are refused with an error. A grain coarser than the period: a month-to-date by quarter or by year would only be the quarter's or the year's total. A week under a month-to-date, quarter-to-date or year-to-date: a week does not nest in those periods, so the week that crosses into a new one (Monday 29 December 2025 to Sunday 4 January 2026) would be counted in the old one, and a year-to-date for that week could exceed the whole year's total. The error names the grains that work.
- **Days in the output.** A row appears for each period (and combination of the other requested dimensions) that has facts after the request's filters. [`fill_periods`](#periods-with-no-facts) (DEC-72), which returns the periods with no facts too, is not available with cumulative metrics yet.
- **Filters.** A request filter on the metric's time dimension chooses the output rows, and each row still reads its period from the start (DEC-48): "year-to-date revenue for October" (`{orders.ordered_at} >= DATE '2026-10-01'` by month) is the revenue since 1 January, not since 1 October, as in Power BI, Cube and MetricFlow. Every other filter (status, region, a row filter) restricts the facts first, as before. Each row's value is the one the request would give without its filters on the time dimension. In the SQL, the running total reads its facts from a second aggregate (`<model>_agg_from_<period>_start`) where each bound on the time dimension is widened: a lower bound is read at the start of the next period (`{orders.ordered_at} >= X` reads `DATE_TRUNC('year', ordered_at) + 12 months >= X` for a year-to-date), so the facts reach back to the start of the period of every row kept; an upper bound is read at the start of the row (`{orders.ordered_at} < Y` by month reads `DATE_TRUNC('month', ordered_at) < Y`), so a bound inside the last row keeps that row's later facts in its total, and at a grain whose periods hold whole rows (by day under `{orders.ordered_at__day} <= Y`) it stays as written. The original aggregate still chooses the rows.
  - **Shapes split and kept.** The same as for [rolling windows](#rolling-windows): comparisons, `BETWEEN` and `IN` lists on the time dimension, combined with `AND` and `OR`, are split; `NOT`, `<>`, `NOT IN`, a function of the time dimension, the `hour` grain, a comparison with another member and `OR` mixing the time dimension with another member still restrict the facts first, so the first period of the range totals only the facts kept. The metric's `time.filters_applied` in the evidence is `time_after`, or `before` when such a filter is present.
  - **Running totals over all time.** Without `grain_to_date` (and without `window`), there is no period start to read back to: every filter still restricts the facts first, and `time.filters_applied` is `before`.
- **Other dimensions.** Each combination of the other requested dimensions accumulates on its own.

#### Rolling windows

A rolling window aggregates the measure over the last N days, today included (or the last N weeks, read as 7N days, or the last N months at month grain, see [Months](#rolling-windows) below):

```yaml
metrics:
  - name: revenue_rolling_7_days
    type: cumulative
    measure: revenue
    window: 7 days
```

- **Range.** The value on day D aggregates the facts dated from D − (N − 1) days to D, both included: `7 days` on 10 March covers 4 to 10 March. This is dbt MetricFlow's `window` convention (`metric_time <= D` and `metric_time > D - N days`).
- **Days in the output.** As with `grain_to_date`, a row appears for each day (and combination of the other requested dimensions) that has facts after the request's filters; [`fill_periods`](#periods-with-no-facts) (DEC-72) is not available with rolling windows yet. Days without facts are not output, but they still count as days of the window, so the window is a calendar range, never "the last N rows". On the first days of the data the window simply has fewer days with facts. MetricFlow, which joins a time spine, also outputs days without facts whose window has some.
- **Filters.** A request filter on the window's time dimension chooses the output days, and each day's window still reads the N − 1 days before it, so the first days of the range have full windows (DEC-34): "7-day rolling revenue for the last 2 weeks" sums 7 days on every day, as Power BI, Cube and MetricFlow do. Every other filter (status, region, a row filter, a metric's own `filter`) restricts the facts first, as before. In the SQL, the window reads its facts from a second daily aggregate (`<model>_agg_lookback_<N>_days`) where each lower bound on the time dimension is moved back: `{orders.ordered_at} >= X` reads `ordered_at + N days >= X` (N, not N − 1, because the column may hold a time of day), and `{orders.ordered_at__day} >= X` reads the day of `ordered_at + (N − 1) days`. Upper bounds need no later facts, but the last day's window reads all of that day: on the column itself an upper bound is read one day earlier (`ordered_at - 1 day <= Y`), so a bound inside a day (`<= ... 12:00`) keeps the day and its whole window; at day grain or coarser an upper bound stays as written.
  - **Shapes split.** Comparisons (`>=`, `>`, `<`, `<=`, `=`), `BETWEEN` and `IN` lists between the time dimension (the column, or it at day, week, month, quarter or year grain) and values without references, such as dates or `CURRENT_DATE - INTERVAL '45' DAY`, in either order, combined with `AND` and `OR`. Conditions on other members may sit next to them under `AND`, in the same filter.
  - **Shapes kept as before.** Any other filter on the time dimension still restricts the facts before the window and cuts the first windows of its range: `NOT`, `<>`, `NOT IN`, a function of the time dimension (`EXTRACT`), the `hour` grain, a comparison with another member, and `OR` mixing the time dimension with another member. The evidence says which applied: the metric's `time.filters_applied` is `time_after`, or `before` when such a filter is present.
  - **The same for other time metrics.** Running totals with `grain_to_date` read their period from the start since DEC-48 ([period to date](#period-to-date)), and inputs read at an earlier period read that whole period since DEC-54 ([offsets](#period-over-period)).
- **Other dimensions.** Each combination of the other requested dimensions has its own window; a null value is a group of its own. A null day (a fact with no date) is a row whose value is null.
- **Measures.** `sum` and `count` add up over the window; `min` and `max` take the minimum or maximum of the window. `count_distinct` is recomputed over each window from the facts (DEC-49), never added up from daily values: a customer who buys on Monday and on Thursday counts once in the 7-day window that holds both days, so "weekly active customers" (WAU), "monthly active customers" (MAU) or "customers active in the last 30 days" are exact. `avg` is recomputed over each window from the facts too (DEC-60): the sum of the window's values over their count, never an average of daily averages, so a day with one order of 10 and a day with three orders of 40 average 32.5 over the two days, not 25. As in SQL `AVG`, a NULL value counts in neither the sum nor the count, and a window without a non-null value is NULL; the values are read as floating point, as the daily `avg` is, so no database divides integers.

  ```yaml
  metrics:
    - name: active_customers_30d
      type: cumulative
      measure: buyers        # agg: count_distinct, expr: customer_id
      window: 30 days        # or 4 weeks (28 days)
    - name: average_order_value_7_days
      type: cumulative
      measure: order_value   # agg: avg, expr: amount
      window: 7 days
  ```

  The e-commerce example (`examples/ecommerce`) defines this metric, and the randomized
  cross-database test (`tests/test_cross_db.py`) draws it by day on random requests, beside
  other windows and metrics, by other dimensions and with filters on the time dimension.

  Everything above holds for both: the output days, a filter on the time dimension that chooses the days while each window still reads the N − 1 days before them (DEC-34), the other filters and the row filters that restrict the facts first, the other dimensions (null-safe), a null day whose value is null, and windows in weeks. The evidence marks such a window with `time.from_facts: true`, and its formula reads `COUNT(DISTINCT ...) recomputed over the 30 days ending on each day`, or `SUM(orders.amount) / COUNT(orders.amount) recomputed over the 7 days ending on each day` for an average. The dbt and Cube exports refuse it as metric loss (`--allow-metric-loss` drops it with a warning), and the dbt, Cube and Power BI imports skip such a window with a warning, until their numbers are checked against the engine's.
- **Weeks.** A window in weeks is read as 7 days per week (DEC-27): `1 week` is `7 days`, `2 weeks` is `14 days`, singular or plural. It runs where the window in days runs (day grain only) and gives exactly its SQL, and so its `sql_hash`; the evidence (`time.window`, the formula) and the catalog keep the window as written, with the days in `time.days`. The dbt export writes it in weeks (`window: 2 weeks`, 14 days in MetricFlow) and its import reads it back as `2 weeks`; the Cube export writes its days (`trailing: 14 day`), because Cube does not render a week interval on every database, so a Cube round trip gives `14 days`, with the same numbers.
- **Months.** A window in months (DEC-59), such as `3 months` (trailing 3 months) or `12 months` (last 12 months), singular or plural, is queried with the time dimension at month grain (`orders.ordered_at__month`): the value of month M combines the months M − (N − 1) to M, both included, so `3 months` on March covers January to March, and on January it reads November and December of the year before.

  ```yaml
  metrics:
    - name: revenue_rolling_3_months
      type: cumulative
      measure: revenue
      window: 3 months
  ```

  The window is a range of calendar months, never "the last N rows": a month without facts is not output, but it is still a month of every window that spans it. Everything else holds as for days: the other dimensions (null-safe), a null month whose value is null, and filters. A filter on the time dimension chooses the output months, and each month's window still reads its N whole months, the months before the range and the parts of the first and last months that a bound inside them cuts included; in the SQL, the monthly aggregate reads its facts from `<model>_agg_lookback_<N>_months`, where a lower bound reads `trunc(ordered_at, month) + N months` (N − 1 at month, quarter or year grain) and an upper bound on the column or at day or week grain reads `trunc(ordered_at, month)`. `sum` and `count` add up and `min` and `max` take the extreme of the monthly values; `count_distinct` and `avg` are refused for a window in months (the model is invalid), since a window in months is not recomputed from the facts yet (a window in days or weeks over them is, DEC-49 and DEC-60). A window in months queried at another grain (day, week, quarter, year, or the column without a grain) is refused. The evidence records `time.window` as written (`3 months`), `time.days` null and `time.months` (3), and the formula reads `SUM(orders.amount) over the 3 months ending on each month`. The dbt, Cube and Databricks exports refuse such a metric as metric loss (`--allow-metric-loss` drops it with a warning), and the dbt and Cube imports read a window in months only where the source tool reads the same calendar months (DEC-69): MetricFlow's `window: 3 month` over a time dimension with `time_granularity: month`, and Cube's `trailing: 2 month, leading: 1 month, offset: start`; elsewhere they skip it with a warning that names the difference, with the metrics that use it ([Interoperability](interoperability.md)).
- **Supported for now.** Windows in days or weeks (`1 day`, `7 days`, `30 days`, `1 week`, `2 weeks`), queried with the time dimension at day grain (`orders.ordered_at__day`), and windows in months (`1 month`, `3 months`, `12 months`) over `sum`, `count`, `min` or `max` measures, queried at month grain (`orders.ordered_at__month`). Other units, a window of zero and other grains are refused with an error.
- **SQL.** The daily (or monthly) aggregate is joined to itself on the date range (for months, `prev.month <= cur.month AND prev.month + (N − 1) months >= cur.month`, on month starts, so no database clamps a day), with no window frame, so the same SQL shape runs on every data source (SQL Server has no `RANGE` frame with an interval). A distinct-count window joins each output day instead to a facts CTE (`<measure>_facts`, or `<measure>_facts_lookback_<N>_days` under a date filter it widens): the distinct values of each day and combination of the other dimensions, read under the same filters and row filters, and counts `COUNT(DISTINCT ...)` over the N days of the window. Its cost grows with the output days times N times the distinct values of a day, so a 30-day window costs more than a 7-day one, and both more than a window of sums. An average's window joins each output day to a facts CTE of the same names holding, for each day and combination of the other dimensions, the sum (`<measure>_sum`, cast to floating point) and the count (`<measure>_count`) of the non-null values, and divides the window's sum by its count (`NULLIF(..., 0)`, so an empty count is NULL); it costs about as much as a window of sums. Requests without such a window keep their SQL and `sql_hash`.

#### Period over period

A derived metric can read a reference at an earlier period: list it in `inputs` with an `offset`. The other references of `expr` are read at the same period.

```yaml
metrics:
  - name: revenue_prev_month
    type: derived
    expr: "{revenue}"
    inputs:
      - metric: revenue       # a measure or a metric referenced in expr
        offset: 1 month
  - name: revenue_mom_growth
    type: derived
    expr: "({revenue} - {revenue_prev_month}) / {revenue_prev_month}"
```

To read the same reference both shifted and unshifted in one expression, give the shifted input an `alias` and use the alias in `expr` (DEC-44); `{revenue}` is still read at the same period:

```yaml
metrics:
  - name: revenue_yoy_growth
    type: derived
    expr: "({revenue} - {revenue_year_before}) / {revenue_year_before}"
    inputs:
      - metric: revenue
        offset: 12 months
        alias: revenue_year_before   # how expr reads revenue 12 months earlier
```

The numbers are those of the same growth written over a second metric, as `revenue_mom_growth` above. Several inputs can read one metric at different offsets, each with its own alias (`{metric: revenue, offset: 1 month, alias: revenue_m1}`, `{metric: revenue, offset: 12 months, alias: revenue_m12}`). An alias is a name like a metric's (lowercase letters, digits and `_`, starting with a letter or `_`); it must be used in `expr`, name a single input, and not be the name of a measure or metric of the project, so `{alias}` always reads one thing. A metric listed twice in `inputs` needs an alias on its inputs. Without an alias an input is read by its metric's name, and every `{metric}` in `expr` is shifted, as before.

- **Value.** The value for a period is the input's value for the period that starts the offset earlier, at the query's time grain: by month, `revenue_prev_month` for March is the revenue of February, and for January the revenue of the December before. The input is aggregated at the query's grain first, then its period start is moved, so a month end never has to be clamped (31 March minus a month does not exist), and `1 month` means the previous calendar month whatever its length.
- **Grains.** The offset must be a whole number of periods of the request's time grain: an offset in months runs by month, by quarter in multiples of 3 months and by year in multiples of 12; an offset in days runs by day, and by ISO week in multiples of 7 days. Weeks are read as 7 days and years as 12 months (DEC-46): `2 weeks` runs where `14 days` does, `1 year` where `12 months` does, and gives the same SQL; the evidence (`time.shifts`, the formula) keeps the offset as written. Anything else is refused with an error: `1 month` by day (which day is "a month before" 31 March is where databases disagree), by week or by quarter, `7 days` by month, any offset by hour or on a time dimension without a grain.
- **Rows.** As with cumulative metrics, [`fill_periods`](#periods-with-no-facts) (DEC-72) is not available with offsets yet: a row appears for each period (and combination of the other requested dimensions) that has facts after the request's filters, for any of the requested metrics, the offset inputs included before they are shifted. A period whose earlier period has no facts gets NULL, even for a count, and so does a growth computed from it; a period without facts is not output, so the month after the last month of data does not appear. A row whose period is null (a fact without a date) gets NULL too.
- **Filters.** A request filter on the request's time dimension chooses the output rows, and each input read at an earlier period still reads the whole earlier period of every row kept, before the filter's range too (DEC-54): "revenue vs last month" over the last 90 days (`{orders.ordered_at} >= CURRENT_DATE - INTERVAL '90' DAY` by month) gives the first month of the range the revenue of the month before it, as Power BI's `PARALLELPERIOD`, Cube and MetricFlow do on whole periods. Every other filter (status, region, a row filter, a metric's own `filter`) restricts the facts first, the earlier period's included. Each row's shifted value is the one the request gives without its filters on the time dimension; the unshifted inputs keep the filters, so a filter that starts inside the first month cuts that month's revenue but not the month before it, and its growth compares the two. In the SQL, the aggregate of the inputs read N earlier (`<model>_agg_offset_<N>_<unit>`) reads each bound on the time dimension on the row a fact is read for, its period moved forward by the offset: an upper bound at that row's start (`{orders.ordered_at} < Y` by month, 1 month back, reads `DATE_TRUNC('month', ordered_at) + 1 month < Y`), a lower bound at the start of the period after it (`{orders.ordered_at} >= X` reads `DATE_TRUNC('month', ordered_at) + 2 months >= X`), and a bound at a grain whose periods hold whole rows (by month under `{orders.ordered_at__year} = X`) at the row's start too. The rows come from the model's aggregate under the request's own filters (with no measure, `<model>_agg`, when no input reads the model unshifted), so the earlier period adds no rows. The shapes split are those of [rolling windows](#rolling-windows) (comparisons, `BETWEEN` and `IN` lists on the time dimension at any grain from day to year, combined with `AND` and `OR`); `NOT`, `<>`, `NOT IN`, a function of the time dimension, the `hour` grain, a comparison with another member, `OR` mixing the time dimension with another member, and a filter on another time dimension still restrict the facts first, so the first period of the range has no earlier period. The metric's `time.filters_applied` in the evidence is `time_after`, or `before` when such a filter is present. Each combination of the other requested dimensions is shifted on its own.
- **Requests.** A metric that reads an offset, directly (`revenue_prev_month`, `revenue_yoy_growth`) or through another metric (`revenue_mom_growth`), needs exactly one time dimension in the request.
- **Supported for now.** Offsets in days, weeks, months and years, singular or plural (`1 day`, `7 days`, `2 weeks`, `1 month`, `12 months`, `1 year`). Other units (`1 quarter`, `12 hours`), an offset of zero, an input not referenced in `expr` or listed twice, an offset of a cumulative metric, an offset over a metric that has offsets of its own, and a metric whose offsets, its own or those of the metrics it uses, mix days or weeks with months or years (no grain answers both; DEC-46) are errors in `cosmos validate` and `cosmos check`; the planner refuses them too. An expression reads the same reference both shifted and unshifted through an input's `alias` (DEC-44); an alias that is not used in `expr`, names two inputs or is the name of a measure or metric is an error too. `cosmos export cube` writes them as Cube multi-stage measures with a prior `time_shift`, which `cosmos import cube` reads back (DEC-51; Cube shifts each row's time, so at the grains the planner accepts the numbers agree, [where they differ](interoperability.md#cube-offsets)), and Ossie keeps them only in the Cosmos extension; `cosmos import powerbi` reads `SAMEPERIODLASTYEAR`, `DATEADD` and `PARALLELPERIOD` by month as offsets ([where they differ from DAX](interoperability.md#importing-power-bi)). `cosmos export dbt` writes them as MetricFlow's `offset_window` and `cosmos import dbt` reads it back (DEC-36); MetricFlow (0.210 and later) shifts whole periods at a grain not coarser than the window's unit and each day of its time spine otherwise, so the export writes each offset in the largest unit that holds it, and it returns periods without facts ([where they differ](interoperability.md#offsets)).
- **SQL.** One aggregate per model and offset, grouped like the others at the query's grain, joined to the spine of dimension values on its period moved forward by the offset (`DATEADD`, `+ INTERVAL`, `NUMTOYMINTERVAL` in Oracle), with plain equality on the period and null-safe equality on the other dimensions.

#### Reconciliation tolerance

`cosmos reconcile` and the reconciliation cases of `cosmos check` compare the governed value of each row with the legacy one. By default they agree only when they are equal up to float noise (an absolute difference of `1e-6` or a relative one of `1e-9`), so a legacy report rounded to cents or to thousands always differs. A metric can declare how close is close enough:

```yaml
metrics:
  - name: net_revenue
    type: derived
    expr: "{revenue} - {discounts}"
    reconciliation:
      abs_tolerance: 0.01     # the finance report rounds to cents
      rel_tolerance: 0.001    # or is within 0.1% of the governed value
```

- **Agreement.** A legacy value agrees when it is within `abs_tolerance` of the governed value, or within `rel_tolerance` times the larger of the two (`math.isclose`). A field left out keeps its default, so `abs_tolerance: 0.01` alone still allows the default relative difference of `1e-9`.
- **Validation.** Each tolerance is a non-negative, finite number; strings, booleans and unknown keys are refused, and `reconciliation` needs at least one of the two fields.
- **Where it applies.** The tolerance of the reconciled metric decides matched and differing rows in `cosmos reconcile` (against SQL, another model or a report's CSV), the pass or fail of each `cosmos check` case, and so the metric's health. The likely-cause probes compare within it too, so a cause is still found when the legacy report is also rounded. A measure reconciled on its own always uses the default.
- **What the output states.** The reconcile report has `tolerance` (`abs_tolerance`, `rel_tolerance` and `source`: `metric` or `default`), `rows.within_tolerance` (matched rows that are not equal), `tolerated` (up to five of them) and a `difference` (legacy minus governed) on each example. Each check run case records its `tolerance`, health's `reconciled` and `reconciliation_failed` reasons carry it when it is the metric's own, and the evidence of a query lists it under the metric as `reconciliation`.
- **Hashes.** A metric without `reconciliation` serializes as before, so the model hash, the generated SQL and the evidence of existing models do not change. Declaring a tolerance changes the model hash (as any change to the model does) but not the SQL.

#### Display format

A metric can declare how its values are displayed (DEC-162), so the console, agents and other clients show `R$ 1.234,50` or `12.3%` instead of `1234.5` or `0.123`:

```yaml
metrics:
  - name: average_order_value
    type: ratio
    numerator: revenue
    denominator: order_count
    format: { type: currency, currency: BRL, decimals: 2 }
  - name: discount_rate
    type: ratio
    numerator: discounts
    denominator: revenue
    format: { type: percent, decimals: 1 }
```

| Field | Required | Description |
| --- | --- | --- |
| `type` | Yes | `number`, `integer` (no decimals), `percent` (the value is a fraction: `0.25` displays as 25%; a metric already on a 0 to 100 scale, such as `100.0 * a / b`, should use `number` instead, or it would display 100 times too large) or `currency` |
| `currency` | For `currency` only | ISO 4217 code in upper case, such as `BRL`, `USD` or `EUR` |
| `decimals` | No | Digits after the decimal point, 0 to 10. Default: the display's own (the currency's minor unit, such as 2 for `BRL` and 0 for `JPY`; up to 2 for `number`; up to 1 for `percent`) |

- **Metadata only.** The format never changes the number computed or the SQL generated: the API returns the full value, and only its display is rounded. The CSV download and the evidence's result hash keep the value as it came.
- **Validation.** An unknown `type`, a `currency` format without `currency`, a code that is not an active ISO 4217 currency (`brl`, `BRR`, `REAL`), `currency` on another type, `decimals` outside 0 to 10 or not an integer, `decimals` above 0 on `integer` and unknown keys are refused by `cosmos validate`, `cosmos check` and the loader, with the file and the reason.
- **Percent on a 0 to 100 scale.** `cosmos validate` (and the console's draft validation) warns about a metric with `type: percent` whose expression already multiplies by 100, such as a derived metric's `expr: "100.0 * {discounts} / {revenue}"`, or the `expr` of the measure a simple or cumulative metric aggregates or of a ratio's numerator (`discount * 100`), since it would display 100 times too large (DEC-172). Text in SQL comments (`-- ...` and `/* ... */`) and in string literals is not read, and a 100 that is a divisor, as in `{points} / 100 * {base}` or `{points} / 100.0` (a percentage converted back to a fraction), is not flagged (DEC-184). It is a warning, not an error: use `type: number`, or remove the `* 100`. Filters and a ratio's denominator are not read.
- **Where it is stated.** Each metric column of a query result (`POST /v1/query`, the MCP tool `query`) carries `format`, and so does the metric's entry in the evidence (`metrics[].format`), `GET /v1/members` and the MCP tool `list_members`, `GET /v1/explain/{name}` and the MCP tool `explain`, and the console catalog. The console's Explore page renders each value with it (`Intl.NumberFormat`, in the console's language) and the catalog lists it next to the metric type. A metric without `format` has no `format` key anywhere, so existing answers keep their shape.
- **Hashes.** A metric without `format` serializes as before, so the model hash, the generated SQL and the evidence of existing models do not change. Declaring a format changes the model hash (as any change to the model does) but not the SQL.
- **Exports.** `cosmos export cube` writes it as Cube's named measure format (DEC-173; see "Display formats" in [exporting Cube](interoperability.md#exporting-cube)). `cosmos export ossie` writes it in a `COSMOS_SEMANTIC` extension on the metric and `cosmos export dbt` as `config.meta.format` (DEC-180); `cosmos import ossie` and `cosmos import dbt` read it back (see [exporting Ossie](interoperability.md#exporting-ossie) and [exporting dbt](interoperability.md#exporting-dbt)).
- **Imports.** `cosmos import powerbi` reads a measure's `formatString` into the imported metric's `format` (DEC-179; see "Display formats" in [importing Power BI](interoperability.md#importing-power-bi)).
- **Not yet.** Measures take no format; the Databricks export does not write it yet, Cosmos has no Power BI export, and `cosmos import cube` does not read Cube's `format` back.

### Expressions

Every expression of the model (dimension, measure and entity `expr`, metric and measure filters, row filters, derived metric `expr`) and every expression string in a request's `filters` is written in standard SQL, whatever the data source (DEC-53). The engine reads it as standard SQL and writes it in the source's dialect through SQLGlot, so one model gives the same numbers on every database:

- **Identifiers and strings.** Double quotes delimit an identifier (`"status"`, written `` `status` `` on MySQL, MariaDB, Databricks and BigQuery and `[status]` on SQL Server); single quotes delimit a string, and a quote inside a string is doubled (`'O''Brien'`).
- **Backslashes.** A backslash in a string is an ordinary character: `'a\_b%'` is those five characters on every database, as a LIKE pattern too, where the backslash escapes the `_` on the databases whose LIKE escapes with a backslash by default (all but SQL Server, Oracle and Trino, where LIKE has no default escape). The engine writes the backslash the way each dialect needs (`'a\\_b%'` on MySQL, MariaDB, Databricks and BigQuery).
- **Dialect syntax.** An expression standard SQL cannot read, such as T-SQL brackets (`[order status]`), MySQL backticks or a quote escaped with a backslash (`'O\'Brien'`), is read in the source's dialect, as before DEC-53. Such a model works only on that source.
- **Case.** A double-quoted name is case-sensitive, as in standard SQL: on Oracle and Snowflake, which fold unquoted names to upper case, `"status"` is not the column `STATUS`.

An expression that does not parse is an error with the expression's text (`cosmos validate` for the model; HTTP 400 or an MCP tool error for a request). So is an expression nested too deeply for the parser (a few dozen parentheses) or longer than 50,000 characters; those messages show only its first 200 characters. Before DEC-53, expressions were read in the source's dialect: MySQL, MariaDB, Databricks and BigQuery read `"status"` as a string, Databricks wrote `'O''Brien'` as `CONCAT('O', 'Brien')` and BigQuery refused it in a dimension or measure, and BigQuery and Snowflake dropped the backslash of a LIKE pattern. Reference cases A63 to A65 (in `tests/test_reference.py`) check request filters, a dimension and a metric filter with these forms against hand-written SQL on every database.

### Row filters

`row_filters` use `{dimension}` or `{model.dimension}` for model members and `$user.<field>` for the user's token claims. All of a model's filters apply whenever the model participates in a query, and only then: a `customers` filter does not restrict revenue alone, which reads `orders` only. Declare the filter on `orders` too (`{customers.region} = $user.region`) to restrict it; the engine adds the join. `cosmos validate` warns about each model with measures that joins a model with row filters while none of its own filters reaches it, and the evidence of an answer lists the caller's row filters it does not touch in `policies.row_filters_not_applied` (DEC-83, [architecture](architecture.md#engine-behaviors-the-model-must-take-into-account)).

### User context

`user_context` declares each `$user` field and the token claim it comes from, because each identity provider uses different names. If a required claim is missing, the query is denied.

```yaml
user_context:
  region:
    claim: region        # claim name in the provider's token
    required: true       # without it, the query is denied
```

## Glossary (SKOS)

The glossary describes business concepts in the style of [SKOS](https://www.w3.org/TR/skos-reference/), the W3C standard for vocabularies. Each concept points to the model member or rule that defines it. Labels and synonyms can be in several languages, so agents find concepts from questions in Portuguese or English. See [ADR 0006](decisions/0006-ontology-in-the-mvp.md).

```yaml
glossary:
  - concept: customer
    pref_label: { pt: Cliente, en: Customer }
    alt_labels: { pt: [comprador, consumidor], en: [buyer] }
    definition: Registered person or company that can place orders
    maps_to: entity:customer

  - concept: active_customer
    pref_label: { pt: Cliente ativo, en: Active customer }
    alt_labels: { pt: [cliente recorrente, comprador ativo], en: [active buyer] }
    broader: customer
    definition: Customer with a purchase in the last 90 days
    maps_to: rule:active_customer

  - concept: net_revenue
    pref_label: { pt: Receita líquida, en: Net revenue }
    alt_labels: { pt: [faturamento líquido] }
    definition: Gross revenue minus discounts
    maps_to: metric:net_revenue
```

| Field | SKOS equivalent | Use |
| --- | --- | --- |
| `concept` | Concept identifier | Unique name in the project |
| `pref_label` | `skos:prefLabel` | Official name, per language |
| `alt_labels` | `skos:altLabel` | Synonyms the agent recognizes |
| `definition` | `skos:definition` | Natural-language definition |
| `broader` | `skos:broader` | "Is a kind of" hierarchy |
| `related` | `skos:related` | Link between concepts without hierarchy (optional) |
| `maps_to` | Own extension | Links the concept to `entity:`, `dimension:`, `metric:`, `measure:` or `rule:` |

## Business rules

Business rules are logic with an owner, a version and tests, reusable across models. Each rule becomes a virtual dimension on every model in `applies_to`.

```yaml
business_rules:
  - name: active_customer
    kind: predicate
    owner: sales-leadership
    effective_from: 2026-07-01
    change_note: Window widened from 60 to 90 days to match the quarterly sales cycle
    description: Customer with a purchase in the last 90 days
    inputs:
      last_purchase: time
    logic: "{last_purchase} >= CURRENT_DATE - INTERVAL '90' DAY"
    applies_to:
      - model: customers
        bind: { last_purchase: last_order_at }
    tests:
      - given: { last_purchase: 2026-10-01 }
        today: 2026-10-16
        expect: true
      - given: { last_purchase: 2026-05-01 }
        today: 2026-10-16
        expect: false
    history:
      - effective_from: 2026-01-01
        description: Customer with a purchase in the last 60 days
        logic: "{last_purchase} >= CURRENT_DATE - INTERVAL '60' DAY"
        tests:
          - given: { last_purchase: 2026-05-01 }
            today: 2026-06-15
            expect: true

  - name: order_size_band
    kind: classification
    owner: sales-leadership
    effective_from: 2026-01-01
    inputs:
      amount: number
    decision_table:
      - when: "{amount} >= 5000"
        then: Large
      - when: "{amount} >= 1000"
        then: Medium
      - otherwise: Small
    applies_to:
      - model: orders
        bind: { amount: amount }
```

| `kind` | Result | Becomes in the engine | Typical use |
| --- | --- | --- | --- |
| `predicate` | True or false | Boolean dimension and named filter | `filters: ["{rule.active_customer}"]` in a request or metric |
| `classification` | A category | Categorical dimension (`CASE WHEN`) | `dimensions: ["orders.order_size_band"]` |
| `derived` | A value | Numeric dimension | `filters: ["{orders.order_net_value} > 3000"]` |

| Field | Required | Description |
| --- | --- | --- |
| `name`, `kind` | Yes | Unique name and kind |
| `owner` | Recommended (validation warns) | Team or person responsible for the rule |
| `effective_from` | Recommended (validation warns); required with `history` | Since when the current version applies |
| `change_note` | No | What changed in this version |
| `inputs` | Yes | Named, typed inputs |
| `logic` or `decision_table` | Yes | An expression, or a decision table (only for `classification`) |
| `applies_to` | Yes | Models where the rule applies, with the mapping from inputs to columns or dimensions |
| `tests` | Recommended | Input examples and expected outputs, run in CI by `cosmos test` |
| `history` | No | Earlier versions, each with `effective_from`, its own `logic` or `decision_table`, `tests` and an optional `change_note`. Inputs and `applies_to` are shared by all versions |

### Rule versions

A query uses the version in effect on its `rules_as_of` date, which defaults to `as_of` (itself "today" in the model's time zone). So "active customers on 2026-06-30" counts with the 60-day rule that was in effect then, and `rules_as_of: 2026-10-23` recomputes that date with today's 90-day rule; the difference between the two is exactly the effect of the rule change. A date before the first version uses the first version. The evidence envelope names the version used, flags a non-current version as a caveat and reports the test status of that version; `cosmos explain rule:active_customer` lists the history. In the CLI: `cosmos query customer_count -w "{rule.active_customer}" --as-of 2026-06-30 --rules-as-of 2026-10-23`.

A rule inherits the LGPD classification of the columns it reads: a rule over sensitive data is also denied to agents.

**How a question goes through the ontology:** "how many active buyers do we have in the Midwest?" (or, in Portuguese, "quantos compradores ativos temos no Midwest?") → the synonym "active buyer" ("comprador ativo") leads to the concept `active_customer` → defined by the rule `active_customer` → which becomes a filter on `customers`. `CURRENT_DATE` is replaced by the business date, so the result is the same on every database:

```sql
WITH customers_agg AS (
  SELECT COUNT(DISTINCT customers.customer_id) AS customer_count
  FROM public.customers AS customers
  WHERE (customers.last_order_at) >= CAST('2026-10-22' AS DATE) + INTERVAL '-90 DAY'
    AND customers.region = 'Midwest'                       -- the user's row filter
)
SELECT customers_agg.customer_count AS customer_count FROM customers_agg
```

**Limits:** rules only use columns of the row (classifications over aggregates need a summary model); the glossary does no logical inference.

## Business context

Teams, systems and processes put the model in its business setting ([ADR 0009](decisions/0009-business-context-as-phase-3-differentiator.md)). Models and metrics take an optional `owner`, like rules.

```yaml
teams:
  - name: controllership
    description: Revenue recognition, discounts and collections
    contact: controllership@example.com

systems:
  - name: payment_gateway
    kind: api            # application, database, warehouse, pipeline, bi, api or other
    owner: controllership
    feeds: [payments]    # models whose data originates here

processes:
  - name: order_to_cash
    owner: controllership
    systems: [storefront, payment_gateway]
    uses: [metric:net_revenue, metric:collection_gap, rule:order_net_value]
```

| Element | Links | Used by |
| --- | --- | --- |
| `teams` | Named by `owner` anywhere; when teams are declared, an owner outside them is a warning | `explain team:<name>` lists what the team owns |
| `systems` | `feeds` models | Impact of `system:<name>` (an outage or a late feed); `source_systems` in `explain` |
| `processes` | `systems` and `uses` (`kind:name` members) | Impact reports the affected processes; `explain` lists the processes of a metric or rule |

Measures and dimensions inherit the owner of their model. `cosmos impact` groups the affected members by owner (`unowned` when nobody owns them) and lists the source systems, and `cosmos graph` exports everything as Mermaid, Graphviz DOT or JSON, optionally focused on one member (`--focus metric:net_revenue`): what it depends on, what depends on it and who owns each part.

## Verified questions

A verified question ties a question people ask to the request that answers it (DEC-104). Unlike
a hint to a text-to-SQL model, it is proved: `cosmos check` plans each one as an AI agent would
ask it, so a model change that breaks it fails CI, and with a data source it runs it and compares
the rows with `expect`. Agents receive them as examples through the MCP tool
`verified_questions`. See
[examples/ecommerce/semantic/verified_questions.yml](../examples/ecommerce/semantic/verified_questions.yml).

```yaml
verified_questions:
  - id: net_revenue_by_status
    question: What is net revenue by order status?
    request:                      # what `query` takes: metrics, dimensions, filters, ...
      metrics: [net_revenue]
      dimensions: [orders.status]
    user: {}                      # optional user context, when row filters need it
    expect:                       # optional: the expected rows, keyed by output column
      - { orders__status: completed, net_revenue: 12172822.37 }
      - { orders__status: pending, net_revenue: 1530376.17 }
      - { orders__status: canceled, net_revenue: 1466046.54 }
```

- **Ids** follow the naming rules of members and are unique.
- **The request** is checked as an agent asks it (`channel: mcp`), so a question grouped or
  filtered by personal data is an error, like an unknown member or an invalid field.
- **`expect`** lists the rows in any order; columns are named as in a query's answer
  (`orders__status`), numbers match within 1e-6 after rounding to four decimals, and a column
  left out is not compared. Without `expect`, the request only has to run, and the question does
  not count as verified for approval. Write the values of
  the data your checks run on; a request without an explicit `as_of` uses the database's date.
- **The runs log keeps no value.** A run records each question's outcome and a detail without
  values (how many rows, or which columns, differ): the runs log and the console reach every
  signed-in user, and the values were computed under the question's own `user` context. The
  values that differ appear only in the terminal and the CI annotations of `cosmos check`, in
  full: on a public repository, `--github` annotations show them to everyone ([CI](ci.md)).

## Threshold alerts

A threshold alert watches a metric and notifies when it stays below or above a number for a
number of periods in a row (DEC-110), such as "daily net revenue below 5,000 for 3 days". It
never acts on another system. `cosmos check` evaluates the alerts on the data source and
reports, and optionally POSTs to a webhook or emails, the ones that fire; see
[CI: threshold alerts](ci.md#threshold-alerts) and
[examples/ecommerce/semantic/alerts.yml](../examples/ecommerce/semantic/alerts.yml).

```yaml
alerts:
  - name: daily_net_revenue_low
    description: Net revenue of completed orders below 5,000 a day for 3 days in a row
    owner: controllership          # optional: who is notified and acts on it
    metric: net_revenue            # a metric or a measure
    time_dimension: orders.ordered_at
    grain: day                     # day (default), week (from Monday) or month
    filters: ["{orders.status} = 'completed'"]   # optional, as `query` takes them
    below: 5000                    # or `above:`; exactly one
    for: 3                         # consecutive periods; default 1
```

- **The periods** are the last `for` complete periods before the check's `as_of` (today in the
  project's time zone): the current, partial period is left out. With `grain: week` and `for: 2`
  on a Wednesday, they are the two weeks before the current one.
- **The numbers** come from the request the alert stands for: the metric at the grain, under
  its `filters`, between the bounds of those periods, with `fill_periods`, planned and run as
  any answer, so they are the numbers a query returns, with the same evidence.
- **The condition is strict**: `below: 5000` fires on 4,999.99, not on 5,000. The alert fires
  when every one of the `for` periods meets it.
- **A period with no value does not meet it.** A period without facts is still returned: a
  `count` or `count_distinct` metric is 0 there (so `below: 1` fires on days without orders),
  while a sum, an average or a minimum is NULL and does not meet the condition, nor does a
  NULL value. The run records how many periods had no value (`periods_without_value`).
- **No personal or sensitive data.** An alert whose `time_dimension` or `filters` reference a
  dimension with a `sensitivity` is refused by `cosmos validate`, draft validation and
  `cosmos check` (which runs nothing for it): the check runs as an operator, and a value per
  period filtered on one person's e-mail or tax id would describe that person and could leave
  for a webhook or an email. A filter member that could mean several dimensions, such as a bare
  name declared on two models or a `{rule.name}` that applies to several models, counts all of
  them: if any one has a `sensitivity`, the alert is refused. The watched metric is checked
  too: an alert is refused when a measure it aggregates (directly or through the metrics it
  uses) reads the column of a dimension with a `sensitivity`, such as `count_distinct` of
  `email`, or when the filter of one of those metrics references such a dimension or, written
  with column names (`email = 'ana@example.com'`), reads its column on the model of a measure
  under that metric. In `cosmos check` such a filter is read in the data source's dialect as
  the planner reads it. `cosmos validate --connections connections.yml` does the same with
  the dialect of the source the alert's metric lives on (it reads only each source's `type`,
  so it needs no credentials, and refuses a source without a known `type`, as `cosmos check`
  does, or a `default:` that names no source, which every command refuses);
  without `--connections`, a filter with backticks or brackets
  counts every identifier in it, and one that standard SQL cannot parse cannot be checked. A business rule input bound to a column or SQL expression instead of a
  dimension, such as `bind: {address: "lower(email)"}`, has no `sensitivity` of its own: an
  alert that uses the rule is refused when that binding reads the column of a dimension with a `sensitivity`.
  Bindings to other columns, such as `amount` in `{orders.order_net_value} > 3000`, are fine.
- **Not yet supported** (`cosmos validate` says so): cumulative metrics and metrics that read
  an earlier period (offsets), which `fill_periods` does not take; hour, quarter and year
  grains; an alert per value of a dimension (one alert per region, say); a user context for
  row filters.

### Ready for agents

Each metric gets a readiness score from five checks, computed from the model and never set by
hand: a `description`; an `owner`; a glossary concept that maps to it with at least one synonym
(`alt_labels`); every dimension an agent could group it by whose name looks like personal or
sensitive data (an e-mail, a tax id, a health plan) classified with `sensitivity`, a heuristic
on names that cannot see what a column holds; and a verified question an agent can ask that
asks for it. Each gap comes with how to fix it. The model is **approved for agents** when every
metric passes every check and every verified question has `expect` and passed its latest run on
the current model (the same `model_hash`). A question that was only planned, never run, run on
an earlier version of the model, or has no `expect` does not count. The console shows it under "Ready for agents"
(`GET /v1/console/readiness`).

## Structured filters

A request's `filters` (in `POST /v1/query`, `POST /v1/sql`, `POST /v1/dimensions/{name}/values` and the MCP tools `query`, `show_sql` and `dimension_values`) take expression strings with `{model.dimension}` references, or objects with a dimension, an operator and a value (DEC-50). Both kinds can be mixed; every filter is ANDed with the others and with the user's row filters.

```json
{
  "metrics": ["revenue"],
  "dimensions": ["customers.state"],
  "filters": [
    {"dimension": "orders.status", "op": "in", "value": ["completed", "pending"]},
    {"dimension": "customers.segment", "op": "!=", "value": "O'Brien"},
    {"dimension": "orders.ordered_at", "op": ">=", "value": "2026-01-01"},
    "{rule.active_customer}"
  ]
}
```

- **Operators.** `=`, `!=` (or `<>`), `<`, `<=`, `>`, `>=` with one value; `in` and `not in` with a non-empty list of at most 1,000 values; `is null` and `is not null` with no value. Case and extra spaces in the operator do not matter.
- **Values.** Strings, numbers and booleans, sent as JSON values. The server checks them against the dimension's type: numbers for a number dimension, `true` or `false` for a boolean one, ISO dates or date-times as strings for a time dimension, strings or numbers for a categorical one. A dimension may carry a time grain (`orders.ordered_at__month`) or be a business rule (`rule.active_customer`).
- **Literals.** The value never goes through a parser: SQLGlot writes it as a literal of the data source's dialect, with that dialect's quoting and escaping. A client therefore never quotes or escapes a value, and a value such as `O'Brien` or `a\'b` stays that value on MySQL, MariaDB, Databricks and BigQuery, which read a backslash in a string as an escape.
- **Same SQL.** A structured filter and the equivalent expression string (written in standard SQL, with the quote doubled; see [Expressions](#expressions)) produce the same SQL, and so the same `sql_hash`. The audit log keeps the object as sent, so a replay gets the same SQL; the console's answers and the evidence show it as the equivalent expression.
- **Errors.** An unknown operator, a value of the wrong shape (a list for `=`, a value for `is null`) or an unknown field is refused before planning (HTTP 422, or an MCP tool error); an unknown dimension or a value that does not fit the dimension's type is a `QueryError` (HTTP 400). Personal data stays refused to agents, as with expression strings.

Reference case A55 checks the numbers of a request with structured filters, among them a `not in` list holding a quote and a backslash before a quote, against hand-written SQL on every database.

## Filters on metric values

A request's `filters` restrict the facts before aggregation. Its `metric_filters` keep only the rows of the result whose metric values meet conditions, after aggregation, at the requested grain: "the states with more than 450,000 in revenue", "the segments whose average order value is at least 2,600 with more than 5 orders".

```json
{
  "metrics": ["revenue", "order_count"],
  "dimensions": ["customers.state"],
  "metric_filters": ["{revenue} > 450000", "{order_count} >= 100"],
  "order_by": ["-revenue"],
  "limit": 3
}
```

In the CLI: `cosmos query revenue order_count --by customers.state --metric-filter "{revenue} > 450000" --metric-filter "{order_count} >= 100"`; in MCP, the `metric_filters` argument of `query`.

- **Grammar.** A condition compares one requested metric (or measure), written `{name}`, with a number: `=`, `<>`, `<`, `<=`, `>`, `>=`; or tests it with `IS NULL` or `IS NOT NULL`. Conditions are joined by `AND`, inside one filter or across the list. Numbers are plain decimals (`1000`, `-2.5`, `0.25`), with no exponent and at most 18 digits on each side of the point. Anything else is refused with an error: `OR`, `NOT`, parentheses, functions, strings, columns, dimensions, `$user`, comments, other metrics as the right-hand side, or a metric that is not in `metrics`. The text never reaches the SQL: the engine parses it and writes the comparison from the metric name, the operator and the digits. At most 20 filters of 500 characters each.
- **Order.** The row filters and the request's `filters` apply to the facts first, as always; then the metrics are aggregated (and ratios and derived metrics computed) at the requested grain; then `metric_filters` remove rows; `order_by` and `limit` apply to the rows kept, so `limit: 3` returns three rows that meet the conditions.
- **Nulls.** A comparison with a NULL value is not true, so a row whose metric is NULL (a ratio over zero orders, a metric from another model with no facts for that row) is never kept by `>` or `<>`; ask for `IS NULL` to see those rows.
- **Totals.** Only rows are removed; the values of the rows kept are the same as without the filter. A sum of the rows returned is therefore not the metric's total, and the evidence says so in `caveats`. It lists the conditions applied in `metric_filters`, next to `policies.row_filters`.
- **Metrics.** Simple, ratio and derived metrics and measures can be compared, and so can running totals, rolling windows and metrics that read an input at an earlier period (DEC-58).
- **Windows and offsets.** `metric_filters` keep output rows only, after the running total, the rolling window or the shift is computed. The window and the earlier period still see every row the request's `filters` and the row filters allow: a day or month the metric filter removes still counts in the next days' rolling window or running total, and is still the month before of the month after it. "The months where revenue grew more than 10% over the month before" is `metrics: [revenue, revenue_mom_growth]`, `dimensions: [orders.ordered_at__month]`, `metric_filters: ["{revenue_mom_growth} > 0.1"]`; each month kept has the same growth as without the filter. The request's `filters` keep their own behaviour with these metrics: a filter on the time dimension chooses the output rows and each row still reads its whole window, its period from the start or its earlier period ([period to date](#period-to-date), [rolling windows](#rolling-windows), [period over period](#period-over-period)); the metric filters then remove rows of that result. The evidence says so: the metric's `time.metric_filters_applied` is `after`, and `caveats` names the metrics. Reference cases A42, A73 to A75 and A80 check the numbers against hand-written SQL that computes the window or shift over every row and filters the result, A80 with a date filter on an offset.
- **SQL.** The result is computed as before into a CTE, `cosmos_result`, and an outer `SELECT ... FROM cosmos_result WHERE ...` keeps the rows, then orders and limits them. SQL Server accepts `WITH` only at the top of a statement, so the result is a CTE, not a subquery. A request without `metric_filters` gets exactly the SQL it got before.

<a id="periods-with-no-facts"></a>
## Periods with no facts

A row normally appears for each period that has facts after the request's filters. A request with `fill_periods: true` (DEC-72) returns every period between the bounds of its date filter instead, including periods with no facts: a chart of daily canceled orders gets a 0 on each day without a canceled order instead of a gap.

```json
{
  "metrics": ["order_count", "revenue"],
  "dimensions": ["orders.ordered_at__day"],
  "filters": [
    "{orders.status} = 'canceled'",
    "{orders.ordered_at} >= '2026-11-01'",
    "{orders.ordered_at} < '2026-12-01'"
  ],
  "fill_periods": true
}
```

In the CLI: `cosmos query order_count revenue --by orders.ordered_at__day --where "{orders.ordered_at} >= '2026-11-01'" --where "{orders.ordered_at} < '2026-12-01'" --fill-periods` (also `cosmos sql`); in MCP, the `fill_periods` argument of `query`; in REST, the `fill_periods` field of `/v1/query` and `/v1/sql`. The default is off, and a request without it gets exactly the SQL it got before.

- **The request.** One time dimension at `day`, `week` or `month` grain, with at most one other, non-time dimension (see [one more dimension](#periods-by-one-more-dimension) below), and filters on that time dimension with a lower bound (`>=`) and an upper bound (`<` or `<=`), in two filters, in one joined by `AND`, as a `BETWEEN` or as structured filters. A bound is on the column (`{orders.ordered_at}`) or on the dimension at the query's grain (`{orders.ordered_at__day}`), and compares it with an ISO date or date-time (`'2026-11-01'`, `DATE '2026-11-01'`) or with `CURRENT_DATE` or `CURRENT_TIMESTAMP` plus or minus an `INTERVAL`.
- **The periods.** The first period is the one holding the lower bound; then every period whose start is before the upper bound (`<`), or not after it (`<=`), so `< '2026-12-01'` by month ends with November and `<= '2026-12-01'` with December. A bound on the dimension at the query's grain keeps the periods it keeps for the facts: `{orders.ordered_at__week} >= '2026-11-03'` (a Tuesday) starts with the week of 9 November. Weeks start on Monday, as everywhere in the engine. At most 10,000 periods (27 years of days); a longer range is refused.
- **Values in a period with no facts.** Each metric is computed from its inputs as over no facts: a `count` or `count_distinct` input is 0, a `sum`, `avg`, `min` or `max` input is NULL. So `order_count` is 0 and `revenue` NULL; a ratio such as `average_order_value` is NULL (0 divided by `NULLIF(0, 0)`), and a derived metric follows SQL: `{order_count} - {canceled_count}` is 0, `{revenue} - {discounts}` NULL. The filling applies to every row: when a request reads metrics from more than one model, a `count` input from a model with no facts in a period that has facts in another model is 0 too, where the request without `fill_periods` returns NULL. Every other value in a period with facts is the number the request returns without `fill_periods`.
- **Other filters.** Filters on other members, the user's row filters and filters on the time dimension that are not bounds (`NOT`, `IN`, `<>`) restrict the facts only: a period they empty is still returned, without facts. Filters on metric values (`metric_filters`) apply to the filled rows, so `{order_count} = 0` lists the days without orders.
- **Order.** Rows are ordered by period, unless the request has an `order_by`; `limit` applies after. With one more dimension, by the dimensions in the order requested, NULL last.
- **Refused,** with an error that says why: a request without a time dimension, with two time dimensions, with more than one other dimension, at another grain (or none), without both bounds or with more than one of either, a lower bound with `>` on the column itself (whether the period of the bound has a matching fact depends on whether the column holds a time of day), a bound on the time dimension at another grain, a bound in another form, cumulative metrics (running totals, grain-to-date metrics and rolling windows) and metrics that read an input at an earlier period.
- **Evidence.** The envelope records `filled_periods` (the time dimension, the grain and the filters the bounds came from, plus `by`, the other dimension, when there is one) and a caveat that periods with no facts are included; `request.fill_periods` is `true`. `result.row_count` counts every row returned, the filled ones included.
- **SQL.** The periods come from a series the engine builds the same way on every data source: a CTE of the ten digits (`SELECT 0 AS digit UNION ALL ...`, `FROM DUAL` in Oracle), cross joined with itself once per power of ten the range needs, gives the numbers 0 to 10ⁿ − 1, and each number moves the period of the lower bound by that many days, weeks (7 days) or months with the dialect's date addition (`+ INTERVAL`, `DATEADD`, `DATE_ADD`, `NUMTODSINTERVAL`). The periods after the upper bound are dropped. No recursion (SQL Server stops a recursive CTE at 100 levels unless the statement says otherwise, Trino at 10) and no `generate_series` (PostgreSQL and DuckDB only). The aggregate CTEs are then LEFT JOINed to the series, `cosmos_periods`, on plain equality of the period, and each `count` input is read through `COALESCE(..., 0)`.

Reference cases A85 (days), A86 (ISO weeks, bounds at the grain) and A87 (months emptied by a filter, with payments from another model) check the rows against hand-written SQL on every database; A88 and A89 check two refusals.

<a id="periods-by-one-more-dimension"></a>
### One more dimension: each value, every period

A request with `fill_periods` may take one other, non-time dimension next to the time dimension (DEC-120): "each region, every month". Every period between the bounds is then returned for each value of that dimension that the answer has.

```json
{
  "metrics": ["order_count", "revenue", "payment_count"],
  "dimensions": ["orders.ordered_at__month", "customers.segment"],
  "filters": ["{orders.ordered_at} BETWEEN '2026-06-01' AND '2026-11-30'"],
  "fill_periods": true
}
```

- **The values.** Those the request returns without `fill_periods`: the values with facts between the bounds, after the request's filters and the user's row filters, in any of the requested metrics. A value with no facts in the whole range is not a row (the engine does not read the dimension's table for values without facts), and a value the filters leave out is not one either. The rows are the periods times those values.
- **NULL.** A NULL value of the dimension (a customer without a segment, or an order without a customer) is a group of its own, as it is without `fill_periods`: it gets every period too, with 0 for counts and NULL for the other inputs in the periods where it has no facts.
- **Values in an empty cell** follow the rules above: a `count` or `count_distinct` input is 0, the others NULL, and a ratio or derived metric is computed from them.
- **SQL.** The distinct values of the dimension in the aggregate CTEs (`SELECT DISTINCT ... UNION SELECT ...`) are a CTE, `cosmos_values`, CROSS JOINed with `cosmos_periods`; each aggregate CTE is LEFT JOINed on plain equality of the period and null-safe equality of the value (`IS NOT DISTINCT FROM`, `<=>` in MySQL and MariaDB, `DECODE` in Oracle), as the spine of a request across models is. A request without the other dimension gets exactly the SQL it got before.

Reference case A96 (months by customer segment for a Midwest user, NULL segment included, with payments from another model) checks the rows against hand-written SQL on every database; A97 checks the refusal of a second other dimension.

## The SQL the engine generates

The examples below are Postgres output (lightly abridged). The same plan generates SQL for other dialects through SQLGlot; `cosmos sql` shows it for any request.

**Simple request:** revenue and average order value by customer region, by month.

```sql
WITH orders_agg AS (
  SELECT
    DATE_TRUNC('MONTH', orders.ordered_at) AS orders__ordered_at__month,
    customers.region AS customers__region,
    SUM(orders.amount) AS revenue,
    COUNT(*) AS order_count
  FROM public.orders AS orders
  LEFT JOIN public.customers AS customers ON orders.customer_id = customers.customer_id
  WHERE customers.region = 'Midwest'                       -- the user's row filter
  GROUP BY DATE_TRUNC('MONTH', orders.ordered_at), customers.region
)
SELECT
  orders_agg.orders__ordered_at__month,
  orders_agg.customers__region,
  orders_agg.revenue,
  CAST(orders_agg.revenue AS DOUBLE PRECISION) / NULLIF(orders_agg.order_count, 0) AS average_order_value
FROM orders_agg
```

**Measures from different models:** revenue (from `orders`) and paid value (from `payments`) by region. Joining and summing directly would multiply rows, so each measure is aggregated at its own grain, and the results are joined through the "spine" of dimension values with null-safe equality.

```sql
WITH orders_agg AS (
  SELECT customers.region AS customers__region, SUM(orders.amount) AS revenue
  FROM public.orders AS orders
  LEFT JOIN public.customers AS customers ON orders.customer_id = customers.customer_id
  WHERE customers.region = 'Midwest'
  GROUP BY customers.region
), payments_agg AS (
  SELECT customers.region AS customers__region, SUM(payments.value) AS paid_value
  FROM public.payments AS payments
  LEFT JOIN public.orders AS orders ON payments.order_id = orders.order_id
  LEFT JOIN public.customers AS customers ON orders.customer_id = customers.customer_id
  WHERE customers.region = 'Midwest'
  GROUP BY customers.region
), dimensions AS (
  SELECT customers__region FROM orders_agg
  UNION
  SELECT customers__region FROM payments_agg
)
SELECT
  dimensions.customers__region,
  orders_agg.revenue,
  payments_agg.paid_value
FROM dimensions
LEFT JOIN orders_agg ON dimensions.customers__region IS NOT DISTINCT FROM orders_agg.customers__region
LEFT JOIN payments_agg ON dimensions.customers__region IS NOT DISTINCT FROM payments_agg.customers__region
```

## Exporting to Cube (phase 2)

Whoever needs caching, pre-aggregations or BI connectivity will be able to export the model to Cube. The example above produces, among others, this cube:

```yaml
cubes:
  - name: orders
    sql_table: public.orders
    joins:
      - name: customers
        relationship: many_to_one
        sql: "{CUBE}.customer_id = {customers}.customer_id"
    dimensions:
      - name: order
        sql: order_id
        type: number
        primary_key: true
      - name: ordered_at
        sql: ordered_at
        type: time
      - name: status
        sql: status
        type: string
    measures:
      - name: revenue
        type: sum
        sql: amount
      - name: completed_revenue
        type: sum
        sql: amount
        filters:
          - sql: "{CUBE}.status = 'completed'"
      - name: average_order_value
        type: number
        sql: "1.0 * {revenue} / NULLIF({order_count}, 0)"
      - name: revenue_month_to_date
        type: sum
        sql: amount
        rolling_window:
          type: to_date
          granularity: month
```

Whatever Cube does not represent the same way produces a warning on export:

- ratio or derived metrics combining different models, because in Cube a measure belongs to one cube;
- `row_filters` and `sensitivity`, which in Cube are configuration (`query_rewrite`), not model.

## Validations

- Duplicate names within a model, and duplicate measures or metrics in the project.
- A `primary` or `unique` entity repeated in more than one model.
- An ambiguous join path between two models.
- A metric referencing a missing measure or dimension, or missing the fields of its type.
- A derived metric's `inputs` with an unsupported offset, an input not referenced in `expr` or listed twice without an `alias`, an alias not used in `expr`, given to two inputs or equal to the name of a measure or metric, an offset of a cumulative metric or of a metric with offsets of its own, or a metric whose offsets mix days or weeks with months or years.
- An unknown `timezone`; a `health.max_age` that is not a whole number of hours, days or weeks; model files with different `timezone` or `health` settings.
- A concept whose `maps_to` points to a missing member or rule; a cycle in the `broader` hierarchy.
- The same synonym in two different concepts: a warning, because the agent could not tell which to pick.
- A rule with an input not mapped in some `applies_to` model, or mapped to a column of an incompatible type.
- A decision table without `otherwise`.
- A rule test whose result differs from the expected one (`cosmos test`).
- A verified question with a duplicate id, an invalid request or one an agent cannot ask (`cosmos validate`, `cosmos check`).
- A threshold alert with a duplicate name, an unknown metric, a `time_dimension` that is not a time dimension (or is written with a grain), both or neither of `below` and `above`, a `time_dimension` or a filter on a dimension with a `sensitivity`, or a request the planner refuses, such as one on a cumulative metric (`cosmos validate`).

## Not in the MVP

- Conversion (funnel) metrics.
- Periods with no facts (`fill_periods`, DEC-72) with more than one dimension next to the time dimension, with cumulative metrics or offsets, at hour, quarter or year grain, or without a date range: it takes one time dimension at day, week or month grain between two bounds, and at most one other dimension (DEC-120).
- Rolling windows in units other than days, weeks or months, at grains other than the day (the month for windows in months), and windows in months over a distinct count or an average.
