# Thursday 2026-12-03: problem and solution, a pull request that quietly changes a KPI

A model change can break a metric someone else depends on, and the first person to notice is the one reading the dashboard. Cosmos moves that check to the pull request.

## Post

Someone renames a column. Someone else removes a measure. A pull request changes a business rule.

The change looks small. Two weeks later, a metric another team depends on is broken, and the first person to notice is the one reading the dashboard.

A semantic model is code. It should be reviewed like code.

Cosmos Semantic ships two commands for that:

- cosmos validate checks references, entities, join paths, row filters, the glossary and the business rules.
- cosmos check runs the business rules' tests, on DuckDB, without touching your data source.

Both exit with 1 when something is wrong. And with --github, each error shows up as an annotation on the exact line of the YAML file in the pull request that caused it: a broken reference, a failing rule test.

No credentials needed. Validation and rule tests read only the YAML. The docs have a workflow you can copy into your model repository.

The effect: a broken definition is stopped where it is cheapest to fix, before it reaches a number that someone reports, or an AI agent quotes.

--json and --github are merged but not yet in a published release, so for now install from the repository. The docs say how.

Open source, Apache 2.0.

Copy-paste workflow:
https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/ci.md
Code:
https://github.com/WiliamRosa/cosmos-semantic-platform

#SemanticLayer #AnalyticsEngineering #DataGovernance #DataEngineering #OpenSource

## Sources

- `cosmos validate --json` and `--github`, `cosmos check --github` (DEC-76, PR #165, merged 2026-12-02): [CHANGELOG](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md) `[Unreleased]`, first "Added" entry.
- What each command checks, exit code 1, rule tests on DuckDB without touching a data source, annotations on the line of the YAML file, failing rule tests pointing at their rule, no credentials needed, the copy-paste workflow: [docs/ci.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/ci.md), "The commands" and "A workflow for a model repository".
- "A pull request that renames a column, removes a measure or changes a business rule can break a metric that someone else depends on": docs/ci.md, introduction.
- "Not yet in a published release; install from the repository": docs/ci.md, the note under the introduction.
- Apache 2.0: README, principle 6 "Open core".
- Not claimed: any customer, figure or incident. The opening scene is an illustration. The "AI agent quotes" line refers to the product's MCP surface described in the README. Nothing from open pull requests is mentioned (including the 0.6.0 release, #159).

## Publish

- **Suggested time:** Thursday 2026-12-03, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-03-model-ci`.
- After publishing, change this section to start with **Published:**.
