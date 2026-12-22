# Tuesday 2026-12-22: release 0.7.0

Release day post: Cosmos Semantic 0.7.0 is out, with signed evidence, threshold alerts and a new license. The calendar theme (feature in depth) gives way to the release (playbook: the next post is about it).

## Post

Cosmos Semantic 0.7.0 is out.

An AI agent says "revenue was 1.2M". Can you check that, later, without trusting the agent or the server that answered? This release adds the pieces for it.

What is new:

- Signed evidence. With an Ed25519 key set, every answer's evidence carries a signature. "cosmos verify" checks it offline, with no data source, and recomputes the result hash from the rows.
- Threshold alerts on metrics in "cosmos check", delivered by webhook or email. Alerts refuse columns marked personal or sensitive.
- CSV answers from the REST API, for Excel and Power Query, verifiable against their signed evidence.
- "cosmos diff" and "cosmos explain-change": what changed between two versions of a model, and why a number moved.
- Power BI row-level security imported as row filters.
- In the console: sign-in through your identity provider, trust badges, "Why this number?", "Why did this change?", and a guided tour on either demo.

One change you should know about: from 0.7.0, Cosmos Semantic is source-available under the Business Source License 1.1, not Apache 2.0. The code stays public. Reading, changing, evaluating and non-commercial production use stay free. Production use by a company needs a license, for example through the Azure Marketplace offer. Versions 0.1.0 to 0.6.0 remain Apache 2.0, and each version converts to Apache 2.0 four years after its release.

Install: pip install cosmos-semantic
Live demo: https://wiliamrosa.github.io/cosmos-semantic-platform/
Release notes: https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md

#SemanticLayer #AIAgents #DataGovernance #DataEngineering #AnalyticsEngineering

## Sources

All from [CHANGELOG](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md), section `[0.7.0] - 2026-12-21` (release v0.7.0 published 2026-12-21, PR #262).

- Signed evidence and `cosmos verify` (DEC-101, DEC-115): "Signed evidence" entry; [docs/architecture.md#signed-evidence](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/architecture.md#signed-evidence). Offline check and result-hash recomputation: the same entry.
- Threshold alerts by webhook or email, refusing personal data (DEC-110): the release summary and the alerts entries.
- CSV answers verifiable against signed evidence: "`cosmos verify answer.csv --evidence ...`" entry (DEC-115); CSV from the REST API in the release summary.
- `cosmos diff`, `cosmos explain-change`, Power BI row-level security as row filters, console sign-in, trust badges, "Why this number?", "Why did this change?", guided tour: the release summary.
- License wording: README "License and contributing" and [ADR 0020](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/decisions/0020-business-source-license.md); the 0.7.0 "Changed" entry.

## Publish

**Published:** 2026-12-22 on the Company Page by the local runner (ADR 0019).
- **Suggested time:** Tuesday 2026-12-22, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-22-release-0-7-0`.
- After publishing, change this section to start with **Published:**.
