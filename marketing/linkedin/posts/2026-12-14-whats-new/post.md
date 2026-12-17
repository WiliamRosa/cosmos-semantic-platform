# Monday 2026-12-14: what's new

What merged on `main` since last Monday's post, in user terms: threshold alerts, CSV for Excel, stale-data checks and "Why this number?" in the console.

## Post

New this week in Cosmos Semantic. Four changes, all on main:

1. Threshold alerts in "cosmos check". A model can declare alerts on its metrics, such as "daily net revenue below 5,000 for 3 days". cosmos check computes the metric through the planner, so an alert uses the same number as every answer, and lists each one with its values per period. It can notify a webhook or send an email. Alerts notify and never act.

2. CSV for Excel and Power Query. The REST API answers as CSV when the request asks for it. Row filters and personal-data rules apply as for any other answer, and the evidence hashes come in the response headers. "cosmos verify" can also check a downloaded CSV against its signed evidence: an edited cell fails the check.

3. Stale data fails the check. If a model declares how fresh its data must be, cosmos check measures it, prints the latest day of data and fails when it is stale. The console's Checks page lists it next to the reconciliations.

4. "Why this number?" in the console. Under an answer in the explorer, the evidence is drawn as a chain: metric, tables, business rules, row filters and the SQL fingerprint. One click compares the answer with the previous period.

Same promise as always: the same number everywhere, with the proof in the answer.

Live demo: https://wiliamrosa.github.io/cosmos-semantic-platform/
Changelog: https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md

#SemanticLayer #DataEngineering #AnalyticsEngineering #AIAgents #OpenSource

## Sources

All four are in `CHANGELOG.md` `[Unreleased]`, on `main`, and not yet in a published release; the post does not say they are in a release.

- Threshold alerts (DEC-110, PRs #228 and #231): CHANGELOG entries "Threshold alerts on metrics in `cosmos check`" and "Email delivery of threshold alerts in `cosmos check`"; [docs/ci.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/ci.md#threshold-alerts). The metric is asked through the planner; webhook and email are optional; "Alerts notify and never act" is the changelog's wording.
- CSV from the REST API (DEC-113, PR #221): CHANGELOG "`POST /v1/query` answers as CSV with `Accept: text/csv`" (row filters and personal-data rules unchanged, evidence in `X-Cosmos-*` headers). `cosmos verify` with a CSV (DEC-115, PR #222): CHANGELOG "`cosmos verify answer.csv --evidence ...`" (an edited cell fails, exit 1).
- Stale data (DEC-90, PR #220): CHANGELOG "Stale data in `cosmos check` and on the console Checks page"; [docs/ci.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/ci.md#stale-data). "Fails when stale" is the default (`--freshness warn` only reports).
- "Why this number?" (DEC-106, PR #210): CHANGELOG "Console: "Why this number?" on the query explorer"; [docs/console.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/console.md#why-this-number).
- Not claimed: signed evidence and "Create my model" (other posts' angle or not yet a full feature); nothing from open pull requests.

## Publish

- **Suggested time:** Monday 2026-12-14, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-14-whats-new`.
- After publishing, change this section to start with **Published:**.
