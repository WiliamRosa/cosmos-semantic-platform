# Friday 2026-12-18: why it matters, the right number from old data

The failure that no reconciliation catches: the calculation is correct, but the data stopped arriving days ago. Cosmos makes the age of the data part of every answer, and a failing check in CI.

## Post

The revenue number is correct. The load job that feeds it failed on Monday.

The dashboard still renders. The AI agent still answers, with the same confidence. The query is right, the definition is right, and the data is three days old. Nobody finds out until a decision has been made.

A wrong number is expensive. A right number from stale data is harder to catch, because nothing looks broken.

In Cosmos Semantic, a model can say how old its data is allowed to be:

freshness: { max_age: 1 day }

From then on:

- Every answer that reads the model reports data_through: the latest day with rows, under the same row filters as the question.
- When that day is older than max_age, the answer carries a stale_data warning and a caveat. The numbers are still returned, so the reader decides with the warning in hand.
- cosmos check runs the same query for each such model and fails the job when data is stale. The console's Checks page lists it next to the reconciliations.

A line from the check looks like this:

orders   stale   data through 2026-12-08, age 3 days, max_age 1 day

An agent or an analyst gets the warning with the number. The data team gets a red build before anyone opens the dashboard.

If you would rather only report it, --freshness warn does that.

Open source, Apache 2.0. The live demo shows the evidence that comes with each answer:
https://wiliamrosa.github.io/cosmos-semantic-platform/

How the check works:
https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/ci.md#stale-data

Code and quickstart:
https://github.com/WiliamRosa/cosmos-semantic-platform

#DataGovernance #DataEngineering #SemanticLayer #AIAgents #OpenSource

## Sources

- `freshness: {max_age: 1 day}` on a time dimension, `data_through`, the `stale_data` warning and caveat, numbers still returned, rows filters applied: [docs/semantic-model.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/semantic-model.md) (time dimensions, `freshness`); answers' freshness (DEC-64, PR #172, released in 0.6.0): [CHANGELOG](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md).
- `cosmos check` measuring freshness, failing on a stale model, `--freshness warn`, the Checks page listing it, and the example line (`orders stale data through 2026-12-08, age 3 days, max_age 1 day`): [docs/ci.md, Stale data](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/ci.md#stale-data); DEC-90, PR #220 (merged 2026-12-11, in `[Unreleased]` of the CHANGELOG, not yet in a release).
- Live demo, evidence on each answer: the demo link above, README.
- Apache 2.0: README, principle 6 "Open core".
- Not claimed: any customer, outage or outcome; the opening scene (a failed load on Monday, a stale dashboard) is an illustration. The `cosmos check` freshness is in `main` but not yet in a release: the post says "cosmos check", and the maintainer may wish to wait for the next release before pointing readers at `pip install`. Nothing from open pull requests.

## Publish

- **Suggested time:** Friday 2026-12-18, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-18-stale-data`.
- After publishing, change this section to start with **Published:**.
