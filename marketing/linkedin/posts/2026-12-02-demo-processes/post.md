# Wednesday 2026-12-02: demo, what depends on this number?

A two-minute path through the live demo: from a business process graph to the health of each part, and what depends on a metric before you change it.

## Post

Before you change a metric, can you say what depends on it?

In the Cosmos Semantic live demo you can answer that in about two minutes. Read-only, synthetic data, nothing to install:

1. Open the demo and go to Processes. A business process is a graph, from source systems to metrics and rules, with an owner on each part.
2. Read the colors. Health always uses four states: Failing, Needs attention, Healthy, Not verified.
3. Click a metric. Its catalog page shows the definition, the formula, the versions and what depends on it.
4. Check when it was last reconciled and when its rule tests last ran.
5. Press Ctrl+K and jump to any other metric, rule or process by name.

The point: a change to a number is a change to everything built on it. The graph shows the blast radius before the change, and the health states say which parts you can already trust.

Try it: https://wiliamrosa.github.io/cosmos-semantic-platform/
Code (Apache 2.0): https://github.com/WiliamRosa/cosmos-semantic-platform

#SemanticLayer #DataGovernance #DataEngineering #AnalyticsEngineering #OpenSource

## Sources

- Public demo on the example model with synthetic data, no server: [docs/console.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/console.md), "Public demo".
- Processes as a graph from source systems to metrics and rules, colored by health; owners: docs/console.md, "What each view answers" (Processes).
- The four health states (Failing, Needs attention, Healthy, Not verified): docs/console.md, "Find your way".
- Catalog page with definition, formula, versions, reconciliations and what depends on it; last reconciled and last rule tests: docs/console.md, "What each view answers" (Catalog) and the paragraph after the health table; member health: [docs/architecture.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/architecture.md#member-health).
- Ctrl+K jump: docs/console.md, "Find your way".
- Not claimed: which nodes are in which health state in the demo today. Check the live demo's Processes page before publishing and adjust steps 2 and 4 if it differs.

## Publish

- **Suggested time:** Wednesday 2026-12-02, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-02-demo-processes`.
- Before posting, spend one minute in the demo to confirm the five steps match what it shows.
- After publishing, change this section to start with **Published:**.
