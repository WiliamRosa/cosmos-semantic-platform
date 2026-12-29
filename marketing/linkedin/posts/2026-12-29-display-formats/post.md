# Tuesday 2026-12-29: feature in depth, display formats on metrics

One capability explained with a small example: a metric declares how its value is displayed, and the console, the API and AI agents all state the same format. The number itself never changes. Angle not used in the last two weeks.

## Post

0.1234 or 12.3%? 1234.5 or R$ 1.234,50?

Same number, different reading. When a dashboard, a script and an AI agent each decide how to display it, the same metric ends up looking like three different ones.

In Cosmos Semantic, a metric declares its display format once, in the model:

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

What you get:

- Four types: number, integer, percent (the value is a fraction, so 0.25 shows as 25%) and currency (an ISO 4217 code).
- The format travels with the answer: query results, the evidence, the catalog and the MCP tools list_members and explain all state it. An agent knows a value is a percentage before it quotes it.
- The console's Explore page renders each value with it.
- Metadata only: the SQL and the computed number do not change, and the API returns the full value.
- A format that makes no sense is refused with the file and the reason: an unknown type, a code that is not an active currency, decimals outside 0 to 10.
- cosmos validate warns about a percent metric whose expression already multiplies by 100, which would display 100 times too large.

It also leaves with your model: the Cube and dbt exports carry it, and the Power BI import reads a measure's format string into it.

Live demo: https://wiliamrosa.github.io/cosmos-semantic-platform/
Docs: https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/semantic-model.md#display-format
Repository: https://github.com/WiliamRosa/cosmos-semantic-platform

This is merged on main and ships in the next release. Cosmos Semantic is source-available under the Business Source License 1.1.

#SemanticLayer #AnalyticsEngineering #AIAgents #DataEngineering #PowerBI

## Sources

- Display formats on metrics, the four types, `decimals`, ISO 4217 `currency`, the YAML example, validation and where the format is stated (query columns, `metrics[].format` in the evidence, `GET /v1/members`, `list_members`, `GET /v1/explain/{name}`, `explain`, the console catalog): pull request for DEC-162; `CHANGELOG.md`, `[Unreleased]`, "Display formats on metrics (DEC-162)"; [docs/semantic-model.md, Display format](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/semantic-model.md#display-format).
- Explore page renders values with the format: the same entry, and docs/semantic-model.md "Where it is stated".
- Metadata only, the SQL and numbers do not change, the API returns the full value: docs/semantic-model.md, "Metadata only".
- Warning for a percent metric that multiplies by 100: DEC-172; `CHANGELOG.md`, `[Unreleased]`, `cosmos validate` entry.
- Cube and dbt exports carry the format: DEC-173 and DEC-180; Power BI import reads `formatString`: DEC-179; `CHANGELOG.md`, `[Unreleased]`, and docs/semantic-model.md, "Exports" and "Imports".
- "Ships in the next release": the changes are under `[Unreleased]` in `CHANGELOG.md`; no release is announced here.
- License wording: README "License and contributing" and ADR 0020.
- Not claimed: any adoption figure, and the Power BI export (Cosmos has none).
- Site news: not added; the post announces no release.

## Publish

**Published:** 2026-12-29 on the Company Page by the local runner (ADR 0019).
- **Suggested time:** Tuesday 2026-12-29, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-29-display-formats`.
- After publishing, change this section to start with **Published:**.
