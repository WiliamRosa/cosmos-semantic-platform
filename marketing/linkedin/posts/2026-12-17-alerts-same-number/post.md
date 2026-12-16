# Thursday 2026-12-17: problem and solution, "revenue fell for three days and nobody saw it"

A metric drifts for days before someone notices it in a meeting. Cosmos lets the model declare the alert next to the metric, and checks it with the same number every answer uses.

## Post

Revenue was low on Monday. Low on Tuesday. Low on Wednesday.

On Thursday someone noticed, in a meeting, from a slide. By then the first question was not "why?" but "which revenue is this, and does the alert use the same one as the dashboard?"

The usual alert lives in a monitoring tool, with its own copy of the SQL. It drifts from the definition everyone else uses, and nobody can say who owns it.

In Cosmos Semantic the alert is declared in the model, next to the metric:

alerts:
  - name: daily_net_revenue_low
    owner: controllership
    metric: net_revenue
    time_dimension: orders.ordered_at
    grain: day
    below: 5000
    for: 3

What that gives you:

- The same number. cosmos check asks for the metric through the same planner as any answer, so the alert reads what a query returns, with the same evidence hashes.
- A condition you can read: below 5,000 for 3 complete days in a row. The current, partial day is left out.
- An owner on the alert, and a message to a webhook or an email when it fires.
- No surprise actions. Alerts notify and never act on another system, and by default they only warn, so existing CI jobs do not start failing. Use --alerts fail when you want them to.
- No personal data in the message. An alert that filters on a personal column is refused.

It runs in the same cosmos check you already run in CI or on a schedule. Check where its logs go: the values per period are printed, so run it where only the right people can read the job log. The docs say how.

This is merged on main and not yet in a published release, so for now install from the repository.

Open source, Apache 2.0.

Docs:
https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/ci.md#threshold-alerts
Code:
https://github.com/WiliamRosa/cosmos-semantic-platform

#SemanticLayer #DataGovernance #AnalyticsEngineering #DataEngineering #OpenSource

## Sources

- Threshold alerts declared in the model (`alerts`, with name, owner, metric, time dimension, grain, `below` or `above`, `for`), evaluated by `cosmos check` through the planner with the answer's evidence hashes, notifying and never acting (DEC-110, PR #228): [CHANGELOG](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md) `[Unreleased]`, "Threshold alerts on metrics in `cosmos check`"; [docs/semantic-model.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/semantic-model.md#threshold-alerts). The YAML in the post is the first alert of `examples/ecommerce/semantic/alerts.yml`, with the `description` and `filters` lines left out.
- Last `for` complete periods, the current partial one left out; strict condition: docs/semantic-model.md, "Threshold alerts".
- Webhook and email delivery (PRs #228 and #231): CHANGELOG "Email delivery of threshold alerts in `cosmos check`"; docs/ci.md, "The webhook".
- `--alerts warn` by default and the exit code ignoring it, `--alerts fail`, `--alerts off`: docs/ci.md, "Threshold alerts".
- Values reach the job log, run alerts where logs are private: docs/ci.md, the note "The values reach the CI log".
- An alert on a dimension with a `sensitivity` is refused (PRs #232, #237, #241): CHANGELOG "Threshold alerts on metrics in `cosmos check`"; docs/semantic-model.md, "Threshold alerts", "No personal or sensitive data".
- Not in a published release: the changes are in `[Unreleased]`. Apache 2.0: README, principle 6 "Open core".
- The three low days and the meeting are an illustration, not an incident or a customer. Not claimed: any figure, user or benchmark. Nothing from open pull requests. The Monday 2026-12-14 pack (open) lists alerts as one of four items; this post is the in-depth problem-and-solution view.

## Publish

- **Suggested time:** Thursday 2026-12-17, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-17-alerts-same-number`.
- Before posting, check that the YAML in the post still matches `examples/ecommerce/semantic/alerts.yml`.
- After publishing, change this section to start with **Published:**.
