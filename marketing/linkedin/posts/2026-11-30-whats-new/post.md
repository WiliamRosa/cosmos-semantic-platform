# Monday 2026-11-30: what's new

What merged since release 0.5.0, in user terms.

## Post

What's new in Cosmos Semantic since 0.5.0:

1. Rolling windows in months and over distinct counts. "window: 3 months" gives each month the N calendar months ending on it. A rolling distinct count ("customers active in the last 30 days") is recomputed from the facts, so a customer who buys on several days counts once.

2. Date filters no longer cut the period a metric reads. "Year-to-date revenue for October" is the revenue since 1 January, and "revenue vs last month" over the last 90 days gives the first month the real month before it, not NULL.

3. Export to Databricks metric views. "cosmos export databricks" writes the model as Unity Catalog metric view YAML (first slice). What it cannot carry over is refused or warned about, never dropped silently.

4. TPC-H on five more databases. The TPC-H reference cases now run on PostgreSQL, SQL Server, MySQL, MariaDB and Oracle as well as DuckDB, and each result must equal hand-written SQL.

Same promise as always: the same number everywhere, with the proof in the answer.

Live demo: https://wiliamrosa.github.io/cosmos-semantic-platform/
Changelog: https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md

#SemanticLayer #DataEngineering #AnalyticsEngineering #Databricks #OpenSource

## Sources

- Rolling windows in months (DEC-59, PR #142) and over a distinct count (DEC-49, PR #120): [CHANGELOG](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md) `[Unreleased]`, "Rolling windows in months" and "Rolling windows over a distinct count" (recomputed from the facts, never added up from daily values; "customers active in the last 30 days").
- Date filters and the period they read (DEC-48, PR #123; DEC-54, PR #132): CHANGELOG, "Date filters no longer cut year-, quarter-, month-, week- or day-to-date metrics short" and "Date filters no longer cut the earlier period an offset reads" (the "year-to-date revenue for October" and "revenue vs last month over the last 90 days" examples).
- Databricks metric view export, first slice (DEC-42, PR #103): CHANGELOG, "`cosmos export databricks`" (policy and metric loss refused until `--allow-policy-loss` / `--allow-metric-loss`, each with a warning).
- TPC-H on the container databases (DEC-47, PR #131): CHANGELOG, "TPC-H on the container databases" (Postgres, SQL Server, MySQL, MariaDB, Oracle and DuckDB; each case equals the hand-written SQL).
- Not claimed: nothing in an open pull request (#139, #140, #141). The reconciliation tools were covered in the 2026-11-26 post, so they are not repeated.

## Publish

- **Suggested time:** Monday 2026-11-30, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-11-30-whats-new`.
- After publishing, change this section to start with **Published:**.
