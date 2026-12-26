# Friday 2026-12-25: a right number on old data

Why it matters (commercial). Angle: a number can be computed correctly and still be old. The Fresh trust badge in the console. Not repeated from the 2026-12-23 release post, the 2026-12-22 release post or the Thursday per-caller limit post.

## Post

A number can be computed correctly and still be wrong for today's decision: the data behind it stopped loading three days ago.

A dashboard tile rarely shows it. An AI agent quoting the same figure will not mention it unless it is told.

In the Cosmos Semantic console, every metric carries a Fresh badge next to Verified, Reconciled, Owned and Changed recently.

How it works:

- A model declares how old its data may get (freshness, max_age).
- cosmos check, which your CI already runs, records the latest day with data it found.
- The console reads that record. It runs no query against your database to draw the badge.
- Hover the badge to see the reason: the latest day with data, its age and the date of the check.

When the console cannot know, it says unknown. Missing data is never shown as fresh.

Before a team trusts a number, they can see in one place whether it is verified, reconciled and fresh.

Live demo: https://wiliamrosa.github.io/cosmos-semantic-platform/
Docs: https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/console.md#trust-badges
Repository: https://github.com/WiliamRosa/cosmos-semantic-platform

Cosmos Semantic is source-available under the Business Source License 1.1.

#DataGovernance #SemanticLayer #DataEngineering #AIAgents #AnalyticsEngineering

## Sources

- Fresh badge reads freshness from the latest `cosmos check`, the catalog runs no data query, reasons carry the latest day with data, its age and the check date: [CHANGELOG](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md) `[Unreleased]`, "The console's Fresh trust badge reads freshness from the latest `cosmos check` (DEC-116)"; pull request #203 (merged 2026-12-22); [docs/console.md, Trust badges](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/console.md#trust-badges).
- The five badges (Verified, Reconciled, Fresh, Owned, Changed recently), hover for the reason: docs/console.md, Trust badges.
- A model declares `freshness` with `max_age` (DEC-64): docs/console.md, Fresh row of the badge table.
- Missing data is `unknown`, never `yes`: docs/console.md, "Status is `yes`, `no`, `warn` or `unknown`... Missing data is always `unknown`, never `yes`."
- Check runs in CI: [docs/ci.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/ci.md#stale-data).
- "An AI agent quoting the same figure will not mention it unless it is told": a general observation, not a measured claim; Cosmos answers can carry freshness in their evidence (docs/console.md, last sentence of the Fresh paragraph).
- License wording: README "License and contributing" and [ADR 0020](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/decisions/0020-business-source-license.md).
- Not claimed: a release number for the Fresh badge (it is under `[Unreleased]`), and every open pull request, including the per-caller limit post.
- Site news: not added, `site/src/index.html` has no news section on `main`.

## Publish

**Published:** 2026-12-25 on the Company Page by the local runner (ADR 0019).
- **Suggested time:** Friday 2026-12-25, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-25-fresh-badge`.
- After publishing, change this section to start with **Published:**.
