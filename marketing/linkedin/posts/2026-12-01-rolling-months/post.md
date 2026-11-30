# Tuesday 2026-12-01: feature in depth, rolling windows in months

One capability, one definition: "revenue over the last 3 months", as a calendar range and not as "the last 3 rows".

## Post

"Revenue over the last 3 months" sounds simple. In SQL it is easy to get wrong.

The usual shortcut is a window over the last 3 rows. It works until a month has no sales: that month disappears from the result, and the window quietly stretches back a month further. The number is off, and nothing says so.

In Cosmos Semantic you define it once:

metrics:
  - name: revenue_rolling_3_months
    type: cumulative
    measure: revenue
    window: 3 months

What the engine does with it:

- Each month combines the 3 calendar months ending on it. March covers January to March; January reads November and December of the year before.
- A month without facts is not shown, but it still counts as a month of every window that spans it.
- A date filter chooses which months you see. Each month still reads its full window, so the first month of your range is not cut short.
- sum and count add up over the window; min and max take the extreme of it.
- The answer carries its evidence: the window as written, and the formula, "SUM(orders.amount) over the 3 months ending on each month".

The result is checked against hand-written SQL on every supported database, including a year boundary and a month with no orders inside the window.

How windows work, in the docs:
https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/semantic-model.md#rolling-windows

Open source, Apache 2.0:
https://github.com/WiliamRosa/cosmos-semantic-platform

#SemanticLayer #AnalyticsEngineering #DataEngineering #OpenSource

## Sources

- Rolling windows in months (DEC-59, PR #142): [CHANGELOG](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md) `[Unreleased]`, "Rolling windows in months": `window: 3 months`, month grain, calendar months "rather than a frame of N rows, so a month without facts does not shift the window", the filter choosing output months while each window reads its N months, the evidence and the formula text, reference cases A76 to A79 (a year boundary and a month without orders inside the window).
- The definition, the range (`3 months` on March covers January to March; on January it reads November and December of the year before), `sum`/`count` versus `min`/`max`, and the formula `SUM(orders.amount) over the 3 months ending on each month`: [docs/semantic-model.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/semantic-model.md#rolling-windows), "Months" and the cumulative metrics section.
- The metric exists in the example model: `examples/ecommerce/semantic/sales.yml` (`revenue_rolling_3_months`).
- "Checked against hand-written SQL on every supported database": [reference/queries_advanced.yml](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/reference/queries_advanced.yml) holds the hand-written SQL for the month-window cases; CLAUDE.md requires them to pass on every database that applies.
- Not claimed: anything in an open pull request (#139, #140, #141, #153). Rolling windows in months were summarised in one line in the 2026-11-30 post; this post goes into how they work.

## Publish

- **Suggested time:** Tuesday 2026-12-01, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-01-rolling-months`.
- After publishing, change this section to start with **Published:**.
