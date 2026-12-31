# Thursday 2026-12-31: problem and solution, a quiet check log is not a healthy one

When the record of your checks cannot be read, a dashboard that says "no check has run yet" sends you looking in the wrong place. The Cosmos console now says what is wrong.

## Post

The last day of the year is a good day to ask: how do you know your data checks are still running?

Most dashboards answer with silence. A check log that is missing, damaged or half-written looks exactly like "nothing to report". The page stays calm, and the team keeps trusting numbers nobody has verified lately.

Cosmos Semantic records every `cosmos check` run in a log, and the console reads it to show freshness, reconciliation and the health history. When that log cannot be opened, or one line of it is malformed, the console now says so:

- The Overview's Last check card and the Health page say the log cannot be read, instead of "no check has run yet", and how to fix it, in English and Portuguese.
- Freshness, Reconciled and the other views that read the log show "unknown" with the reason `runs_log_unreadable`, not a made-up green.
- The console keeps opening: the catalog works, and the file's path and contents are never shown.

The point for anyone who answers for these numbers: an unknown is not a pass, and the product says which one you are looking at.

Try the console in the live demo: https://wiliamrosa.github.io/cosmos-semantic-platform/
Docs: https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/console.md
Repository: https://github.com/WiliamRosa/cosmos-semantic-platform

Cosmos Semantic is source-available under the Business Source License 1.1.

#DataGovernance #DataEngineering #SemanticLayer #AnalyticsEngineering #AIAgents

## Sources

- Console Overview says when the check runs log cannot be read (DEC-191, PR #324) and the console routes answer `runs_log_unreadable` instead of an error (DEC-183, PR #312): `CHANGELOG.md`, [Unreleased] "Fixed" and the 0.9.0 history, and [docs/console.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/console.md), Fresh badge section: the unknown state with reason `runs_log_unreadable`, the catalog still opening, the file's path and contents never shown, and the Overview's Last check card and Health page saying the log cannot be read instead of that no check has run.
- English and Portuguese messages: `CHANGELOG.md`, [Unreleased] "Fixed".
- License wording: README "License and contributing" and [ADR 0020](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/decisions/0020-business-source-license.md).
- Not claimed: that the demo shows this state (its log is readable); anything in an open pull request; a release that includes it (it is in [Unreleased]).
- Site news: unchanged (a fix in [Unreleased], not a release or a new capability).

## Publish

**Published:** 2026-12-31 on the Company Page by the local runner (ADR 0019).
- **Suggested time:** Thursday 2026-12-31, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-31-silent-checks`.
- After publishing, change this section to start with **Published:**.
