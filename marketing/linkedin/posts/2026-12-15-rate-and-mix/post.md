# Tuesday 2026-12-15: feature in depth, "why did this ratio change?" split into rate and mix

One capability: `explain_change` now explains ratios and averages, splitting each value's change into a rate effect and a mix effect that add up exactly.

## Post

Average order value fell this month. Was it because customers in Europe spend less per order, or because more of the orders came from a cheaper region?

Those are two different problems, and a plain "by region" breakdown mixes them up.

Cosmos Semantic's explain_change now answers this for ratios and averages. For each value of a dimension (each region, channel, category), the change in its part of the metric is split into two effects:

- Rate effect: its own ratio moved. Same orders, different value per order.
- Mix effect: its share of the denominator moved. The same ratio, but it now weighs more or less.

The two add up to the value's contribution exactly, and the contributions add up to the metric's change. A region that appears in only one period is all mix, since it has no rate to compare.

What keeps it honest:

- The metric's value in each period is what a normal query returns, to the last digit.
- The check contributions_sum_to_total compares every split with the change of the independent totals, and the answer says so when it does not match.
- The answer names the method (midpoint shift-share) and carries the numerator and denominator it used.
- Row filters and personal-data policy apply as for any query, and the call is audited.

And it states its limits: ratios of sum and count measures of one model, and averages whose model declares the matching sum and count. Distinct counts, ratios with a filter of their own and ratios across models are refused, with the reason, not approximated.

It is on the MCP server for agents, on REST and in the CLI (cosmos explain-change). Open source, Apache 2.0.

How the decomposition works:
https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/architecture.md#contribution-analysis

Code and quickstart:
https://github.com/WiliamRosa/cosmos-semantic-platform

#SemanticLayer #AIAgents #MCP #AnalyticsEngineering #OpenSource

## Sources

- `explain_change` for ratios and averages (DEC-84, PR #202): [CHANGELOG](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md) `[Unreleased]`, "`explain_change` explains ratios and averages": ratio of `sum` or `count` measures of one model, `avg` whose model declares the `sum` and `count` of its expression, `rate` and `mix` effects that add up to the contribution exactly, a value present in one period only is all mix, `decomposition` with numerator, denominator and method, `contributions_sum_to_total` as before, MCP tool, `POST /v1/explain-change` and `cosmos explain-change`, distinct counts and ratios with their own filter or across models refused with the reason.
- Definitions of rate and mix, the midpoint shift-share formulas, the refusals, and that `before.value` and `after.value` are what `query` returns: [docs/architecture.md, Contribution analysis](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/architecture.md#contribution-analysis), "Ratios and averages: rate and mix".
- Audit, row filters, personal-data policy and the four replayable queries (the same as for sums): [README](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/README.md), `POST /v1/explain-change` paragraph, and the 2026-12-04 pack's sources.
- The order-value and region example is an illustration of the effects, not a result; no data is shown. Apache 2.0: README, principle 6 "Open core".
- Not claimed: the rate and mix effects on the console page (docs/console.md says they are in the API answer, not yet on the page); any customer, user or benchmark. This change is on `main`, not yet in a published release. Nothing from open pull requests.

## Publish

- **Suggested time:** Tuesday 2026-12-15, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). The card's shape of the answer is illustrative; if `card.png` is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-15-rate-and-mix`.
- After publishing, change this section to start with **Published:**.
