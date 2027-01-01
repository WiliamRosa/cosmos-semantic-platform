# Friday 2027-01-01: a number you can defend, and the date it was current

Why it matters (commercial). Angle: a signed answer that also says whether its data was current, so a number can be checked offline later. Not repeated from the 2026-11-27 audit post (replay), the 2026-12-25 Fresh badge post (console) or the 2026-12-31 check log post.

## Post

A new year starts with the same question as the last one: can you stand behind the numbers you reported?

Not "was the query right". Whether you can show, months later, what was asked, which definitions were used, and whether the data behind it was current.

Cosmos Semantic answers with evidence attached:

- The formulas and business rules behind each metric, the SQL hash and the model hash.
- When a model declares how old its data may get, the latest `cosmos check`'s judgment of that freshness, inside the same answer. An AI agent reads it without a second call.
- With a signing key set on the server, an Ed25519 signature over the whole envelope, rows included through their hash.

Then anyone holding the public key can run `cosmos verify answer.json --public-key key.pub`. It needs no database. If the evidence, the rows or the freshness verdict were edited, it fails.

When the freshness is not known, the answer says `unknown`. It never says fresh by omission.

That is what an auditor, a finance lead or a regulator asks for: not a promise that the number was right, but a file that proves what it was.

Try the console in the live demo, or read how signed evidence works.

Live demo: https://wiliamrosa.github.io/cosmos-semantic-platform/
Docs: https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/architecture.md#signed-evidence
Repository: https://github.com/WiliamRosa/cosmos-semantic-platform

Cosmos Semantic is source-available under the Business Source License 1.1.

#DataGovernance #AIAgents #SemanticLayer #DataEngineering #AnalyticsEngineering

## Sources

- Evidence fields (formulas, rules, `sql`, `model_hash`, `result.hash`): [docs/architecture.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/architecture.md), evidence table.
- `check_freshness` in the evidence, `unknown` with `freshness_not_checked` when no check has run (DEC-178, PR #304): same table and "Data freshness for agents"; `CHANGELOG.md`, [0.9.0] "Added".
- Signature over the envelope, Ed25519, `cosmos verify` offline, no data source needed (DEC-101): docs/architecture.md, "Signed evidence".
- The signature covers `check_freshness`, tested (DEC-185, PR #318): `CHANGELOG.md`, [Unreleased] "Changed".
- License wording: README "License and contributing" and [ADR 0020](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/decisions/0020-business-source-license.md).
- Not claimed: anything in an open pull request (for example the duplicate-key check of `cosmos verify`), customers, adoption or benchmarks.
- Site news: unchanged (no release or new capability announced).

## Publish

**Published:** 2027-01-01 on the Company Page by the local runner (ADR 0019).
- **Suggested time:** Friday 2027-01-01, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2027-01-01-signed-and-fresh`.
- After publishing, change this section to start with **Published:**.
