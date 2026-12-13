# Thursday 2026-12-10: problem and solution, "is our data ready for an AI agent?"

Teams are asked to put an AI agent on the warehouse, and nobody can say when it is ready. Cosmos turns "ready" into a check that passes or fails.

## Post

"Put an AI agent on our data" is an easy sentence to say, and a hard one to sign off.

Is it ready? Someone tries a few questions, the answers look right, and the agent goes live. Then the model changes, and nobody re-asks the questions.

Cosmos Semantic now makes "ready" something you can check:

- Verified questions. You write down a question people really ask, the request that answers it and, if you want, the rows it must return. cosmos check plans each one the way an AI agent would ask it. With a data source, it runs it and compares the rows. A model change that breaks one fails CI.
- A readiness score for every metric, computed from the model and never set by hand: a description, an owner, synonyms, personal data classified, and a verified question that asks for it. Each gap comes with how to fix it.
- Approved for agents. The model earns it only when every metric passes every check and every verified question has expected rows and passed its latest run on the current model. A question that was only planned, or ran on an older version of the model, does not count.

Agents get the verified questions as examples through the MCP tool verified_questions, and the questions an agent could not ask (personal data, for instance) are left out.

The effect: the sign-off for an agent in production stops being a feeling. It is a list, it is computed, and it is rechecked on every change.

This is the first slice and it is merged but not yet in a published release, so for now install from the repository. The docs say how.

Open source, Apache 2.0.

How it works:
https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/semantic-model.md#verified-questions
Code:
https://github.com/WiliamRosa/cosmos-semantic-platform

#AIAgents #SemanticLayer #DataGovernance #MCP #OpenSource

## Sources

- Verified questions, `cosmos validate` and `cosmos check` planning each as an agent asks it, `--run-questions` comparing rows with `expect`, the MCP tool `verified_questions` leaving out questions an agent cannot ask, the readiness score and "approved for agents" (DEC-104, first slice, PR #198, merged 2026-12-09): [CHANGELOG](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md) `[Unreleased]`, "Ready for agents and verified questions".
- A broken verified question fails CI, a run compares the rows, a request grouped by personal data is an error: [docs/semantic-model.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/semantic-model.md#verified-questions), "Verified questions".
- Five computed checks, never set by hand, each gap with how to fix it, the approval conditions, and a question only planned or run on an earlier model not counting: docs/semantic-model.md, "Ready for agents".
- The console view "Ready for agents": [docs/console.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/console.md), the views table.
- Not yet in a published release: PR #198 merged after 0.6.0 (CHANGELOG `[Unreleased]`).
- Apache 2.0: README, principle 6 "Open core".
- Not claimed: any customer, figure or incident. The opening scene is an illustration. Nothing from open pull requests is mentioned. The console's "Test the connection" is left out on purpose: it is not offered in the live demo (docs/console.md).

## Publish

- **Suggested time:** Thursday 2026-12-10, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-10-agent-ready`.
- After publishing, change this section to start with **Published:**.
