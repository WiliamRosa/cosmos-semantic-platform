# Wednesday 2026-12-30: demo, is your model ready for an AI agent?

A two-minute path through the live demo's "Ready for agents" view: five computed checks per metric, how to fix each gap, and when a model counts as approved for agents. Angle not used in the last two weeks (the demo posts so far covered checks and processes).

## Post

Before you point an AI agent at your metrics, can you say whether the model is ready for it?

In the Cosmos Semantic live demo you can check that in about two minutes. Read-only, synthetic data, nothing to install:

1. Open the demo and go to Ready for agents.
2. Read each metric's score. It comes from five checks, computed from the model and never set by hand: a description, an owner, a synonym an agent can search by, personal-data columns classified, and a verified question that asks for it.
3. Open a gap. Each one says how to fix it.
4. Look at the verified questions: each one shows the latest check against its expected rows.
5. Find the verdict: the model is "approved for agents" only when every metric passes every check and every verified question passed its latest run on the current model.

The point: "the agent can see the metrics" is not the same as "the agent will use them well". The view turns that into a list of gaps you can close before the first question is asked.

Try it: https://wiliamrosa.github.io/cosmos-semantic-platform/
Docs: https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/semantic-model.md#ready-for-agents
Repository: https://github.com/WiliamRosa/cosmos-semantic-platform

Cosmos Semantic is source-available under the Business Source License 1.1.

#AIAgents #SemanticLayer #DataGovernance #AnalyticsEngineering #MCP

## Sources

- Public demo on the example model with synthetic data, no server: [docs/console.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/console.md), "Public demo".
- The Ready for agents view, its question and what it shows (score per metric, how to fix each gap, verified questions with their latest check, approved for agents): docs/console.md, "What each view answers" (Ready for agents).
- The five computed checks (description, owner, glossary concept with at least one synonym, personal or sensitive dimensions classified by a heuristic on names, a verified question that asks for the metric), never set by hand, each gap with how to fix it, and the approval rule (every metric passes every check; every verified question has `expect` and passed its latest run on the current model): [docs/semantic-model.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/semantic-model.md#ready-for-agents), "Ready for agents".
- Verified questions run by `cosmos check --run-questions`, and DEC-104: `CHANGELOG.md`, "Ready for agents and verified questions (DEC-104, first slice)".
- License wording: README "License and contributing" and [ADR 0020](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/decisions/0020-business-source-license.md).
- Not claimed: which metrics pass or fail in the demo today, or whether the demo model shows as approved. Check the live demo's Ready for agents page before publishing and adjust steps 2 to 5 if it differs.
- Site news: unchanged (the post announces no release or new capability).

## Publish

**Published:** 2026-12-30 on the Company Page by the local runner (ADR 0019).
- **Suggested time:** Wednesday 2026-12-30, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-30-ready-for-agents`.
- Before posting, spend one minute in the demo to confirm the five steps match what it shows.
- After publishing, change this section to start with **Published:**.
