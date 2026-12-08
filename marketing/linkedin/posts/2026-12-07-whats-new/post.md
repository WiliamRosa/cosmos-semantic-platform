# Monday 2026-12-07: what's new

Release 0.6.0 and what merged after it, in user terms.

## Post

Cosmos Semantic 0.6.0 is out, and the week after it was busy. What's new:

1. Release 0.6.0. Rolling windows in months, over distinct counts and over averages, each recomputed from the facts. Opt-in data freshness in answers. A Databricks metric view export with descriptions, labels and synonyms. TPC-H reference cases on every container database.

2. "cosmos diff" shows what a model change does. Compare the model with its version at a Git reference and get the metrics, measures, dimensions and rules that changed, the expanded definition before and after, and the owners affected. With reference queries, it lists the ones whose SQL hash changes. It is read-only: it runs nothing on your data.

3. Row filters that do not reach an answer are reported. If a user is restricted by a filter on one model and asks for a metric that never touches it, the evidence now says so, with a caveat, instead of staying silent. The numbers and the SQL do not change.

4. For agent users: three ready-made MCP prompts (why_did_it_change, explain_a_number, kpi_review). In the console, you can sign in with your organization through OIDC and download an explorer answer as CSV, with its evidence as JSON.

Same promise as always: the same number everywhere, with the proof in the answer.

Live demo: https://wiliamrosa.github.io/cosmos-semantic-platform/
Changelog: https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md

#SemanticLayer #DataEngineering #AnalyticsEngineering #AIAgents #OpenSource

## Sources

- Release 0.6.0 (PR #159): [CHANGELOG](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md) `[0.6.0] - 2026-12-05` summary paragraph (rolling windows in months, over distinct counts and averages, data freshness opt-in, Databricks metric view export with descriptions, labels and synonyms, TPC-H on every container database).
- `cosmos diff` (DEC-80, PR #184): CHANGELOG `[Unreleased]`, "`cosmos diff`: what a model change does to metrics, SQL and owners"; [docs/ci.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/ci.md#what-a-change-does-cosmos-diff). It is on `main`, not yet in a published release; the post does not say it is in 0.6.0.
- Row filters not applied (DEC-83, PR #185): CHANGELOG `[Unreleased]`, "Row filters that do not reach a metric are reported" (`policies.row_filters_not_applied`, caveat, numbers and SQL unchanged).
- MCP prompts (DEC-102, PR #191): CHANGELOG `[Unreleased]`, "MCP prompts"; [docs/connect-agents.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/connect-agents.md#ready-made-prompts).
- Console sign-in with your organization (DEC-99, PR #190, first slice) and CSV download with evidence (DEC-94, PR #189): CHANGELOG `[Unreleased]`, the two Console entries; docs/console.md.
- Not claimed: `cosmos explain-change` CLI (PR #183) was left out to avoid repeating the 2026-12-04 post's angle; nothing from open pull requests (#139, #161, #182).

## Publish

- **Suggested time:** Monday 2026-12-07, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-07-whats-new`.
- After publishing, change this section to start with **Published:**.
