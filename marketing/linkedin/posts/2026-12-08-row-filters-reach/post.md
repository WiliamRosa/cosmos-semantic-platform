# Tuesday 2026-12-08: feature in depth, row filters and the answers they do not reach

One capability: when a user's row filter does not reach the metric they asked for, the answer now says so.

## Post

A regional manager is restricted to the Midwest. Revenue is restricted too, so she only sees Midwest revenue. Right?

Not always. In Cosmos Semantic a row filter applies where its model takes part in the query. A filter on customers restricts a query that reads customers. A query for revenue alone reads orders only, so it never touches that filter, and the number covers every region.

That is how the engine works, and it is documented. The risk is the silence: the person asking cannot tell that the filter did not apply.

Now the answer tells them. The evidence of every answer carries:

- policies.row_filters_not_applied: the row filters the caller's own claims activate that the query did not touch, each with its model, its name and the caller's own values.
- A caveat that starts with row_filter_not_applied.

What it deliberately does not do:

- It never names another user's filter, or a filter on a claim the caller does not carry.
- It never shows a filter's text.
- It does not change the numbers, the SQL or the hashes.

The fix is in the model, and the tool points to it. cosmos validate warns about each model with measures that joins a model with row filters while none of its own filters reaches it, and names the filter to declare:

filter: "{customers.region} = $user.region"

Declared on orders, the engine adds the join and revenue alone is restricted too.

Governance is not only applying the rule. It is also telling the reader where the rule stopped.

Docs:
https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/architecture.md#engine-behaviors-the-model-must-take-into-account

Open source, Apache 2.0:
https://github.com/WiliamRosa/cosmos-semantic-platform

#DataGovernance #SemanticLayer #AIAgents #DataEngineering #OpenSource

## Sources

- Row filters that do not reach a metric are reported (DEC-83, PR #185): [CHANGELOG](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md) `[Unreleased]`, "Row filters that do not reach a metric are reported": the Midwest example, `policies.row_filters_not_applied` with `model`, `name` and `user_fields`, the `row_filter_not_applied:` caveat, never naming another user's filter or a filter's text, the `cosmos validate` warning that names the filter to declare, numbers, SQL and `sql_hash` unchanged.
- "A row filter applies where its model participates", the `{customers.region} = $user.region` declaration on `orders`, and when a filter counts as activated: [docs/architecture.md, Engine behaviors](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/architecture.md#engine-behaviors-the-model-must-take-into-account) and the `policies` row of the evidence table.
- Row filters syntax and the same rule: [docs/semantic-model.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/semantic-model.md), row filters section.
- Apache 2.0: README, principle 6 "Open core".
- The filter name `by_region` and its `{region} = $user.region` text in the card are from [examples/ecommerce/semantic/master_data.yml](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/examples/ecommerce/semantic/master_data.yml); the card is an illustration of the evidence shape.
- Not claimed: any customer, real user or incident; the regional manager is an illustration. This change is on `main`, not yet in a published release. Nothing from open pull requests (#139, #161, #182, #196, #197).

## Publish

- **Suggested time:** Tuesday 2026-12-08, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-08-row-filters-reach`.
- After publishing, change this section to start with **Published:**.
