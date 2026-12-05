# Friday 2026-12-04: why it matters, "why did this number change?"

The second question after "where did this number come from?": why is it different from last month. Cosmos answers with a split that provably adds up to the change.

## Post

Revenue is down 8% this month. The first meeting is about why.

Someone exports the data, someone else opens a pivot table, and an hour later there are three explanations and no agreement. If an AI agent is asked the same question, it writes a few queries and tells a confident story. Nobody can check that the pieces add up to the change.

Cosmos Semantic now answers "why did this number change?" as a single call.

You give it a metric, two periods and the dimensions to look at, for example region, channel and product category. It returns the change split by each dimension's values, ranked by contribution, with the share of the total change each one explains. The rest is summed into "other".

What makes it defensible:

- The two periods' values are the same numbers a normal query returns, to the last digit.
- A check, contributions_sum_to_total, compares every split with the change of the independent totals. If a split does not explain the change, the check fails and the answer says why.
- Row filters and personal-data policy apply, as for any query.
- The answer carries the ids of the four queries behind it, and each can be replayed. The call is written to the audit log.

It is honest about its limits. Today it explains simple metrics over sums and counts, where the parts really add up. Ratios, averages and distinct counts are refused with the reason, not approximated.

The point is not a clever answer. It is a "why" that finance, an auditor or the person who has to act on it can check.

It is on the MCP server for agents and on REST for everything else. Open source, Apache 2.0.

How it works:
https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/architecture.md#contribution-analysis

Code and quickstart:
https://github.com/WiliamRosa/cosmos-semantic-platform

#SemanticLayer #AIAgents #MCP #DataGovernance #OpenSource

## Sources

- `explain_change` (DEC-63, PR #167): [CHANGELOG](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md) `[Unreleased]`, "Why did this number change?": metric, two periods, dimensions, split ranked by absolute contribution, the rest in `other`, four ordinary queries with the caller's row filters and audit, the check `contributions_sum_to_total`, a mismatch failing the check and adding a caveat, refusal of ratios, averages, distinct counts and other metrics with the reason.
- Values equal to what `query` returns to the last digit, `share_of_change`, `other`, the four replayable `query_id`s, the audit event, personal-data policy: [docs/architecture.md, Contribution analysis](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/architecture.md#contribution-analysis).
- Available as an MCP tool and `POST /v1/explain-change`: [README](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/README.md) and [docs/quickstart.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/quickstart.md) tool table.
- Apache 2.0: README, principle 6 "Open core".
- Not claimed: any real revenue change, customer or outcome; the opening scene (8%, the meeting) is an illustration. Nothing from open pull requests (#139, #140, #141, #159, #161, #172).

## Publish

- **Suggested time:** Friday 2026-12-04, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-04-explain-change`.
- After publishing, change this section to start with **Published:**.
