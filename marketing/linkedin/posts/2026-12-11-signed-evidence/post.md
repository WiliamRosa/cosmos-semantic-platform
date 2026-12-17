# Friday 2026-12-11: why it matters, a number you can verify without asking us

The audit question after "where did this number come from?" is "can I trust that this is the file you produced?". Signed evidence answers it, offline.

## Post

An analyst exports an answer from an AI agent and emails it to finance. Two weeks later, someone asks: is this still what the system said, or did somebody edit the spreadsheet on the way?

A screenshot cannot settle that. A signature can.

Cosmos Semantic can now sign the evidence of every answer. Set one Ed25519 key on the server and each answer carries a signature over its whole evidence envelope: the formula, the rules, the policies applied, the date it was computed for, and the hash of the rows.

Anyone with the public key can check it, with no database and no access to the server:

cosmos verify answer.json --public-key key.pub

What the check tells you:
- The evidence was not changed after the server produced it.
- The rows in the file are the rows that were signed. Change one value and it fails.
- If the file has no rows, or only some of them, it says the rows are not verified instead of passing.

What it does not claim: a valid signature proves who produced the answer and that it is intact. It does not prove the number is right. That is what the formulas, the rules and the checks are for.

Two details we care about: the key comes from the environment only and is never logged or returned, and without a key nothing changes.

A number an agent produced becomes a number a team can hand to an auditor, with the proof attached.

Open source, Apache 2.0. How it works:
https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/architecture.md#signed-evidence

Try the console in two minutes:
https://wiliamrosa.github.io/cosmos-semantic-platform/

Code and quickstart:
https://github.com/WiliamRosa/cosmos-semantic-platform

#DataGovernance #AIAgents #SemanticLayer #MCP #OpenSource

## Sources

- Signed evidence, first slice (DEC-101, PR #214): [CHANGELOG](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md) `[Unreleased]`, "Signed evidence": Ed25519 key from `COSMOS_EVIDENCE_SIGNING_KEY`, `signature` over the canonical JSON of the envelope with `result.hash` included, `cosmos verify answer.json --public-key key.pub` needing no data source, exit codes, the key read from the environment only and never logged, answers unchanged without the variable.
- Envelope contents (formulas, rules, policies, `as_of`, hashes), the signature field, the four exit codes (valid with rows matching; unsigned or changed; unreadable; signature valid but rows NOT verified because none or not all are in the file): [docs/architecture.md, Signed evidence](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/architecture.md#signed-evidence).
- "A valid signature proves that the holder of that private key produced the envelope and the rows unchanged; ... it does not prove that the number is right": same section, last paragraph.
- Apache 2.0: README, principle 6 "Open core".
- Live demo and quickstart links: playbook.
- Not claimed: any customer, real user or incident; the analyst and finance scenario is an illustration. This change is on `main`, not yet in a published release. Only the first slice is described: `explain_change`, `dimension_values` and `reconcile` envelopes are not signed yet, and the post does not say they are. The public key must be obtained out of band; the post does not claim `verify` checks the key's identity. Nothing from open pull requests.

## Publish

- **Suggested time:** Friday 2026-12-11, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-11-signed-evidence`.
- After publishing, change this section to start with **Published:**.
