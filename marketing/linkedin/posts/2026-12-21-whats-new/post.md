# Monday 2026-12-21: what's new

What merged on `main` since the 2026-12-14 post, in user terms: a guided start on two demos, Power BI row-level security across relationships, and alerts that cannot read personal data.

## Post

New this week in Cosmos Semantic. Four changes, all on main:

1. Start without a database, with a guided tour. "cosmos init --demo tpch" writes the TPC-H model and a connections file; "cosmos demo-data --demo tpch" fills DuckDB with the data of DuckDB's tpch extension. The e-commerce demo is still the default. In the console, a five-step tour walks you from picking a metric to asking, opening "Why this number?", connecting an AI agent and reviewing the checks.

2. Power BI row-level security through several relationships. "cosmos import powerbi" turns a role such as Seller[email] = USERPRINCIPALNAME() into a row filter, and now also applies it to tables that reach that table through a chain of relationships, so each user sees the rows Power BI shows them. What it cannot translate stays a warning, listed first.

3. Alerts cannot read personal data. Threshold alerts in "cosmos check" are refused when their metric, filters or business rules would read a column marked personal or sensitive, even when it is written as a plain column name. "cosmos validate" refuses them too, before anything runs.

4. "cosmos validate --connections" reads each alert in the SQL dialect of its data source, as "cosmos check" does, and refuses a connections file with an unknown data source type or a default that names no source.

Same promise as always: the same number everywhere, with the proof in the answer.

Live demo: https://wiliamrosa.github.io/cosmos-semantic-platform/
Changelog: https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md

#SemanticLayer #DataEngineering #AnalyticsEngineering #AIAgents #OpenSource

## Sources

All from [CHANGELOG](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md) `[Unreleased]`, on `main`.

- Guided start (DEC-111, first slice, PR #236; TPC-H table guard PR #240): "Start without a database on either bundled demo, with a five-step guided tour".
- Power BI row-level security through more than one relationship (DEC-118, PR #226): "Power BI row-level security through more than one relationship"; first slice (DEC-89, PR #197): "imports dynamic row-level security as row filters"; warnings listed first (PR #230). See [docs/interoperability.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/interoperability.md#row-level-security).
- Alerts and personal data (DEC-110, PRs #232, #237, #241): the three "A threshold alert can no longer read personal or sensitive data..." entries under Fixed.
- `cosmos validate --connections` (PRs #245, #248): "reads each alert in the SQL dialect of the data source" and "refuses a connections file with a data source of no known `type`".
- Not claimed: release 0.7.0 (PR #242) and every other open pull request; the alerts and email delivery of the 2026-12-14 post are not repeated.

## Publish

**Published:** 2026-12-21 on the Company Page by the local runner (ADR 0019).
- **Suggested time:** Monday 2026-12-21, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-21-whats-new`.
- After publishing, change this section to start with **Published:**.
