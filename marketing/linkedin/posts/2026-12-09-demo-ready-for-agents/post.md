# Wednesday 2026-12-09: demo, is the model ready for AI agents?

A two-minute path through the live demo's "Ready for agents" view: what each metric is missing before an agent should use it, and when a model counts as approved.

## Post

Before you point an AI agent at your metrics, can you say which ones it is ready to answer questions about?

In the Cosmos Semantic live demo you can check that in about two minutes. Read-only, synthetic data, nothing to install:

1. Open the demo and go to Ready for agents.
2. Look at the score of each metric. It comes from five computed checks, never set by hand: a description, an owner, synonyms for the business term, personal data classified on the dimensions an agent could group by, and an example question.
3. Open a gap. Each one says how to fix it.
4. Read the verified questions. Each ties a question people ask to the request that answers it, with its latest check.
5. Look for "approved for agents". A model gets it only when every metric passes every check and every verified question passed its latest run on the current version of the model.

The point: "ready for agents" is not a feeling. It is a result the model computes, and it goes stale the moment the model changes without a new check.

Try it: https://wiliamrosa.github.io/cosmos-semantic-platform/
Code (Apache 2.0): https://github.com/WiliamRosa/cosmos-semantic-platform

#AIAgents #SemanticLayer #MCP #DataGovernance #OpenSource

## Sources

- Public demo on the example model with synthetic data, no server: [docs/console.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/console.md), "Public demo".
- Ready for agents view (score per metric, how to fix each gap, verified questions with latest check, approved for agents): docs/console.md, "What each view answers"; merged in #198 (DEC-104, first slice); CHANGELOG.md `[Unreleased]`, "Ready for agents and verified questions".
- The five checks (description, owner, synonyms, personal-data classification by a heuristic on names, example questions), computed and never set by hand; approval rule (every metric passes, every verified question has `expect` and passed its latest run on the current `model_hash`): [docs/semantic-model.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/semantic-model.md#ready-for-agents).
- Verified questions: [docs/semantic-model.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/semantic-model.md#verified-questions).
- Not claimed: the scores, the number of verified questions or whether the demo model shows as approved today. Check the live demo's Ready for agents page before publishing and adjust steps 2 to 5 if it differs. The demo build is rebuilt on every change to `main`, so confirm it already includes #198.

## Publish

- **Suggested time:** Wednesday 2026-12-09, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-09-demo-ready-for-agents`.
- Before posting, spend one minute in the demo to confirm the five steps match what it shows.
- After publishing, change this section to start with **Published:**.
